"""Test van het uitlezen van het cameratype (🧑 13 dec 2026, voor de statistiek) zonder echte camera: een nep-camera
uit oefen.py beantwoordt de VISCA-versie-opvraag en `param.cgi?get_device_conf`. Controleert: uitlezen via VISCA en
HTTP, opslaan als `cam_info`, niet opnieuw zolang het vers is, POST /api/config wist het niet, en dat naar de
statistiek alleen model/firmware/ID's gaan (geen adres, apparaatnaam of serienummer). Draait in ~2 s; exit 1 bij een fout.

    python docs/tools/cameratype_test.py
"""
import json
import os
import shutil
import sys
import tempfile
import time

DATA = tempfile.mkdtemp()
os.environ["PTZ_DATA"] = DATA
for k in ("PTZ_CAMSTATUS", "PTZ_UPDATE", "PTZ_AUTOBK", "PTZ_TELEMETRIE"):
    os.environ[k] = "0"
os.environ.setdefault("PTZ_YT_BASE", "http://127.0.0.1:9")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))

import backup  # noqa: E402
import oefen  # noqa: E402

ok = True


def check(name, cond):
    global ok
    ok &= bool(cond)
    print(("OK   " if cond else "FOUT ") + name, flush=True)


# losse functies
check("parse_device_conf: model en firmware, geen naam/serienummer",
      backup.parse_device_conf('devname="Kerk links"\ndevtype="PT20X-NDI-G2"\nversioninfo="v6.3.34"\nserial_num="X1"\n')
      == {"model": "PT20X-NDI-G2", "firmware": "v6.3.34"})
check("parse_device_conf: onzin geeft niets", backup.parse_device_conf("<html>404</html>") == {})

cam = oefen.start_cam("Kerk links")
cfg = {"cameras": [{"id": "c1", "name": "Kerk links", "host": f"127.0.0.1:{cam.http_port}", "protocol": "http",
                    "visca_port": cam.visca_port, "user": "", "password": ""}]}
json.dump(cfg, open(os.path.join(DATA, "cameras.json"), "w"))

import ptz_control as P  # noqa: E402

c = P.load_config()["cameras"][0]
info = P.read_caminfo(c)
check("VISCA: fabrikant, model-ID en ROM", info.get("vendor_id") == "0001" and info.get("model_id") == "0519"
      and info.get("rom") == "0210")
check("HTTP: model en firmware", info.get("model") == "OEFENCAMERA-20X" and info.get("firmware") == "oefen 1.0")

P.caminfo_maybe(c)
for _ in range(40):
    if P.load_config()["cameras"][0].get("cam_info"):
        break
    time.sleep(0.05)
ci = P.load_config()["cameras"][0].get("cam_info") or {}
check("opgeslagen in cameras.json (met adres en tijd)", ci.get("model") == "OEFENCAMERA-20X" and ci.get("host") and ci.get("gelezen"))

n = len(cam.log)
P.CAMINFO_TRIED.clear()
P.caminfo_maybe(P.load_config()["cameras"][0])
time.sleep(0.3)
check("vers: niet opnieuw uitgelezen", len(cam.log) == n)

pub = P.caminfo_public(P.load_config()["cameras"][0])
check("naar de statistiek: alleen model, firmware en ID's",
      set(pub) == {"model", "firmware", "vendor_id", "model_id", "rom"})
blob = json.dumps(P._telem_info())
check("seintje heeft camera_modellen, zonder naam/adres/serienummer",
      '"camera_modellen"' in blob and "OEFENCAMERA-20X" in blob and "Kerk links" not in blob
      and "127.0.0.1" not in blob and "OEF123" not in blob)

# een verouderd scherm (zonder cam_info) mag het niet wissen: zelfde bescherming als track_learned
check("cam_info staat in de lijst beschermde sleutels", '"track_learned", "cam_info"' in open(P.__file__, encoding="utf-8").read())

# ander adres → opnieuw uitlezen
c3 = dict(P.load_config()["cameras"][0], host="127.0.0.1:1")
P.CAMINFO_TRIED.clear()
P.caminfo_maybe(c3)
time.sleep(0.3)
check("ander adres: opnieuw geprobeerd", "c1" in P.CAMINFO_TRIED)

cam.stop()
shutil.rmtree(DATA, ignore_errors=True)
print("ALLES OK" if ok else "ER ZIJN FOUTEN")
sys.stdout.flush()
os._exit(0 if ok else 1)
