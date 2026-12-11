"""Test van telemetrie.py (statistiek) zonder internet: een nep-Worker op 127.0.0.1 vangt de verzoeken op.
Controleert: niets versturen als het uit staat, token nooit naar de UI, dagelijks seintje met token, samenvatting
per volgsessie, meetlog (anoniem, alleen nieuwe en hele regels, doorschuiven naar volgen.1.csv), wachtrij bij
geen verbinding, uitzetten wist de wachtrij, 400 = weggooien, fouten/crashes/onverwacht gestopt (zonder foutmelding). Draait in ~1 s; exit 1 bij een fout.

    python docs/tools/telemetrie_test.py
"""
import gzip
import json
import re
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
import telemetrie as TM  # noqa: E402

ok = True


def check(name, cond):
    global ok
    ok &= bool(cond)
    print(("OK   " if cond else "FOUT ") + name, flush=True)


GOT = []
MODE = {"code": 200}
STATUS = {}      # nep-Worker: status van meldingen voor /v1/melding/status


class H(BaseHTTPRequestHandler):
    def do_POST(self):
        data = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        GOT.append((self.path, {k.lower(): v for k, v in self.headers.items()}, data))
        code = MODE["code"] if self.headers.get("Authorization") == "Bearer geheim" else 401
        out = b"{}"
        if self.path == "/v1/melding/status" and code == 200:
            q = json.loads(data or b"{}")
            nrs = q.get("nummers") or []
            if q.get("alle") and MODE.get("alle", True):   # nieuwe Worker: alle meldingen van deze installatie
                out = json.dumps({"ok": True, "alle": True, "meldingen": [dict(v, nummer=n) for n, v in STATUS.items()]}).encode()
            else:
                out = json.dumps({"ok": True, "meldingen": [dict(STATUS[n], nummer=n) for n in nrs if n in STATUS]}).encode()
        self.send_response(code)
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = "http://127.0.0.1:%d" % srv.server_address[1]

TMP = tempfile.mkdtemp()
LOG = os.path.join(TMP, "volgen.csv")
HEAD = "tijd;klok;camera;x;sessie"
busy = {"v": False}


def write_log(path, rows, mode="a"):
    new = mode == "w" or not os.path.exists(path)
    with open(path, mode, encoding="utf-8", newline="") as f:
        if new:
            f.write("\ufeff" + HEAD + "\n")
        for r in rows:
            f.write(r)


def sent_lines(entry):
    return gzip.decompress(entry[2]).decode("utf-8-sig").splitlines()


# 1. zonder ingebouwd adres: niets, ook niet als iemand het aan probeert te zetten
t0 = TM.Telemetry(tempfile.mkdtemp(), lambda: "v1", lambda: {}, lambda: False, lambda: [], None)
t0.set_cfg({"enabled": True})
t0.session({"sessie": "ab", "gemeten_s": 60})
t0.tick()
check("zonder adres: niet beschikbaar, niets verstuurd", not t0.public()["available"] and not t0.active() and not GOT)

# 2. 🧑 adres + token ingebouwd: standaard aan, alleen aan/uit in te stellen, nooit zichtbaar
BI = {"url": URL, "token": "geheim"}
tm = TM.Telemetry(TMP, lambda: "v9.9.9", lambda: {"cameras": 2}, lambda: busy["v"],
                  lambda: ["Kansel", "Zaal"], LOG, builtin=BI)
pub = tm.public()
check("nieuwe installatie: standaard aan", pub["enabled"] and pub["active"] and tm.first_default)
check("adres en token niet in de UI", "geheim" not in json.dumps(pub) and URL not in json.dumps(pub) and set(pub) == {"type", "enabled", "available", "off_env", "active", "report"})
for bad in ({"url": "https://ander.nl"}, {"token": "x"}):
    try:
        tm.set_cfg(bad)
        check("adres/token niet in te stellen: " + json.dumps(bad), False)
    except ValueError:
        check("adres/token niet in te stellen: " + json.dumps(bad), True)
tm._save()
saved = open(os.path.join(TMP, "telemetrie.json")).read()
check("adres en token niet in telemetrie.json (alleen-lezen voor de eigenaar)", "geheim" not in saved and URL not in saved
      and (os.name == "nt" or oct(os.stat(os.path.join(TMP, "telemetrie.json")).st_mode)[-3:] == "600"))
