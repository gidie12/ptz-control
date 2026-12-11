// Cloudflare Worker: statistiek van PTZ Control.
// Ontvangt (met INGEST_TOKEN) het dagelijkse seintje, samenvattingen per volgsessie en meetlogs, en toont
// (met VIEW_PASSWORD) een overzichtspagina. Opslag: D1 (`DB`) en R2 (`LOGS`). Zie README.md in deze map.

const MAX_JSON = 64 * 1024;
const MAX_LOG = 50 * 1024 * 1024;
const ID_RE = /^[0-9a-f]{32}$/;

// Grenzen per installatie per dag (tegen misbruik van het token; normaal gebruik blijft er ver onder).
// Aan te passen met variabelen in wrangler.toml ([vars]) zonder de code te wijzigen.
const LIMITS = { ping: 5, sessie: 50, meetlog: 50, meetlog_mb: 200, nieuw: 5 };
function limit(env, k) {
  const v = Number(env["LIMIT_" + k.toUpperCase()]);
  return Number.isFinite(v) && v > 0 ? v : LIMITS[k];
}
const today = () => new Date().toISOString().slice(0, 10);

// Mag deze installatie vandaag nog iets van deze soort sturen? Zo ja: meteen meetellen. Anders null + reden.
async function allow(env, id, soort, bytes = 0) {
  const dag = today();
  const known = await env.DB.prepare("SELECT 1 AS x FROM installaties WHERE id = ?1").bind(id).first();
  if (!known) {
    const nieuw = await env.DB.prepare("SELECT COUNT(*) AS n FROM installaties WHERE eerst = ?1").bind(dag).first();
    if ((nieuw ? nieuw.n : 0) >= limit(env, "nieuw")) return "te veel nieuwe installaties vandaag";
  }
  const q = await env.DB.prepare("SELECT n, bytes FROM quota WHERE id = ?1 AND dag = ?2 AND soort = ?3").bind(id, dag, soort).first();
  const n = q ? q.n : 0, b = q ? q.bytes : 0;
  if (n + 1 > limit(env, soort)) return "dagelijkse grens bereikt (" + soort + ")";
  if (soort === "meetlog" && b + bytes > limit(env, "meetlog_mb") * 1024 * 1024) return "dagelijkse grens bereikt (meetlog, MB)";
  if (!known) await env.DB.prepare("INSERT OR IGNORE INTO installaties (id, eerst) VALUES (?1, ?2)").bind(id, dag).run();
  await env.DB.prepare(
    `INSERT INTO quota (id, dag, soort, n, bytes) VALUES (?1, ?2, ?3, 1, ?4)
     ON CONFLICT(id, dag, soort) DO UPDATE SET n = n + 1, bytes = bytes + ?4`).bind(id, dag, soort, bytes).run();
  return null;
}

async function refuse(env, why) {
  await env.DB.prepare(
    `INSERT INTO quota (id, dag, soort, n, bytes) VALUES ('*', ?1, 'geweigerd', 1, 0)
     ON CONFLICT(id, dag, soort) DO UPDATE SET n = n + 1`).bind(today()).run();
  return json({ error: why }, 429);
}

export default {
  async fetch(request, env) {
    try {
      return await route(request, env);
    } catch (e) {
      return json({ error: "serverfout: " + (e && e.message ? e.message : e) }, 500);
    }
  },
};

async function route(request, env) {
  const url = new URL(request.url);
  const p = url.pathname;
  if (request.method === "POST" && p.startsWith("/v1/")) {
    if (!env.INGEST_TOKEN) return json({ error: "INGEST_TOKEN is niet ingesteld" }, 503);
    const auth = request.headers.get("Authorization") || "";
    if (!same(auth, "Bearer " + env.INGEST_TOKEN)) return json({ error: "token klopt niet" }, 401);
    if (p === "/v1/ping") return ping(request, env);
    if (p === "/v1/sessie") return sessie(request, env);
    if (p === "/v1/meetlog") return meetlog(request, env);
    return json({ error: "onbekend" }, 404);
  }
  if (request.method === "POST" && p === "/api/opruimen") {
    const denied = checkView(request, env);
    if (denied) return denied;
    // tegen CSRF: een andere website kan deze kop niet meesturen (geen CORS), het wachtwoord gaat wel vanzelf mee
    if (request.headers.get("X-PTZ-Opruimen") !== "1") return json({ error: "kop X-PTZ-Opruimen ontbreekt" }, 403);
    let b;
    try { b = await request.json(); } catch (e) { return json({ error: "geen JSON" }, 400); }
    return json(await opruimen(env, b || {}));
  }
  if (request.method === "GET") {
    const denied = checkView(request, env);
    if (denied) return denied;
    if (p === "/" || p === "/overzicht") return new Response(PAGE, { headers: { "Content-Type": "text/html; charset=utf-8", ...NOCACHE } });
    if (p === "/api/overzicht") return json(await overzicht(env));
    if (p === "/api/sessies.csv") return sessiesCsv(env);
    if (p.startsWith("/bestand/")) return bestand(decodeURIComponent(p.slice(9)), env);
  }
  return json({ error: "niet gevonden" }, 404);
}

