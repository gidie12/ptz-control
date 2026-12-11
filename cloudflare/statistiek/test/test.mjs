// Test van de Worker zonder Cloudflare: D1 nagebootst met node:sqlite, R2 met een Map.
// Draaien: node test/test.mjs (vanuit cloudflare/statistiek)
import { DatabaseSync } from "node:sqlite";
import { readFileSync } from "node:fs";
import { gzipSync } from "node:zlib";
import { randomBytes } from "node:crypto";
const require_random = (n) => randomBytes(n);
import worker from "../src/index.js";

const db = new DatabaseSync(":memory:");
db.exec(readFileSync(new URL("../schema.sql", import.meta.url), "utf8"));
const D1 = {
  prepare(sql) {
    const st = db.prepare(sql.replace(/\?(\d+)/g, "?"));
    // node:sqlite ondersteunt ?NNN niet overal: we nummeren om naar de volgorde in de SQL
    const order = [...sql.matchAll(/\?(\d+)/g)].map((m) => Number(m[1]) - 1);
    let args = [];
    const b = (v) => (v === undefined ? null : typeof v === "boolean" ? (v ? 1 : 0) : v);
    return {
      bind(...a) { args = order.length ? order.map((i) => b(a[i])) : a.map(b); return this; },
      async run() { st.run(...args); return { success: true, meta: { size_after: 123456 } }; },
      async all() { return { results: st.all(...args) }; },
      async first() { return st.get(...args) ?? null; },
    };
  },
};
const store = new Map();
const R2 = {
  async put(k, v) { store.set(k, new Uint8Array(v)); },
  async get(k) { return store.has(k) ? { body: store.get(k) } : null; },
  async delete(keys) { for (const k of [].concat(keys)) store.delete(k); },
  async list({ prefix = "" } = {}) { return { objects: [...store].filter(([k]) => k.startsWith(prefix)).map(([key, v]) => ({ key, size: v.length })), truncated: false }; },
};
const env = { DB: D1, LOGS: R2, INGEST_TOKEN: "geheim-123", VIEW_PASSWORD: "kijk" };
const ID = "0123456789abcdef0123456789abcdef";
let fails = 0;
const ok = (c, m) => { console.log((c ? "OK   " : "FOUT ") + m); if (!c) fails++; };
const req = (path, init = {}) => worker.fetch(new Request("https://x.test" + path, init), env);
const post = (path, body, tok = "geheim-123", extra = {}) => req(path, { method: "POST",
  headers: { Authorization: "Bearer " + tok, "Content-Type": "application/json", ...extra }, body });
const view = { headers: { Authorization: "Basic " + btoa("x:kijk") } };