os.environ["PTZ_STAT_URL"], os.environ["PTZ_STAT_TOKEN"] = "https://statistiek.voorbeeld.nl/", "env-token"
check("omgevingsvariabelen PTZ_STAT_URL/TOKEN", TM.load_builtin(None) == {"url": "https://statistiek.voorbeeld.nl", "token": "env-token"})
del os.environ["PTZ_STAT_URL"], os.environ["PTZ_STAT_TOKEN"]

# 3. seintje + meetlog bij de eerste ronde (er wordt niet gevolgd, maar nog geen 2 min stil)
write_log(LOG, ["1000,5;19:00:00;Kansel;0,500;aa\n", "1001,0;19:00:01;Zaal;0,400;bb\n", "1001,5;19:00:01;Za"])
tm.count("presets", 3)
tm.tick()
pings = [g for g in GOT if g[0] == "/v1/ping"]
check("dagelijks seintje met token, versie en tellers", len(pings) == 1 and pings[0][1]["authorization"] == "Bearer geheim"
      and json.loads(pings[0][2])["versie"] == "v9.9.9" and json.loads(pings[0][2])["tellers"]["presets"] == 3
      and json.loads(pings[0][2])["cameras"] == 2)
check("meetlog wacht tot er 2 minuten niet gevolgd is", not any(g[0] == "/v1/meetlog" for g in GOT))
tm.tick()
check("geen tweede seintje dezelfde dag", sum(g[0] == "/v1/ping" for g in GOT) == 1)

# 4. meetlog: anoniem, alleen hele regels
tm.idle_since -= TM.IDLE_BEFORE_LOG + 1
tm.tick()
logs = [g for g in GOT if g[0] == "/v1/meetlog"]
check("meetlog verstuurd (gzip) met kop en metagegevens", len(logs) == 1 and logs[0][1]["content-type"] == "application/gzip"
      and logs[0][1]["x-ptz-regels"] == "2" and logs[0][1]["x-ptz-van"] == "1000.5")
ls = sent_lines(logs[0]) if logs else []
check("cameranamen vervangen door Camera n, halve regel niet mee",
      ls == [HEAD, "1000,5;19:00:00;Camera 1;0,500;aa", "1001,0;19:00:01;Camera 2;0,400;bb"])
# de halve regel wordt afgemaakt + nieuwe regels
write_log(LOG, ["al;0,300;bb\n", "1002,0;19:00:02;Kansel;0,600;aa\n"])
tm.tick()
logs = [g for g in GOT if g[0] == "/v1/meetlog"]
check("tweede keer alleen de nieuwe regels", len(logs) == 2 and sent_lines(logs[1])[1:] ==
      ["1001,5;19:00:01;Camera 2;0,300;bb", "1002,0;19:00:02;Camera 1;0,600;aa"])
tm.tick()
check("niets nieuw: niets verstuurd", sum(g[0] == "/v1/meetlog" for g in GOT) == 2)

# 5. doorgeschoven naar volgen.1.csv: rest van het oude + het nieuwe bestand
write_log(LOG, ["1003,0;19:00:03;Kansel;0,500;aa\n"])
os.replace(LOG, os.path.join(TMP, "volgen.1.csv"))
write_log(LOG, ["2000,0;20:00:00;Zaal;0,500;cc\n"], "w")
tm.tick()
logs = [g for g in GOT if g[0] == "/v1/meetlog"]
check("na doorschuiven: rest van het oude en het nieuwe bestand", len(logs) == 3 and sent_lines(logs[2])[1:] ==
      ["1003,0;19:00:03;Camera 1;0,500;aa", "2000,0;20:00:00;Camera 2;0,500;cc"])

# 6. tijdens volgen: geen meetlog, wel sessie
busy["v"] = True
write_log(LOG, ["2001,0;20:00:01;Zaal;0,500;cc\n"])
tm.session({"sessie": "cc", "gemeten_s": 120, "buiten_pct": 9.5})
tm.tick()
ses = [g for g in GOT if g[0] == "/v1/sessie"]
check("sessie verstuurd met id en versie", len(ses) == 1 and json.loads(ses[0][2])["id"] == tm.st["id"]
      and json.loads(ses[0][2])["versie"] == "v9.9.9" and json.loads(ses[0][2])["buiten_pct"] == 9.5)
check("tijdens volgen geen meetlog", sum(g[0] == "/v1/meetlog" for g in GOT) == 3)
busy["v"] = False