const NOCACHE = { "Cache-Control": "no-store" };

function json(obj, status = 200) {
  return new Response(JSON.stringify(obj), { status, headers: { "Content-Type": "application/json", ...NOCACHE } });
}

// tijd-constante vergelijking (geen lekken via de responstijd)
function same(a, b) {
  const x = new TextEncoder().encode(a), y = new TextEncoder().encode(b);
  let d = x.length ^ y.length;
  for (let i = 0; i < Math.max(x.length, y.length); i++) d |= (x[i] || 0) ^ (y[i] || 0);
  return d === 0;
}

function checkView(request, env) {
  if (!env.VIEW_PASSWORD) return new Response("Stel eerst VIEW_PASSWORD in (npx wrangler secret put VIEW_PASSWORD).", { status: 503 });
  const h = request.headers.get("Authorization") || "";
  if (h.startsWith("Basic ")) {
    let pw = "";
    try { pw = atob(h.slice(6)).split(":").slice(1).join(":"); } catch (e) { pw = ""; }
    if (same(pw, env.VIEW_PASSWORD)) return null;
  }
  return new Response("Wachtwoord nodig", { status: 401, headers: { "WWW-Authenticate": 'Basic realm="PTZ statistiek", charset="UTF-8"', ...NOCACHE } });
}

async function readJson(request) {
  const len = Number(request.headers.get("Content-Length") || 0);
  if (len > MAX_JSON) throw new Bad("te groot");
  const text = await request.text();
  if (text.length > MAX_JSON) throw new Bad("te groot");
  let body;
  try { body = JSON.parse(text); } catch (e) { throw new Bad("geen JSON"); }
  if (!body || typeof body !== "object" || !ID_RE.test(String(body.id || ""))) throw new Bad("id ontbreekt");
  return body;
}

class Bad extends Error {}

function num(v) { const n = Number(v); return Number.isFinite(n) ? n : null; }
function str(v, max = 40) { return v === undefined || v === null ? null : String(v).slice(0, max); }

async function ping(request, env) {
  let b;
  try { b = await readJson(request); } catch (e) { if (e instanceof Bad) return json({ error: e.message }, 400); throw e; }
  const no = await allow(env, b.id, "ping");
  if (no) return refuse(env, no);
  const dag = today();
  const t = b.tellers || {};
  await env.DB.prepare(
    `INSERT INTO pings (id, dag, versie, os, soort, minuten, volg_minuten, presets, cameras, data)
     VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10)
     ON CONFLICT(id, dag) DO UPDATE SET versie = ?3, os = ?4, soort = ?5, minuten = minuten + ?6,
       volg_minuten = volg_minuten + ?7, presets = presets + ?8, cameras = ?9, data = ?10`)
    .bind(b.id, dag, str(b.versie), str(b.os), str(b.soort), Math.max(0, Math.round(num(b.minuten) || 0)),
      Math.max(0, num(t.volg_minuten) || 0), Math.max(0, Math.round(num(t.presets) || 0)), num(b.cameras),
      JSON.stringify(b).slice(0, MAX_JSON))
    .run();
  return json({ ok: true });
}

async function sessie(request, env) {
  let b;
  try { b = await readJson(request); } catch (e) { if (e instanceof Bad) return json({ error: e.message }, 400); throw e; }
  const sid = String(b.sessie || "").replace(/[^0-9a-f]/g, "").slice(0, 16);
  if (!sid) return json({ error: "sessie ontbreekt" }, 400);
  const no = await allow(env, b.id, "sessie");
  if (no) return refuse(env, no);
  await env.DB.prepare(
    `INSERT OR REPLACE INTO sessies (sid, id, sessie, start, versie, camera, gemeten_s, buiten_pct, kwijt_pct,
       afwijking, omk_min, wissels, fps, beeldhoek, gain, vertraging, oefenstand, data)
     VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13, ?14, ?15, ?16, ?17, ?18)`)
    .bind(b.id + ":" + sid, b.id, sid, Math.round(num(b.start) || Date.now() / 1000), str(b.versie), str(b.camera, 20),
      num(b.gemeten_s), num(b.buiten_pct), num(b.kwijt_pct), num(b.afwijking), num(b.omk_min), num(b.wissels),
      num(b.fps), num(b.beeldhoek), num(b.gain), num(b.vertraging), b.oefenstand ? 1 : 0,
      JSON.stringify(b).slice(0, MAX_JSON))
    .run();
  return json({ ok: true });
}