ok((await post("/v1/ping", JSON.stringify({ id: ID }), "fout")).status === 401, "fout token → 401");
ok((await post("/v1/ping", JSON.stringify({ id: "kort" }))).status === 400, "ongeldig id → 400");
ok((await post("/v1/ping", "x".repeat(70000))).status === 400, "te groot → 400");
ok((await post("/v1/ping", JSON.stringify({ id: ID, versie: "v1.0.57", os: "Windows", soort: "release", minuten: 30, cameras: 3, tellers: { presets: 12, volg_minuten: 5.5 } }))).status === 200, "ping");
ok((await post("/v1/ping", JSON.stringify({ id: ID, versie: "v1.0.57", os: "Windows", minuten: 20, tellers: { presets: 3 } }))).status === 200, "tweede ping zelfde dag");
const p = db.prepare("SELECT * FROM pings").all();
ok(p.length === 1 && p[0].minuten === 50 && p[0].presets === 15, "pings opgeteld per dag: " + JSON.stringify(p.map((r) => [r.minuten, r.presets])));
const S = (sessie, versie, buiten, s) => JSON.stringify({ id: ID, sessie, versie, camera: "Camera 1", start: 1765000000 + s, gemeten_s: s, buiten_pct: buiten, kwijt_pct: 1, afwijking: 0.08, omk_min: 6, wissels: 2, fps: 6, beeldhoek: 22, gain: 0.4, vertraging: 0.3, graden_per_stap: { "1": 1.7 } });
ok((await post("/v1/sessie", S("aa11", "v1.0.56", 20, 600))).status === 200, "sessie 1");
ok((await post("/v1/sessie", S("bb22", "v1.0.57", 10, 1800))).status === 200, "sessie 2");
ok((await post("/v1/sessie", S("bb22", "v1.0.57", 10, 1800))).status === 200, "sessie 2 dubbel (vervangen)");
ok((await post("/v1/sessie", JSON.stringify({ id: ID }))).status === 400, "sessie zonder id → 400");
const gz = gzipSync("﻿tijd;klok;camera\n1765000000,1;19:00:00;Camera 1\n");
ok((await post("/v1/meetlog", "niet gzip", "geheim-123", { "X-PTZ-Id": ID, "Content-Type": "application/gzip" })).status === 400, "meetlog zonder gzip → 400");
const ml = await post("/v1/meetlog", gz, "geheim-123", { "X-PTZ-Id": ID, "X-PTZ-Versie": "v1.0.57", "X-PTZ-Regels": "1", "X-PTZ-Van": "1765000000.1", "X-PTZ-Tot": "1765000000.1", "Content-Type": "application/gzip" });
const mlj = await ml.json();
ok(ml.status === 200 && store.size === 1, "meetlog in R2: " + mlj.key);
ok((await req("/api/overzicht")).status === 401, "overzicht zonder wachtwoord → 401");
ok((await req("/api/overzicht", { headers: { Authorization: "Basic " + btoa("x:fout") } })).status === 401, "fout wachtwoord → 401");
const o = await (await req("/api/overzicht", view)).json();
ok(o.actief7 === 1 && o.totaal === 1, "actieve installaties");
ok(o.perVersie.length === 2 && o.perVersie[1].buiten === 10 && o.perVersie[0].versie === "v1.0.56", "per versie: " + JSON.stringify(o.perVersie.map((r) => [r.versie, r.buiten, r.sessies])));
ok(o.sessies.length === 2 && o.logs.length === 1 && o.weken.length === 1, "sessies, logs, weken");
const f = await req("/bestand/" + encodeURIComponent(mlj.key), view);
ok(f.status === 200 && (f.headers.get("Content-Disposition") || "").includes("ptz-meetlog-"), "meetlog downloaden");
ok((await req("/bestand/" + encodeURIComponent("../geheim"), view)).status === 404, "padtruc → 404");
const csv = await (await req("/api/sessies.csv", view)).text();
ok(csv.split("\n").length === 4 && csv.includes("v1.0.57") && csv.includes('"{""1"":1.7}"'), "sessies als CSV");
const page = await (await req("/", view)).text();
ok(page.includes("PTZ Control · statistiek"), "overzichtspagina");
ok((await worker.fetch(new Request("https://x.test/v1/ping", { method: "POST", body: "{}" }), { ...env, INGEST_TOKEN: "" })).status === 503, "zonder INGEST_TOKEN → 503");
// grenzen per installatie per dag (kleine grenzen via variabelen)
const env2 = { ...env, LIMIT_SESSIE: "3", LIMIT_PING: "2", LIMIT_NIEUW: "2", LIMIT_MEETLOG_MB: "1" };
const req2 = (path, body, extra = {}) => worker.fetch(new Request("https://x.test" + path, { method: "POST",
  headers: { Authorization: "Bearer geheim-123", "Content-Type": "application/json", ...extra }, body }), env2);
