"""Test van telemetrie.py (statistiek) zonder internet: een nep-Worker op 127.0.0.1 vangt de verzoeken op.
Controleert: niets versturen als het uit staat, token nooit naar de UI, dagelijks seintje met token, samenvatting
per volgsessie, meetlog (anoniem, alleen nieuwe en hele regels, doorschuiven naar volgen.1.csv), wachtrij bij
geen verbinding, uitzetten wist de wachtrij, 400 = weggooien. Draait in ~1 s; exit 1 bij een fout.

    python docs/tools/telemetrie_test.py
"""
import gzip
import json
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


class H(BaseHTTPRequestHandler):
    def do_POST(self):
        data = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        GOT.append((self.path, {k.lower(): v for k, v in self.headers.items()}, data))
        code = MODE["code"] if self.headers.get("Authorization") == "Bearer geheim" else 401
        self.send_response(code)
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *a):
        pass


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = "http://127.0.0.1:%d" % srv.server_address[1]

TMP = tempfile.mkdtemp()
LOG = os.path.join(TMP, "volgen.csv")
HEAD = "tijd;klok;camera;x;sessie"
busy = {"v": False}
tm = TM.Telemetry(TMP, lambda: "v9.9.9", lambda: {"cameras": 2}, lambda: busy["v"],
                  lambda: ["Kansel", "Zaal"], LOG)


def write_log(path, rows, mode="a"):
    new = mode == "w" or not os.path.exists(path)
    with open(path, mode, encoding="utf-8", newline="") as f:
        if new:
            f.write("﻿" + HEAD + "\n")
        for r in rows:
            f.write(r)


def sent_lines(entry):
    return gzip.decompress(entry[2]).decode("utf-8-sig").splitlines()


# 1. uit: niets
tm.session({"sessie": "ab", "gemeten_s": 60})
tm.tick()
check("uit: geen wachtrij, niets verstuurd", not tm._queue() and not GOT)

# 2. instellingen
for bad in ("ftp://x", "http://voorbeeld.nl", "https://a b"):
    try:
        tm.set_cfg({"url": bad})
        check("ongeldig adres geweigerd: " + bad, False)
    except ValueError:
        check("ongeldig adres geweigerd: " + bad, True)
pub = tm.set_cfg({"url": URL + "/", "token": "Bearer geheim", "enabled": True})
check("token niet in de UI, adres zonder /", "geheim" not in json.dumps(pub) and pub["token_set"] and pub["url"] == URL)
check("token wel opgeslagen (alleen-lezen voor de eigenaar)",
      json.load(open(os.path.join(TMP, "telemetrie.json")))["token"] == "geheim"
      and (os.name == "nt" or oct(os.stat(os.path.join(TMP, "telemetrie.json")).st_mode)[-3:] == "600"))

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
tm.set_cfg({"url": "http://127.0.0.1:%d" % srv.server_address[1]})
tm.flush()
check("weer bereikbaar: alsnog verstuurd", not tm._queue() and not tm.error and GOT[-1][0] == "/v1/sessie")

# 8. 400 = nooit geaccepteerd: weggooien; 401 = blijft staan
MODE["code"] = 400
tm.session({"sessie": "ee", "gemeten_s": 30})
tm.flush()
check("400: weggegooid", not tm._queue())
MODE["code"] = 200
tm.set_cfg({"token": "ander"})
tm.session({"sessie": "ff", "gemeten_s": 30})
tm.flush()
check("401: blijft staan met melding", len(tm._queue()) == 1 and "token" in tm.error)

# 9. uitzetten wist de wachtrij en stopt alles
tm.set_cfg({"enabled": False})
n = len(GOT)
tm.session({"sessie": "gg", "gemeten_s": 30})
tm.tick()
check("uit: wachtrij leeg en niets meer verstuurd", not tm._queue() and len(GOT) == n)
tm.set_cfg({"token_clear": True})
check("token wissen", not tm.public()["token_set"])

# 10. 🧑 release met ingebouwd adres + token: standaard aan, token nooit zichtbaar, uitzetten blijft uit
MODE["code"] = 200
url2 = "http://127.0.0.1:%d" % srv.server_address[1]
D2 = tempfile.mkdtemp()
with open(os.path.join(D2, TM.BUILTIN_FILE), "w") as f:
    json.dump({"url": url2, "token": TM.mask("geheim")}, f)
raw = open(os.path.join(D2, TM.BUILTIN_FILE)).read()
bi = TM.load_builtin(D2)
check("ingebouwd: token niet als platte tekst in de app, wel terug te lezen", "geheim" not in raw and bi["token"] == "geheim")
check("geen statistiek.json = geen ingebouwd adres", TM.load_builtin(tempfile.mkdtemp()) is None)
logs = []
D3 = tempfile.mkdtemp()
t2 = TM.Telemetry(D3, lambda: "v1", lambda: {}, lambda: False, lambda: [], None, log=lambda m, k: logs.append(m), builtin=bi)
pub = t2.public()
check("nieuwe installatie: standaard aan met het ingebouwde adres", pub["enabled"] and pub["active"] and pub["builtin_used"])
check("ingebouwd token niet in de UI en niet in telemetrie.json",
      "geheim" not in json.dumps(pub) and not pub["token_set"] and pub["url"] == "")
n = len(GOT)
t2.tick()
check("ingebouwd: seintje met het ingebouwde token", len(GOT) == n + 1 and GOT[-1][1]["authorization"] == "Bearer geheim")
check("ingebouwd token niet opgeslagen", "geheim" not in open(os.path.join(D3, "telemetrie.json")).read())
t2.set_cfg({"url": "https://ander.voorbeeld.nl"})
check("eigen adres zonder eigen token: ingebouwd token gaat daar niet heen", not t2.active())
t2.set_cfg({"url": "", "enabled": False})
t3 = TM.Telemetry(D3, lambda: "v1", lambda: {}, lambda: False, lambda: [], None, builtin=bi)
check("zelf uitgezet: blijft uit na een herstart", not t3.public()["enabled"] and not t3.first_default)

srv.shutdown()
print("ALLES OK" if ok else "ER ZIJN FOUTEN")
sys.exit(0 if ok else 1)