async function meetlog(request, env) {
  const id = request.headers.get("X-PTZ-Id") || "";
  if (!ID_RE.test(id)) return json({ error: "id ontbreekt" }, 400);
  const len = Number(request.headers.get("Content-Length") || 0);
  if (len > MAX_LOG) return json({ error: "te groot" }, 413);
  const buf = await request.arrayBuffer();
  if (buf.byteLength > MAX_LOG) return json({ error: "te groot" }, 413);
  const u8 = new Uint8Array(buf);
  if (u8.length < 2 || u8[0] !== 0x1f || u8[1] !== 0x8b) return json({ error: "geen gzip" }, 400);
  const no = await allow(env, id, "meetlog", buf.byteLength);
  if (no) return refuse(env, no);
  const now = new Date();
  const rand = crypto.getRandomValues(new Uint8Array(4)).reduce((s, x) => s + x.toString(16).padStart(2, "0"), "");
  const key = `meetlog/${id.slice(0, 8)}/${now.toISOString().slice(0, 10)}/${now.getTime()}-${rand}.csv.gz`;
  const versie = str(request.headers.get("X-PTZ-Versie"));
  await env.LOGS.put(key, buf, { httpMetadata: { contentType: "application/gzip" }, customMetadata: { id, versie: versie || "" } });
  await env.DB.prepare(
    `INSERT INTO meetlogs (key, id, ontvangen, versie, bytes, regels, van, tot) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)`)
    .bind(key, id, Math.round(now.getTime() / 1000), versie, buf.byteLength,
      Math.round(num(request.headers.get("X-PTZ-Regels")) || 0),
      num(request.headers.get("X-PTZ-Van")), num(request.headers.get("X-PTZ-Tot")))
    .run();
  return json({ ok: true, key });
}

async function bestand(key, env) {
  if (!/^meetlog\/[0-9a-f]{8}\/\d{4}-\d{2}-\d{2}\/[0-9]+-[0-9a-f]+\.csv\.gz$/.test(key)) return json({ error: "niet gevonden" }, 404);
  const obj = await env.LOGS.get(key);
  if (!obj) return json({ error: "niet gevonden" }, 404);
  const name = "ptz-meetlog-" + key.split("/").slice(2).join("-");
  return new Response(obj.body, { headers: { "Content-Type": "application/gzip", "Content-Disposition": `attachment; filename="${name}"`, ...NOCACHE } });
}

async function all(env, sql, ...args) {
  const r = await env.DB.prepare(sql).bind(...args).all();
  return r.results || [];
}

// Opslag: grootte van de database (D1 geeft die mee bij elke query) en van de meetlogs in R2 (bij elkaar opgeteld).
const FREE_DB = 5 * 1024 ** 3, FREE_R2 = 10 * 1024 ** 3;   // gratis deel van Cloudflare
async function opslag(env) {
  let db = null;
  try {
    const r = await env.DB.prepare("SELECT 1").run();
    db = r && r.meta && Number.isFinite(r.meta.size_after) ? r.meta.size_after : null;
  } catch (e) { db = null; }
  const rij = async (t) => { const [x] = await all(env, `SELECT COUNT(*) AS n FROM ${t}`); return x ? x.n : 0; };
  let r2 = 0, files = 0, cursor, pages = 0;
  try {
    do {   // hooguit 20.000 bestanden tellen (≈ 150 jaar wekelijkse diensten)
      const l = await env.LOGS.list({ prefix: "meetlog/", cursor, limit: 1000 });
      for (const o of l.objects || []) { r2 += o.size || 0; files++; }
      cursor = l.truncated ? l.cursor : undefined;
    } while (cursor && ++pages < 20);
  } catch (e) { r2 = null; }
  return { db_bytes: db, db_free: FREE_DB, rows: { pings: await rij("pings"), sessies: await rij("sessies"), meetlogs: await rij("meetlogs") },
    r2_bytes: r2, r2_files: files, r2_free: FREE_R2 };
}