const ID2 = "11111111111111111111111111111111", ID3 = "22222222222222222222222222222222", ID4 = "33333333333333333333333333333333";
const codes = [];
for (let i = 0; i < 4; i++) codes.push((await req2("/v1/sessie", JSON.stringify({ id: ID2, sessie: "c" + i, gemeten_s: 60 }))).status);
ok(codes.join() === "200,200,200,429", "max. sessies per dag: " + codes.join());
const pc = [];
for (let i = 0; i < 3; i++) pc.push((await req2("/v1/ping", JSON.stringify({ id: ID2 }))).status);
ok(pc.join() === "200,200,429", "max. seintjes per dag: " + pc.join());
// nieuwe installaties: ID (eerste test) en ID2 zijn vandaag al nieuw -> grens 2 bereikt
const nw = await req2("/v1/ping", JSON.stringify({ id: ID3 }));
ok(nw.status === 429 && (await nw.json()).error.includes("nieuwe installaties"), "max. nieuwe installaties per dag");
ok((await req2("/v1/meetlog", gzipSync("tijd\n1\n"), { "X-PTZ-Id": ID, "Content-Type": "application/gzip" })).status === 200, "bekende installatie mag nog (nieuwe-installatiegrens telt niet)");
const big = gzipSync(Buffer.alloc(3 * 1024 * 1024, 65));   // klein ingepakt; grens telt de ingepakte bytes
const ml1 = await req2("/v1/meetlog", big, { "X-PTZ-Id": ID, "Content-Type": "application/gzip" });
const rnd = gzipSync(require_random(1200 * 1024));
const ml2 = await req2("/v1/meetlog", rnd, { "X-PTZ-Id": ID, "Content-Type": "application/gzip" });
ok(ml1.status === 200 && ml2.status === 429, "max. MB meetlog per dag: " + ml1.status + "," + ml2.status);
const o2 = await (await req("/api/overzicht", view)).json();
ok(o2.geweigerd7 === 4, "geweigerde verzoeken geteld: " + o2.geweigerd7);
ok(!db.prepare("SELECT * FROM installaties WHERE id = ?").get(ID3), "geweigerde nieuwe installatie niet opgeslagen");

const o3 = (await (await req("/api/overzicht", view)).json()).opslag;
const r2tot = [...store.values()].reduce((a, v) => a + v.length, 0);
ok(o3.db_bytes === 123456 && o3.r2_bytes === r2tot && o3.r2_files === store.size && o3.rows.sessies === db.prepare("SELECT COUNT(*) AS n FROM sessies").get().n && o3.db_free === 5 * 1024 ** 3,
  "opslag: database, meetlogs, aantallen: " + JSON.stringify(o3));

// oude gegevens verwijderen
const rm = (body, extra = {}) => req("/api/opruimen", { method: "POST", headers: { Authorization: "Basic " + btoa("x:kijk"), "Content-Type": "application/json", "X-PTZ-Opruimen": "1", ...extra }, body: JSON.stringify(body) });
ok((await req("/api/opruimen", { method: "POST", body: "{}" })).status === 401, "opruimen zonder wachtwoord → 401");
ok((await worker.fetch(new Request("https://x.test/api/opruimen", { method: "POST", headers: { Authorization: "Basic " + btoa("x:kijk") }, body: "{}" }), env)).status === 403, "opruimen zonder eigen kop (CSRF) → 403");
db.prepare("UPDATE meetlogs SET ontvangen = ontvangen - 400 * 86400 WHERE rowid = (SELECT MIN(rowid) FROM meetlogs)").run();
const oldKey = db.prepare("SELECT key FROM meetlogs ORDER BY ontvangen LIMIT 1").get().key;
const nSess = db.prepare("SELECT COUNT(*) AS n FROM sessies").get().n;
const rr = await (await rm({ dagen: 180, meetlogs: true })).json();
ok(rr.ok && rr.meetlogs === 1 && !store.has(oldKey) && !db.prepare("SELECT 1 FROM meetlogs WHERE key = ?").get(oldKey), "oude meetlog uit R2 en database: " + JSON.stringify(rr));
ok(db.prepare("SELECT COUNT(*) AS n FROM sessies").get().n === nSess, "sessies blijven als ze niet aangevinkt zijn");
const ra = await (await rm({ dagen: 0, meetlogs: true, sessies: true, pings: true })).json();
ok(ra.ok && store.size === 0 && db.prepare("SELECT COUNT(*) AS n FROM sessies").get().n === 0 && db.prepare("SELECT COUNT(*) AS n FROM pings").get().n === 0, "alles verwijderen: " + JSON.stringify(ra));
ok((await (await rm({ dagen: -1, meetlogs: true })).json()).error, "ongeldig aantal dagen geweigerd");

console.log(fails ? `\n${fails} FOUT(EN)` : "\nALLES OK");
process.exit(fails ? 1 : 0);