# 7. geen verbinding: blijft in de wachtrij, later alsnog
srv.shutdown()
srv.server_close()
tm.session({"sessie": "dd", "gemeten_s": 30})
tm.retry_at = 0
tm.flush()
check("niet bereikbaar: in de wachtrij, fout gemeld", len(tm._queue()) == 1 and tm.error.startswith("niet bereikbaar"))
srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BI["url"] = "http://127.0.0.1:%d" % srv.server_address[1]
tm.retry_at = 0
tm.flush()
check("weer bereikbaar: alsnog verstuurd", not tm._queue() and not tm.error and GOT[-1][0] == "/v1/sessie")

# 8. 400 = nooit geaccepteerd: weggooien; 401 = blijft staan
MODE["code"] = 400
tm.session({"sessie": "ee", "gemeten_s": 30})
tm.flush()
check("400: weggegooid", not tm._queue())
MODE["code"] = 200
BI["token"] = "ander"
tm.session({"sessie": "ff", "gemeten_s": 30})
tm.flush()
check("401: blijft staan met melding", len(tm._queue()) == 1 and "token" in tm.error)

# 9. uitzetten wist de wachtrij en stopt alles
tm.set_cfg({"enabled": False})
n = len(GOT)
tm.session({"sessie": "gg", "gemeten_s": 30})
tm.tick()
check("uit: wachtrij leeg en niets meer verstuurd", not tm._queue() and len(GOT) == n)
tm2 = TM.Telemetry(TMP, lambda: "v1", lambda: {}, lambda: False, lambda: [], None, builtin=BI)
check("zelf uitgezet: blijft uit na een herstart", not tm2.public()["enabled"] and not tm2.first_default)

# 10. 🧑 release: token licht versleuteld in statistiek.json
D2 = tempfile.mkdtemp()
with open(os.path.join(D2, TM.BUILTIN_FILE), "w") as f:
    json.dump({"url": "https://statistiek.voorbeeld.nl", "token": TM.mask("geheim")}, f)
raw = open(os.path.join(D2, TM.BUILTIN_FILE)).read()
bi = TM.load_builtin(D2)
check("ingebouwd: token niet als platte tekst in de app, wel terug te lezen", "geheim" not in raw and bi["token"] == "geheim")
check("geen statistiek.json = geen adres", TM.load_builtin(tempfile.mkdtemp()) is None)

# 11. 🧑 stabiliteit: fouten per soort, fouten in de code (zonder de melding), onverwacht gestopt
import time  # noqa: E402
BI["token"] = "geheim"
D3 = tempfile.mkdtemp()
t3 = TM.Telemetry(D3, lambda: "v3", lambda: {}, lambda: False, lambda: [], None, builtin=BI)
t3._check_last_run()
check("eerste start: niets onverwachts", not t3.counts and t3.st["run"]["versie"] == "v3")
t3.count("fout_camera_weg", 2)
t3.count("fout_volgen")
try:
    {}["192.168.1.5 Kansel"]
except KeyError:
    t3.crash(*sys.exc_info(), where="http")
    t3.crash(*sys.exc_info(), where="http")
try:
    raise ConnectionResetError("weg")
except ConnectionResetError:
    t3.crash(*sys.exc_info(), where="http")
t3.st["last_ping"] = int(time.time())   # vandaag al een seintje gestuurd
t3.tick()                      # tellers naar telemetrie.json (blijven bij een crash)
# app stopt zonder clean_exit (crash) → volgende start telt hem
t4 = TM.Telemetry(D3, lambda: "v3", lambda: {}, lambda: False, lambda: [], None, builtin=BI)
t4.st["run"]["beat"] = int(time.time())
t4._check_last_run()
check("niet netjes gestopt: onverwacht_gestopt", t4.counts.get("onverwacht_gestopt") == 1)
n = len(GOT)
t4.st["last_ping"] = 0
t4.tick()
pg = [json.loads(g[2]) for g in GOT[n:] if g[0] == "/v1/ping"]
body = pg[0] if pg else {}
check("seintje: fouten per soort apart van de tellers", body.get("fouten") == {"camera_weg": 2, "volgen": 1}
      and body.get("tellers", {}).get("onverwacht_gestopt") == 1 and "fout_volgen" not in body.get("tellers", {}))
cr = body.get("crashes") or []
check("crash: soort, plek en aantal; geen foutmelding, verbroken verbinding telt niet",
      len(cr) == 1 and cr[0]["soort"] == "KeyError" and cr[0]["n"] == 2 and cr[0]["waar"] == "http"
      and "telemetrie_test.py" in cr[0]["plek"] and cr[0]["versie"] == "v3" and "192.168" not in json.dumps(body)
      and "Kansel" not in json.dumps(body))