// Oude gegevens verwijderen (vanaf de overzichtspagina): alles van vóór `dagen` dagen geleden, per soort.
async function opruimen(env, b) {
  const dagen = Math.round(Number(b.dagen));
  if (!Number.isFinite(dagen) || dagen < 0 || dagen > 3650) return { error: "aantal dagen klopt niet" };
  // 0 = alles (ook van vandaag)
  const grens = dagen === 0 ? 1e12 : Math.floor(Date.now() / 1000) - dagen * 86400;
  const grensDag = dagen === 0 ? "9999-12-31" : new Date(grens * 1000).toISOString().slice(0, 10);
  const out = { dagen, meetlogs: 0, mb: 0, sessies: 0, pings: 0 };
  if (b.meetlogs) {
    for (;;) {
      const rows = await all(env, "SELECT key, bytes FROM meetlogs WHERE ontvangen < ?1 LIMIT 500", grens);
      if (!rows.length) break;
      await env.LOGS.delete(rows.map((r) => r.key));
      for (const r of rows) {
        await env.DB.prepare("DELETE FROM meetlogs WHERE key = ?1").bind(r.key).run();
        out.meetlogs++; out.mb += (r.bytes || 0) / 1048576;
      }
    }
    out.mb = Math.round(out.mb * 10) / 10;
  }
  const count = async (sql, ...a) => { const [x] = await all(env, sql, ...a); return x ? x.n : 0; };
  if (b.sessies) {
    out.sessies = await count("SELECT COUNT(*) AS n FROM sessies WHERE start < ?1", grens);
    await env.DB.prepare("DELETE FROM sessies WHERE start < ?1").bind(grens).run();
  }
  if (b.pings) {
    out.pings = await count("SELECT COUNT(*) AS n FROM pings WHERE dag < ?1", grensDag);
    await env.DB.prepare("DELETE FROM pings WHERE dag < ?1").bind(grensDag).run();
  }
  // tellers van de daggrenzen zijn na een dag niet meer nodig
  const oud = new Date(Date.now() - 31 * 86400000).toISOString().slice(0, 10);
  await env.DB.prepare("DELETE FROM quota WHERE dag < ?1").bind(oud).run();
  return { ok: true, ...out };
}

async function overzicht(env) {
  const now = Math.floor(Date.now() / 1000);
  const dag = (s) => new Date((now - s) * 1000).toISOString().slice(0, 10);
  const [act7] = await all(env, "SELECT COUNT(DISTINCT id) AS n FROM pings WHERE dag >= ?1", dag(7 * 86400));
  const [act30] = await all(env, "SELECT COUNT(DISTINCT id) AS n FROM pings WHERE dag >= ?1", dag(30 * 86400));
  const [tot] = await all(env, "SELECT COUNT(DISTINCT id) AS n FROM pings");
  const weken = await all(env,
    `SELECT strftime('%Y-%W', dag) AS week, MIN(dag) AS van, COUNT(DISTINCT id) AS installaties,
            ROUND(SUM(minuten) / 60.0, 1) AS uren, ROUND(SUM(volg_minuten) / 60.0, 1) AS volg_uren, SUM(presets) AS presets
     FROM pings WHERE dag >= ?1 GROUP BY week ORDER BY week`, dag(26 * 7 * 86400));
  const versies = await all(env,
    `SELECT p.versie AS versie, p.os AS os, COUNT(*) AS installaties, MAX(p.dag) AS laatst
     FROM pings p JOIN (SELECT id, MAX(dag) AS dag FROM pings GROUP BY id) l ON l.id = p.id AND l.dag = p.dag
     WHERE p.dag >= ?1 GROUP BY p.versie, p.os ORDER BY laatst DESC`, dag(60 * 86400));
  // volgen: per versie en per week, gewogen naar gemeten tijd (een sessie van een uur telt zwaarder dan van een minuut)
  const W = `COUNT(*) AS sessies, ROUND(SUM(gemeten_s) / 3600.0, 2) AS uren,
     ROUND(SUM(buiten_pct * gemeten_s) / SUM(gemeten_s), 1) AS buiten, ROUND(SUM(kwijt_pct * gemeten_s) / SUM(gemeten_s), 1) AS kwijt,
     ROUND(SUM(afwijking * gemeten_s) / SUM(gemeten_s), 3) AS afwijking, ROUND(SUM(omk_min * gemeten_s) / SUM(gemeten_s), 1) AS omk,
     ROUND(SUM(wissels) * 3600.0 / SUM(gemeten_s), 1) AS wissels_uur, ROUND(SUM(fps * gemeten_s) / SUM(gemeten_s), 1) AS fps`;
  const perVersie = await all(env,
    `SELECT versie, ${W}, MIN(start) AS eerst FROM sessies WHERE gemeten_s > 0 AND oefenstand = 0 GROUP BY versie ORDER BY eerst`);
  const perWeek = await all(env,
    `SELECT strftime('%Y-%W', start, 'unixepoch') AS week, MIN(date(start, 'unixepoch')) AS van, ${W}
     FROM sessies WHERE gemeten_s > 0 AND oefenstand = 0 AND start >= ?1 GROUP BY week ORDER BY week`, now - 26 * 7 * 86400);
  const perCamera = await all(env,
    `SELECT camera, ${W} FROM sessies WHERE gemeten_s > 0 AND oefenstand = 0 AND start >= ?1 GROUP BY camera ORDER BY camera`, now - 60 * 86400);
  const sessies = await all(env,
    `SELECT sid, start, versie, camera, gemeten_s, buiten_pct, kwijt_pct, afwijking, omk_min, wissels, fps, beeldhoek,
            gain, vertraging, oefenstand FROM sessies ORDER BY start DESC LIMIT 100`);
  const logs = await all(env, "SELECT key, ontvangen, versie, bytes, regels, van, tot FROM meetlogs ORDER BY ontvangen DESC LIMIT 100");
  const [ref] = await all(env, "SELECT COALESCE(SUM(n), 0) AS n FROM quota WHERE id = '*' AND soort = 'geweigerd' AND dag >= ?1", dag(7 * 86400));
  return { nu: now, geweigerd7: ref ? ref.n : 0, opslag: await opslag(env), actief7: act7 ? act7.n : 0, actief30: act30 ? act30.n : 0, totaal: tot ? tot.n : 0,
    weken, versies, perVersie, perWeek, perCamera, sessies, logs };
}

