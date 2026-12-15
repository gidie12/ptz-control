"""Test: een opslag zonder camera's mag een workspace mét camera's niet leegmaken (🧑 14 dec 2026, na een leeggeraakte
workspace bij de gebruiker), behalve als iemand in Camera's zelf alles weghaalde (`allow_empty`). Start een testserver
op een vrije poort met een eigen map; exit 1 bij een fout.

    python docs/tools/config_veilig_test.py
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

HERE = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
DATA = tempfile.mkdtemp()
ok = True


def check(name, cond):
    global ok
    ok &= bool(cond)
    print(("OK   " if cond else "FOUT ") + name, flush=True)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


cams = [{"id": f"c{i}", "name": f"Cam {i}", "host": f"127.0.0.1:{9 + i}", "protocol": "http"} for i in range(1, 4)]
json.dump({"cameras": cams, "preset_count": 12}, open(os.path.join(DATA, "cameras.json"), "w"))
port = free_port()
env = dict(os.environ, PTZ_DATA=DATA, PTZ_UPDATE="0", PTZ_AUTOBK="0", PTZ_TELEMETRIE="0", PTZ_CAMSTATUS="0",
           PTZ_YT_BASE="http://127.0.0.1:9")
srv = subprocess.Popen([sys.executable, os.path.join(HERE, "ptz_control.py"), "--no-open", "--no-tray", "--port", str(port)],
                       cwd=HERE, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def post(body):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/config", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e)


def ncam():
    return len(json.load(open(os.path.join(DATA, "cameras.json")))["cameras"])


try:
    for _ in range(100):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=1)
            break
        except OSError:
            time.sleep(0.1)
    code, r = post({"cameras": []})
    check("lege cameralijst geweigerd (409) en niets gewist", code == 409 and "geweigerd" in r.get("error", "") and ncam() == 3)
    code, _ = post({"cameras": cams[:2]})
    check("een camera weghalen mag gewoon", code == 200 and ncam() == 2)
    code, _ = post({"cameras": [], "allow_empty": True})
    check("alles weghalen met allow_empty mag", code == 200 and ncam() == 0)
    code, _ = post({"cameras": []})
    check("lege lijst over een lege workspace mag", code == 200)
    log = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/log", timeout=5))["entries"]
    start = next((e["msg"] for e in log if "gestart" in e["msg"]), "")
    check("startregel noemt workspace en aantal camera's, zonder pad",
          "workspace Standaard" in start and "3 camera's" in start and DATA not in start)
    check("geweigerde opslag staat als fout in het log",
          any(e["kind"] == "fout" and "geweigerd" in e["msg"] for e in log))
finally:
    srv.terminate()
    try:
        srv.wait(5)
    except subprocess.TimeoutExpired:
        srv.kill()
    shutil.rmtree(DATA, ignore_errors=True)
print("ALLES OK" if ok else "ER ZIJN FOUTEN")
sys.exit(0 if ok else 1)