check("na het seintje: tellers en crashes leeg", not t4.st["counts"] and not t4.st["crashes"])
t4.clean_exit()
t5 = TM.Telemetry(D3, lambda: "v3", lambda: {}, lambda: False, lambda: [], None, builtin=BI)
t5._check_last_run()
check("netjes afgesloten: niets geteld", not t5.counts and not t5.st["counts"])
t5.st["run"] = {"versie": "v3", "beat": 1}       # sindsdien opnieuw opgestart
t5._check_last_run()
check("computer sindsdien opgestart: computer_uit", t5.counts.get("computer_uit") == 1 or TM._boot_time() is None)
t5.counts = {}
t5.st["run"] = {"versie": "v2", "beat": int(time.time())}   # andere versie = update
t5._check_last_run()
check("andere versie (update): niets geteld", not t5.counts)
t5.set_cfg({"enabled": False})
t5.count("fout_mixer")
try:
    raise ValueError("x")
except ValueError:
    t5.crash(*sys.exc_info())
check("uit: niets bijgehouden", not t5.counts and not t5.st["crashes"] and not t5.st["counts"])

# 12. 🧑 melding (probleem/idee): ook met statistiek uit, nummer zelf gemaakt, blijft bij uitzetten in de wachtrij
D4 = tempfile.mkdtemp()
t6 = TM.Telemetry(D4, lambda: "v4", lambda: {}, lambda: False, lambda: [], None, builtin=BI)
t6.set_cfg({"enabled": False})
check("melden kan met statistiek uit", t6.can_report() and not t6.active())
n = len(GOT)
nr = t6.report({"soort": "idee", "tekst": "Inzoomen op de spreker", "onderwerp": "volgen", "bijlagen": {}})
check("meldingsnummer", bool(re.match(r"^PTZ-[A-Z0-9]{6}$", nr)))
t6.tick()
got = [json.loads(g[2]) for g in GOT[n:] if g[0] == "/v1/melding"]
check("melding verstuurd naar /v1/melding (statistiek uit, geen seintje)",
      len(got) == 1 and got[0]["nummer"] == nr and got[0]["soort"] == "idee" and got[0]["versie"] == "v4"
      and not [g for g in GOT[n:] if g[0] not in ("/v1/melding", "/v1/melding/status")])
MODE["code"] = 503
nr2 = t6.report({"soort": "probleem", "tekst": "x y z", "bijlagen": {"log": "a"}})
t6.tick()
t6.set_cfg({"enabled": False})
check("melding blijft in de wachtrij bij fout en bij uitzetten", t6._has_reports())
MODE["code"] = 200
t6.retry_at = 0
t6.tick()
check("later alsnog verstuurd", not t6._has_reports() and any(json.loads(g[2]).get("nummer") == nr2
      for g in GOT if g[0] == "/v1/melding"))
try:
    t6.report({"soort": "probleem", "tekst": "x" * 10, "bijlagen": {"log": "x" * (3 * 1024 * 1024)}})
    check("te grote melding geweigerd", False)
except ValueError:
    check("te grote melding geweigerd", True)

# 13. 🧑 terugkoppeling: status van eigen meldingen ophalen (één keer per dag), groen getal, na de update één keer
rp = t6.reports_public()
check("eigen meldingen onthouden (te grote niet)", [m["nummer"] for m in rp["meldingen"]] == [nr2, nr] or
      sorted(m["nummer"] for m in rp["meldingen"]) == sorted([nr, nr2]))
check("korte tekst, status nieuw", all(m["status"] == "nieuw" and not m["nieuw"] for m in rp["meldingen"])
      and any(m["tekst"] == "Inzoomen op de spreker" for m in rp["meldingen"]))
STATUS[nr] = {"status": "opgelost", "opgelost_in": "v4.1.0", "reactie": "Dank je!", "bijgewerkt": 123}
STATUS[nr2] = {"status": "bekeken", "opgelost_in": None, "reactie": None}
n = len(GOT)
check("status opgehaald", t6.check_reports(force=True))
req = [json.loads(g[2]) for g in GOT[n:] if g[0] == "/v1/melding/status"]
allreq = [json.loads(g[2]) for g in GOT if g[0] == "/v1/melding/status"]
check("eerste vraag met alle (oude meldingen ophalen), daarna alleen id + nummers",
      allreq[0].get("alle") is True and t6.st["reports_all"] and len(req) == 1 and set(req[0]) == {"id", "nummers"}
      and set(req[0]["nummers"]) == {nr, nr2})