async function sessiesCsv(env) {
  const rows = await all(env, "SELECT data FROM sessies ORDER BY start");
  const keys = ["start", "versie", "camera", "oefenstand", "duur_s", "gemeten_s", "in_beeld_pct", "buiten_pct", "kwijt_pct",
    "afwijking", "omk_min", "cmd_min", "max_stap_pct", "positie_pct", "beeldhoek", "personen", "wissels", "wacht", "twijfel",
    "gebaar", "fps", "detectie_ms", "beeld_leeftijd_ms", "commando_ms", "gain", "vertraging", "gain_gemeten", "uit_geheugen",
    "graden_per_stap", "afstelling", "kader_breedte", "kader_x", "detector", "aangeklikt", "gezicht", "grenzen", "geen_beeld_pct", "sessie"];
  const cell = (v) => {
    if (v === undefined || v === null) return "";
    if (typeof v === "object") v = JSON.stringify(v);
    if (typeof v === "number") return String(v).replace(".", ",");
    if (typeof v === "boolean") return v ? "1" : "0";
    v = String(v);
    return /[;"\n]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v;
  };
  const lines = ["﻿" + keys.join(";")];
  for (const r of rows) {
    let d;
    try { d = JSON.parse(r.data); } catch (e) { continue; }
    lines.push(keys.map((k) => cell(d[k])).join(";"));
  }
  return new Response(lines.join("\n") + "\n", { headers: { "Content-Type": "text/csv; charset=utf-8",
    "Content-Disposition": 'attachment; filename="ptz-volgsessies.csv"', ...NOCACHE } });
}

// ---------------------------------------------------------------- overzichtspagina
const PAGE = `<!doctype html>
<html lang="nl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>PTZ Control · statistiek</title>
<style>
:root{--bg:#f4f6fb;--panel:#fff;--txt:#1e2433;--muted:#6b7385;--line:#e3e7ef;--accent:#4f46e5;--accent2:#a5b4fc;--ok:#16a34a;--warn:#d97706;--live:#dc2626;--hdr:#1b2140}
*{box-sizing:border-box}body{margin:0;font:14px/1.45 Inter,system-ui,sans-serif;background:var(--bg);color:var(--txt)}
header{background:var(--hdr);color:#e8ebf7;padding:14px 20px;display:flex;align-items:center;gap:12px}
header h1{font-size:17px;margin:0;font-weight:600}header .sp{flex:1}header a{color:#c7d2fe;font-size:13px}
main{max-width:1180px;margin:0 auto;padding:16px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin-bottom:12px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:14px 16px;box-shadow:0 1px 2px rgba(20,30,60,.05);margin-bottom:12px}
.kpi .v{font-size:26px;font-weight:650}.kpi .l{color:var(--muted);font-size:12.5px}
h2{font-size:15px;margin:0 0 10px}p.note{color:var(--muted);font-size:12.5px;margin:4px 0 10px}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:12px}.grid2>*,main>*{min-width:0}@media(max-width:820px){.grid2{grid-template-columns:1fr}}
table{width:100%;border-collapse:collapse;font-size:13px}th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line);white-space:nowrap}
th{color:var(--muted);font-weight:500}td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}
.scroll{overflow-x:auto}.good{color:var(--ok)}.bad{color:var(--live)}.tag{font-size:11px;background:#fef3c7;color:#92400e;border-radius:999px;padding:1px 7px}
svg text{font:11px Inter,system-ui,sans-serif;fill:var(--muted)}a{color:var(--accent)}
.leg{display:flex;gap:14px;font-size:12px;color:var(--muted);margin-top:4px}.leg i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:5px;vertical-align:-1px}
</style></head><body>
<header><h1>PTZ Control · statistiek</h1><span class="sp"></span><a href="/api/sessies.csv">Alle volgsessies (CSV)</a></header>
<main id="m"><p class="note">Laden…</p></main>
<script>
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const nl = (v, d = 1) => v === null || v === undefined ? "–" : Number(v).toLocaleString("nl-NL", {minimumFractionDigits: d, maximumFractionDigits: d});
const dt = (s) => s ? new Date(s * 1000).toLocaleString("nl-NL", {dateStyle: "short", timeStyle: "short"}) : "–";
function bars(rows, key, label, color, W = 520) {
  const H = 150, P = 26, n = rows.length || 1, max = Math.max(1, ...rows.map((r) => r[key] || 0));
  const bw = (W - P * 2) / n;
  let s = '<svg viewBox="0 0 ' + W + ' ' + (H + 22) + '" width="100%">';
  rows.forEach((r, i) => {
    const h = (r[key] || 0) / max * (H - 10), x = P + i * bw;
    s += '<rect x="' + (x + 2) + '" y="' + (H - h) + '" width="' + Math.max(2, bw - 4) + '" height="' + h + '" rx="3" fill="' + color + '"><title>' + esc(r.van) + ': ' + nl(r[key], 1) + ' ' + label + '</title></rect>';
    if (n <= 14 || i % Math.ceil(n / 10) === 0) s += '<text x="' + (x + bw / 2) + '" y="' + (H + 15) + '" text-anchor="middle">' + esc((r.van || "").slice(5)) + '</text>';
  });
  s += '<text x="2" y="12">' + nl(max, max < 10 ? 1 : 0) + '</text></svg>';
  return s;
}
function lines(rows, series, W = 520) {
  const H = 170, P = 30, n = rows.length;
  if (n < 1) return '<p class="note">Nog geen volgsessies.</p>';
  const max = Math.max(5, ...rows.flatMap((r) => series.map((sr) => r[sr.k] || 0)));
  const X = (i) => P + (n === 1 ? (W - 2 * P) / 2 : i * (W - 2 * P) / (n - 1)), Y = (v) => H - (v || 0) / max * (H - 12);
  let s = '<svg viewBox="0 0 ' + W + ' ' + (H + 22) + '" width="100%">';
  for (let g = 0; g <= 4; g++) { const y = H - g * (H - 12) / 4; s += '<line x1="' + P + '" x2="' + (W - 6) + '" y1="' + y + '" y2="' + y + '" stroke="#e3e7ef"/><text x="2" y="' + (y + 4) + '">' + Math.round(max * g / 4) + '%</text>'; }
  for (const sr of series) {
    s += '<polyline fill="none" stroke="' + sr.c + '" stroke-width="2.2" points="' + rows.map((r, i) => X(i) + ',' + Y(r[sr.k])).join(" ") + '"/>';
    rows.forEach((r, i) => { s += '<circle cx="' + X(i) + '" cy="' + Y(r[sr.k]) + '" r="3.2" fill="' + sr.c + '"><title>' + esc(r.versie || r.van) + ': ' + sr.l + ' ' + nl(r[sr.k]) + '%</title></circle>'; });
  }
  rows.forEach((r, i) => { if (n <= 12 || i % Math.ceil(n / 10) === 0) s += '<text x="' + X(i) + '" y="' + (H + 15) + '" text-anchor="middle">' + esc(r.versie || (r.van || "").slice(5)) + '</text>'; });
  return s + '</svg><div class="leg">' + series.map((sr) => '<span><i style="background:' + sr.c + '"></i>' + sr.l + '</span>').join("") + '</div>';
}
function trend(rows, k) {
  if (rows.length < 2) return "";
  const a = rows[rows.length - 2][k], b = rows[rows.length - 1][k];
  if (a === null || b === null) return "";
  return b < a ? ' <span class="good">▼ beter</span>' : b > a ? ' <span class="bad">▲ slechter</span>' : "";
}
const vtab = (rows, first) => '<div class="scroll"><table><tr><th>' + first + '</th><th class="n">Sessies</th><th class="n">Uren</th><th class="n">Buiten kader</th><th class="n">Uit beeld</th><th class="n">Afwijking</th><th class="n">Omk./min</th><th class="n">Wissels/uur</th><th class="n">Beelden/s</th></tr>' +
  rows.map((r) => '<tr><td>' + esc(r.versie || r.camera || r.van) + '</td><td class="n">' + r.sessies + '</td><td class="n">' + nl(r.uren, 1) + '</td><td class="n">' + nl(r.buiten) + '%</td><td class="n">' + nl(r.kwijt) + '%</td><td class="n">' + nl(r.afwijking, 3) + '</td><td class="n">' + nl(r.omk) + '</td><td class="n">' + nl(r.wissels_uur) + '</td><td class="n">' + nl(r.fps) + '</td></tr>').join("") + '</table></div>';
async function load() {
  const d = await (await fetch("/api/overzicht", {cache: "no-store"})).json();
  const lastWeek = d.weken[d.weken.length - 1] || {};
  let h = '<div class="kpis">' +
    '<div class="card kpi"><div class="v">' + d.actief7 + '</div><div class="l">actieve installaties (7 dagen)</div></div>' +
    '<div class="card kpi"><div class="v">' + d.actief30 + '</div><div class="l">actief (30 dagen) · ' + d.totaal + ' ooit</div></div>' +
    '<div class="card kpi"><div class="v">' + nl(lastWeek.uren || 0) + '</div><div class="l">uur gebruikt deze week</div></div>' +
    '<div class="card kpi"><div class="v">' + nl(lastWeek.volg_uren || 0) + '</div><div class="l">uur gevolgd deze week</div></div></div>';
  if (d.geweigerd7) h += '<div class="card"><p class="note" style="margin:0"><span class="tag">let op</span> ' + d.geweigerd7 + ' verzoeken geweigerd in de laatste 7 dagen (boven de dagelijkse grens). Gebeurt dat vaak, maak dan een nieuw token.</p></div>';
  h += '<div class="card"><h2>Wordt volgen beter? Per versie</h2><p class="note">Lager is beter. Gewogen naar gevolgde tijd; de oefenstand telt niet mee.' + trend(d.perVersie, "buiten") + '</p>' +
    lines(d.perVersie, [{k: "buiten", l: "buiten het kader", c: "#4f46e5"}, {k: "kwijt", l: "(bijna) uit beeld", c: "#dc2626"}], 1100) + vtab(d.perVersie, "Versie") + '</div>';
  h += '<div class="grid2"><div class="card"><h2>Volgen per week</h2>' + lines(d.perWeek, [{k: "buiten", l: "buiten het kader", c: "#4f46e5"}, {k: "kwijt", l: "uit beeld", c: "#dc2626"}]) + '</div>' +
    '<div class="card"><h2>Per camera (60 dagen)</h2>' + vtab(d.perCamera, "Camera") + '</div></div>';
  h += '<div class="grid2"><div class="card"><h2>Actieve installaties per week</h2>' + bars(d.weken, "installaties", "installaties", "#4f46e5") + '</div>' +
    '<div class="card"><h2>Uren gebruikt per week</h2>' + bars(d.weken, "uren", "uur", "#a5b4fc") + '</div></div>';
  h += '<div class="card"><h2>Versies (60 dagen)</h2><div class="scroll"><table><tr><th>Versie</th><th>Systeem</th><th class="n">Installaties</th><th>Laatst gezien</th></tr>' +
    d.versies.map((r) => '<tr><td>' + esc(r.versie) + '</td><td>' + esc(r.os) + '</td><td class="n">' + r.installaties + '</td><td>' + esc(r.laatst) + '</td></tr>').join("") + '</table></div></div>';
  const op = d.opslag || {};
  const mb = (b) => b === null || b === undefined ? "–" : b < 1048576 ? nl(b / 1024, 0) + " KB" : nl(b / 1048576, 1) + " MB";
  const bar = (b, free) => { const p = b ? Math.max(0.5, Math.min(100, 100 * b / free)) : 0;
    return '<div style="height:8px;border-radius:999px;background:#e3e7ef;margin:6px 0 4px"><div style="height:8px;border-radius:999px;background:#4f46e5;width:' + p + '%"></div></div>'; };
  h += '<div class="card"><h2>Opslag</h2><div class="grid2">' +
    '<div><b>Database</b> <span class="note">' + mb(op.db_bytes) + ' van ' + nl((op.db_free || 0) / 1073741824, 0) + ' GB gratis</span>' + bar(op.db_bytes, op.db_free || 1) +
    '<p class="note">' + nl((op.rows || {}).pings || 0, 0) + ' seintjes · ' + nl((op.rows || {}).sessies || 0, 0) + ' volgsessies · ' + nl((op.rows || {}).meetlogs || 0, 0) + ' meetlogs</p></div>' +
    '<div><b>Meetlogs</b> <span class="note">' + mb(op.r2_bytes) + ' van ' + nl((op.r2_free || 0) / 1073741824, 0) + ' GB gratis</span>' + bar(op.r2_bytes, op.r2_free || 1) +
    '<p class="note">' + nl(op.r2_files || 0, 0) + ' bestanden</p></div></div></div>';
  h += '<div class="card"><h2>Oude gegevens verwijderen</h2><p class="note">Verwijdert alles van vóór de gekozen periode. Dit kan niet ongedaan worden gemaakt.</p>' +
    '<div style="display:flex;flex-wrap:wrap;gap:12px;align-items:center">Ouder dan <select id="rmDays"><option value="30">30 dagen</option><option value="90">90 dagen</option><option value="180" selected>180 dagen</option><option value="365">1 jaar</option><option value="0">alles</option></select>' +
    '<label><input type="checkbox" id="rmLogs" checked> meetlogs</label><label><input type="checkbox" id="rmSess"> volgsessies</label><label><input type="checkbox" id="rmPings"> seintjes</label>' +
    '<button id="rmGo" style="font:inherit;padding:6px 14px;border-radius:9px;border:1px solid #dc2626;background:#fff;color:#dc2626;cursor:pointer">Verwijderen</button><span id="rmMsg" class="note"></span></div></div>';
  h += '<div class="card"><h2>Laatste volgsessies</h2><p class="note">De laatste 30; alles staat in <a href="/api/sessies.csv">Alle volgsessies (CSV)</a>.</p><div class="scroll"><table><tr><th>Start</th><th>Versie</th><th>Camera</th><th class="n">Minuten</th><th class="n">Buiten</th><th class="n">Uit beeld</th><th class="n">Afwijking</th><th class="n">Omk./min</th><th class="n">Wissels</th><th class="n">Beelden/s</th><th class="n">Beeldhoek</th><th class="n">Vertraging</th></tr>' +
    d.sessies.slice(0, 30).map((r) => '<tr><td>' + dt(r.start) + (r.oefenstand ? ' <span class="tag">oefenen</span>' : '') + '</td><td>' + esc(r.versie) + '</td><td>' + esc(r.camera) + '</td><td class="n">' + nl(r.gemeten_s / 60) + '</td><td class="n">' + nl(r.buiten_pct) + '%</td><td class="n">' + nl(r.kwijt_pct) + '%</td><td class="n">' + nl(r.afwijking, 3) + '</td><td class="n">' + nl(r.omk_min) + '</td><td class="n">' + (r.wissels ?? "–") + '</td><td class="n">' + nl(r.fps) + '</td><td class="n">' + nl(r.beeldhoek, 0) + '°</td><td class="n">' + nl(r.vertraging, 2) + ' s</td></tr>').join("") + '</table></div></div>';
  h += '<div class="card"><h2>Meetlogs</h2><p class="note">Ingepakt (gzip). Stuur deze naar Claude voor een analyse.</p><div class="scroll"><table><tr><th>Ontvangen</th><th>Versie</th><th>Van – tot</th><th class="n">Regels</th><th class="n">Grootte</th><th></th></tr>' +
    d.logs.map((r) => '<tr><td>' + dt(r.ontvangen) + '</td><td>' + esc(r.versie) + '</td><td>' + dt(r.van) + ' – ' + dt(r.tot) + '</td><td class="n">' + nl(r.regels, 0) + '</td><td class="n">' + nl(r.bytes / 1048576, 1) + ' MB</td><td><a href="/bestand/' + encodeURIComponent(r.key) + '">Downloaden</a></td></tr>').join("") + '</table></div></div>';
  $("#m").innerHTML = h;
  let armed = false;
  $("#rmGo").onclick = async () => {
    const days = Number($("#rmDays").value), what = { meetlogs: $("#rmLogs").checked, sessies: $("#rmSess").checked, pings: $("#rmPings").checked };
    if (!what.meetlogs && !what.sessies && !what.pings) { $("#rmMsg").textContent = "Kies wat je wilt verwijderen."; return; }
    if (!armed) {   // eerst bevestigen in de knop zelf
      armed = true; $("#rmGo").textContent = "Zeker? Klik nogmaals"; $("#rmGo").style.background = "#dc2626"; $("#rmGo").style.color = "#fff";
      $("#rmMsg").textContent = (days ? "ouder dan " + days + " dagen" : "alles") + " wordt definitief verwijderd";
      return;
    }
    $("#rmGo").disabled = true; $("#rmMsg").textContent = "Bezig…";
    try {
      const r = await (await fetch("/api/opruimen", { method: "POST", headers: { "Content-Type": "application/json", "X-PTZ-Opruimen": "1" }, body: JSON.stringify({ dagen: days, ...what }) })).json();
      if (!r.ok) throw new Error(r.error || "mislukt");
      $("#rmMsg").textContent = "Verwijderd: " + r.meetlogs + " meetlogs (" + nl(r.mb) + " MB), " + r.sessies + " volgsessies, " + r.pings + " seintjes.";
      setTimeout(load, 2500);
    } catch (e) { $("#rmMsg").textContent = "Verwijderen mislukt: " + e.message; $("#rmGo").disabled = false; }
  };
}
load().catch((e) => { $("#m").innerHTML = '<p class="note">Laden mislukt: ' + esc(e.message) + '</p>'; });
</script></body></html>`;