rp = {m["nummer"]: m for m in t6.reports_public()["meldingen"]}
check("opgelost in v4.1.0 + reactie, nieuw", rp[nr]["status"] == "opgelost" and rp[nr]["opgelost_in"] == "v4.1.0"
      and rp[nr]["reactie"] == "Dank je!" and rp[nr]["nieuw"] and t6.reports_public()["nieuw"] == 2)
n = len(GOT)
check("niet vaker dan één keer per dag", not t6.check_reports() and not [g for g in GOT[n:] if g[0] == "/v1/melding/status"])
check("zelfde status opnieuw = geen wijziging", not t6.check_reports(force=True))
t6.reports_seen([], [nr])
rp = {m["nummer"]: m for m in t6.reports_public()["meldingen"]}
check("na de update getoond: alleen die, groen getal blijft", rp[nr]["na_update"] and not rp[nr2]["na_update"] and rp[nr]["nieuw"])
t6.reports_seen()
check("gezien: groen getal weg", t6.reports_public()["nieuw"] == 0)
t7 = TM.Telemetry(D4, lambda: "v4", lambda: {}, lambda: False, lambda: [], None, builtin=BI)
check("bewaard na herstart", {m["nummer"] for m in t7.reports_public()["meldingen"]} == {nr, nr2}
      and t7.reports_public()["meldingen"][0].get("na_update") is not None)
MODE["code"] = 404
t7.st["last_status"] = 0
check("oude Worker (404): niets mis, morgen weer", not t7.check_reports() and t7.st["last_status"] > 0)
MODE["code"] = 200
for i in range(TM.REPORTS_KEEP + 3):
    t7.report({"soort": "idee", "tekst": f"idee {i}", "bijlagen": {}})
check("hooguit %d onthouden" % TM.REPORTS_KEEP, len(t7.reports_public()["meldingen"]) == TM.REPORTS_KEEP)

# 14. 🧑 meldingen uit een vorige versie (v1.0.58, nog niet onthouden) ophalen; zelf verwijderen
D5 = tempfile.mkdtemp()
t8 = TM.Telemetry(D5, lambda: "v4", lambda: {}, lambda: False, lambda: [], None, builtin=BI)
STATUS.clear()
STATUS["PTZ-OUD001"] = {"status": "opgelost", "opgelost_in": "v1.0.60", "reactie": "Opgelost!", "soort": "probleem", "tekst": "Camera draait door", "t": 100}
STATUS["PTZ-OUD002"] = {"status": "nieuw", "soort": "idee", "tekst": "Presets per dienst", "t": 200}
STATUS["fout"] = {"status": "nieuw", "soort": "idee", "tekst": "x", "t": 1}
MODE["alle"] = False
check("oude Worker kent alle niet: niets, morgen weer", not t8.check_reports(force=True) and not t8.st["reports_all"]
      and not t8.reports_public()["meldingen"])
MODE["alle"] = True
check("oude meldingen opgehaald (ook zonder eigen lijst)", t8.check_reports(force=True) and t8.st["reports_all"])
rp = {m["nummer"]: m for m in t8.reports_public()["meldingen"]}
check("met tekst, soort en status; ongeldig nummer genegeerd", set(rp) == {"PTZ-OUD001", "PTZ-OUD002"}
      and rp["PTZ-OUD001"]["tekst"] == "Camera draait door" and rp["PTZ-OUD001"]["status"] == "opgelost"
      and rp["PTZ-OUD001"]["nieuw"] and rp["PTZ-OUD002"]["soort"] == "idee" and not rp["PTZ-OUD002"]["nieuw"])
check("verwijderen uit de lijst", t8.reports_delete(["PTZ-OUD001", "PTZ-ONBEKEND"]) == ["PTZ-OUD001"]
      and {m["nummer"] for m in t8.reports_public()["meldingen"]} == {"PTZ-OUD002"})
t8.st["reports_all"] = False
t8.check_reports(force=True)
check("verwijderde melding komt niet terug", {m["nummer"] for m in t8.reports_public()["meldingen"]} == {"PTZ-OUD002"})

srv.shutdown()
print("ALLES OK" if ok else "ER ZIJN FOUTEN")
sys.exit(0 if ok else 1)
