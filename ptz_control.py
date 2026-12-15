#!/usr/bin/env python3
"""
PTZ Control — eigen webbediening voor PTZOptics-camera's.

Start:   python3 ptz_control.py            (poort 8080)
         python3 ptz_control.py --port 9000
Open:    http://localhost:8080  (of http://<ip-van-deze-pc>:8080 op een tablet)

Geen externe packages nodig (alleen Python 3.8+ standaardbibliotheek).
Camera's en preset-namen worden opgeslagen in cameras.json naast dit script.

Protocollen per camera:
  http  -> HTTP-CGI  (http://<ip>/cgi-bin/ptzctrl.cgi?ptzcmd&...)
  visca -> VISCA over IP via TCP (standaard poort 5678)
Autofocus/one-push-AF gaan altijd via VISCA (TCP 5678), ook bij http.
"""
import argparse
import sys
import base64
import datetime
import hashlib
import hmac
import json
import math
import os
import queue
import re
import secrets
import shutil
import socket
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import backup as _backup  # noqa: E402
import youtube as _youtube  # noqa: E402
import updater as _updater  # noqa: E402
import midi as _midi  # noqa: E402
import liederen as _liederen  # noqa: E402
import actlog as _actlog  # noqa: E402
import telemetrie as _telem  # noqa: E402
import oefen as _oefen  # noqa: E402
import wininstall as _wininstall  # noqa: E402
from urllib.parse import unquote  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
FROZEN = bool(getattr(sys, "frozen", False))   # losse app (PyInstaller): .exe / .app


def _data_dir():
    """Waar cameras.json en thumbs/ staan.

    Als script: naast dit bestand (zoals altijd). Als losse app: een vaste, schrijfbare map per gebruiker,
    want de app zelf is alleen-lezen (macOS) of wordt bij elke start uitgepakt (Windows).
    PTZ_DATA kan dit overschrijven; staat er een cameras.json naast de .exe/.app, dan die map (draagbaar)."""
    if os.environ.get("PTZ_DATA"):
        return os.environ["PTZ_DATA"]
    if not FROZEN:
        return HERE
    exe_dir = os.path.dirname(os.path.abspath(sys.executable))
    if sys.platform == "darwin" and ".app/Contents/MacOS" in exe_dir:
        exe_dir = os.path.abspath(os.path.join(exe_dir, "..", "..", ".."))   # map waar de .app in staat
    if os.path.isfile(os.path.join(exe_dir, "cameras.json")):
        return exe_dir
    return _data_dir_std()


def _data_dir_std():
    """De vaste map per gebruiker voor de losse app (%APPDATA%, Application Support of ~/.local/share)."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    elif sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Application Support")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(base, "PTZ Control")


RES_DIR = getattr(sys, "_MEIPASS", HERE)       # meegeleverde bestanden (index.html)
DATA_DIR = _data_dir()
os.makedirs(DATA_DIR, exist_ok=True)
INDEX_PATH = os.path.join(RES_DIR, "index.html")

# ---------------------------------------------------------------- workspaces
# 🧑 Elke workspace is een eigen set instellingen (camera's, presets, foto's, YouTube, sneltoetsen, …),
# alsof het een aparte installatie is. "standaard" gebruikt de oude plek (cameras.json + thumbs/ in
# DATA_DIR), zodat bestaande installaties niets hoeven te verhuizen; andere staan in workspaces/<id>/.
WS_FILE = os.path.join(DATA_DIR, "workspaces.json")
WS_DIR = os.path.join(DATA_DIR, "workspaces")
WS_DEFAULT = "standaard"


def ws_paths(ws_id):
    base = DATA_DIR if ws_id == WS_DEFAULT else os.path.join(WS_DIR, ws_id)
    return os.path.join(base, "cameras.json"), os.path.join(base, "thumbs")


def ws_load():
    try:
        with open(WS_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    lst = [w for w in data.get("list", []) if isinstance(w, dict) and re.fullmatch(r"[a-z0-9-]{1,40}", str(w.get("id", "")))]
    if not any(w["id"] == WS_DEFAULT for w in lst):
        lst.insert(0, {"id": WS_DEFAULT, "name": "Standaard"})
    active = data.get("active") if any(w["id"] == data.get("active") for w in lst) else WS_DEFAULT
    return {"active": active, "list": lst}


def ws_save(data):
    tmp = WS_FILE + ".tmp"
    if data.get("active") == PRACTICE_ID:           # oefenstand wordt nooit bewaard: na herstart gewoon verder
        data = {**data, "active": PRACTICE.get("from") or WS_DEFAULT}
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, WS_FILE)


# 🧑 Oefenstand: tijdelijke kopie van de actieve workspace met nagebootste camera's (oefen.py), zie §2g.
PRACTICE_ID = "oefenen"
PRACTICE = {"on": False, "from": None, "cams": []}
WS = ws_load()
shutil.rmtree(os.path.join(WS_DIR, PRACTICE_ID), ignore_errors=True)   # restje van een vorige oefenstand
CONFIG_PATH, THUMB_DIR = ws_paths(WS["active"])
LOCK = threading.Lock()
TIMEOUT = 2.5

DEFAULT_CONFIG = {
    "cameras": [
        {
            "id": "cam1",
            "name": "Camera 1",
            "host": "192.168.100.88",
            "protocol": "http",
            "visca_port": 5678,
            "user": "",
            "password": "",
            "presets": {},
        }
    ]
}

MOVE_DIRS = {"up", "down", "left", "right", "leftup", "rightup", "leftdown", "rightdown"}


# ---------------------------------------------------------------- config
def load_config():
    with LOCK:
        if not os.path.exists(CONFIG_PATH):
            _write(DEFAULT_CONFIG)
            return json.loads(json.dumps(DEFAULT_CONFIG))
        with open(CONFIG_PATH, encoding="utf-8") as f:
            return json.load(f)


def _write(cfg):
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
    os.replace(tmp, CONFIG_PATH)


def save_config(cfg):
    with LOCK:
        _write(cfg)


def _data_kind():
    """Welke soort map met instellingen (zonder pad: dit komt in het activiteitenlog en kan in een melding mee)."""
    if os.environ.get("PTZ_DATA"):
        return "eigen map (PTZ_DATA)"
    if not FROZEN:
        return "map van de broncode"
    if os.path.normcase(os.path.abspath(DATA_DIR)) != os.path.normcase(os.path.abspath(_data_dir_std())):
        return "draagbaar (naast de app)"
    return "standaard"


def find_camera(ref):
    """Zoek camera op id, volgnummer (1-based) of IP-adres/host."""
    cams = load_config().get("cameras", [])
    ref = str(ref or "").strip()
    for cam in cams:
        if cam.get("id") == ref:
            return cam
    if ref.isdigit() and 1 <= int(ref) <= len(cams):
        return cams[int(ref) - 1]
    for cam in cams:
        if cam.get("host", "") == ref:
            return cam
    host = ref.split(":")[0]
    for cam in cams:
        if cam.get("host", "").split(":")[0] == host:
            return cam
    raise KeyError(f"Onbekende camera: {ref}")


# ---------------------------------------------------------------- live events (SSE)
STATE = {"active": None, "last_preset": {}, "adjusted": {}}   # adjusted: {cam_id: True} na bewegen (zie mark_adjusted)
SUBSCRIBERS = []
SUB_LOCK = threading.Lock()


def mark_adjusted(cam_id):
    """🧑 Camera is na de laatst gekozen preset bewogen (pan/tilt/home, ook door volgen): tegel AANGEPAST op alle schermen.
    Alleen bij de overgang een SSE "preset" met adjusted: true; een nieuwe preset (oproepen/opslaan/ongedaan maken) wist het."""
    n = STATE["last_preset"].get(cam_id)
    if n is None or STATE["adjusted"].get(cam_id):
        return
    broadcast({"type": "preset", "cam": cam_id, "n": n, "adjusted": True})


def broadcast(event):
    if event.get("type") == "select":
        STATE["active"] = event["cam"]
    elif event.get("type") == "preset":
        STATE["last_preset"][event["cam"]] = event["n"]
        if event.get("adjusted"):
            STATE["adjusted"][event["cam"]] = True
        else:
            STATE["adjusted"].pop(event["cam"], None)
    with SUB_LOCK:
        for q in list(SUBSCRIBERS):
            q.put(event)
    if event.get("type") in OBSERVED:
        try:
            _observe(event)
        except Exception as e:  # noqa: BLE001  (loggen mag nooit de bediening breken)
            print(f"Activiteitenlog: {e}")


# ---------------------------------------------------------------- activiteitenlog
# 🧑 Wie deed wat, vanaf welk apparaat, plus fouten van camera's en de videomixer. Eén log voor de hele server
# (alle workspaces), in DATA_DIR/activiteit.log. Verzoeken worden gelogd in Handler.do_POST (met apparaat);
# systeemgebeurtenissen (camera weg/terug, mixer, YouTube, taken, updates) via _observe() op de SSE-events.
def _on_log(e):
    broadcast({"type": "log", "entry": e})
    if e.get("kind") == "fout" and "TEL" in globals():
        TEL.count("fout_" + _fout_soort(e))      # 🧑 statistiek: fouten per soort (alleen het aantal)


def _fout_soort(e):
    """Soort fout voor de statistiek (de tekst zelf gaat nooit mee)."""
    who, msg = e.get("who") or "", e.get("msg") or ""
    if who in ("ProPresenter", "Voordienst app"):
        return "liederen"
    if who == "Statistiek":
        return "statistiek"
    if msg.startswith("Camera niet bereikbaar"):
        return "camera_weg"
    if msg.startswith("Videomixer"):
        return "mixer"
    if msg.startswith("Volgen"):
        return "volgen"
    if msg.startswith("Klaar met fouten"):
        return "taak"
    if msg.startswith("Bediening geweigerd") or "pincode" in msg:
        return "toegang"
    if " mislukt" in msg:
        return "commando"
    return "overig"


ACTLOG = _actlog.Log(os.path.join(DATA_DIR, "activiteit.log"), _on_log)
OBSERVED = {"camstatus", "midi", "youtube", "job", "update", "track"}
_OBS = {"cam": {}, "midi": None, "yt": None, "job": False, "upd": None, "track": {}}
JOB_LABEL = {"capture": "Uitlezen van camera's", "apply": "Terugzetten naar camera's",
             "load": "Presets laden van camera", "captest": "Presetaantal testen"}


def _cam_name(cid):
    for c in load_config().get("cameras", []):
        if c.get("id") == cid:
            return c.get("name") or cid
    return cid or ""


def syslog(msg, kind="systeem", cam=""):
    ACTLOG.add(msg, kind, who="systeem", cam=cam)


def _observe(ev):
    t = ev["type"]
    if t == "camstatus":
        for cid, st in (ev.get("cams") or {}).items():
            was = _OBS["cam"].get(cid)
            _OBS["cam"][cid] = st["ok"]
            if was is None and st["ok"]:
                continue                      # eerste meting en in orde: niets te melden
            if was != st["ok"]:
                if st["ok"]:
                    syslog("Camera weer bereikbaar", "systeem", _cam_name(cid))
                else:
                    syslog(f"Camera niet bereikbaar: {st.get('error') or 'geen verbinding'}", "fout", _cam_name(cid))
    elif t == "midi":
        prev = _OBS["midi"] or {}
        cur = {"connected": ev.get("connected"), "live": tuple(ev.get("live_cams") or ()), "error": ev.get("error") or ""}
        _OBS["midi"] = cur
        if not prev:
            if cur["connected"]:
                syslog(f"Videomixer verbonden ({ev.get('port') or 'MIDI'})")
            return
        if cur["connected"] != prev.get("connected"):
            if cur["connected"]:
                syslog(f"Videomixer verbonden ({ev.get('port') or 'MIDI'})")
            elif ev.get("enabled"):
                syslog("Videomixer niet meer verbonden" + (f": {cur['error']}" if cur["error"] else ""), "fout")
        if cur["connected"] and cur["live"] != prev.get("live"):
            names = ", ".join(_cam_name(c) for c in cur["live"])
            syslog(f"Mixer: {names} in beeld" if names else "Mixer: geen gekoppelde camera in beeld")
    elif t == "youtube":
        key = ev.get("video_id") if ev.get("live") else None
        if key != _OBS["yt"]:
            if key:
                syslog(f"YouTube-stream live: {ev.get('title') or key}")
            elif _OBS["yt"]:
                syslog("YouTube-stream afgelopen")
            _OBS["yt"] = key
    elif t == "track":
        cid = ev.get("cam")
        was = _OBS["track"].get(cid, False)
        now = bool(ev.get("on")) and bool(ev.get("problem"))
        _OBS["track"][cid] = now
        if now and not was:
            syslog("Volgen: " + (ev.get("status") or "fout") + (f" ({ev['detail']})" if ev.get("detail") else ""),
                   "fout", _cam_name(cid))
        elif was and not now and ev.get("on"):
            syslog("Volgen weer in orde", "systeem", _cam_name(cid))
    elif t == "job":
        running = bool(ev.get("running"))
        if _OBS["job"] and not running and ev.get("kind"):
            errs = sum(len(c.get("errors") or []) for c in (ev.get("cams") or {}).values())
            label = JOB_LABEL.get(ev["kind"], ev["kind"])
            if errs:
                syslog(f"Klaar met fouten: {label} ({errs} melding{'en' if errs != 1 else ''})", "fout")
            else:
                syslog(f"Klaar: {label}")
        _OBS["job"] = running
    elif t == "update":
        if ev.get("available") and ev.get("latest") and ev.get("latest") != _OBS["upd"]:
            _OBS["upd"] = ev["latest"]
            syslog(f"Nieuwe versie beschikbaar: {ev['latest']}")


def _preset_label(cam, n):
    name = (cam.get("presets") or {}).get(str(n))
    if isinstance(name, dict):
        name = name.get("name")
    return f"Preset {n}" + (f" ({name})" if name else "")


CMD_LABEL = {"move": "Handbediening", "stop": "Handbediening", "zoom": "Handbediening", "focus": "Handbediening",
             "home": "Naar home", "onepush_af": "One-push autofocus"}


def describe_request(path, body, code, resp):
    """Tekst voor het log bij een POST, of None als het niet gelogd hoeft te worden. → (msg, kind, cam)"""
    ok = code < 400
    err = (resp or {}).get("error") if isinstance(resp, dict) else None
    cam = None
    if isinstance(body, dict) and body.get("cam") is not None:
        try:
            cam = find_camera(body.get("cam"))
        except (KeyError, ValueError, TypeError):
            cam = None
    cname = (cam or {}).get("name", "") if cam else ""
    if code == 403 and isinstance(resp, dict) and resp.get("need_pin"):
        return "Bediening geweigerd: geen pincode ingevoerd", "fout", cname
    msg = None
    if path == "/api/cmd":
        a, args = body.get("action"), body.get("args") or {}
        if a == "preset_call":
            msg = _preset_label(cam or {}, args.get("n")) + " opgeroepen"
        elif a == "preset_set":
            msg = _preset_label(cam or {}, args.get("n")) + " opgeslagen"
        elif a == "autofocus":
            msg = "Autofocus " + ("aan" if args.get("on") else "uit")
        elif a == "osd":
            msg = {"open": "OSD-menu geopend", "close": "OSD-menu gesloten"}.get(args.get("key"), "OSD-menu bediend")
        else:
            msg = CMD_LABEL.get(a, f"Commando {a}")
    elif path == "/api/preset/undo":
        msg = _preset_label(cam or {}, body.get("n")) + ": overschrijven ongedaan gemaakt"
    elif path == "/api/track":
        msg = "Persoon volgen " + ("aan" if (resp or {}).get("on") else "uit") if ok else "Persoon volgen"
    elif path == "/api/track/pick":
        msg = "Volgen: automatisch de grootste persoon" if body.get("auto") else "Volgen: persoon aangeklikt"
    elif path == "/api/track/frame":
        msg = "Volgkader ingesteld" if ok else "Volgkader"
    elif path == "/api/track/tune":
        msg = ("Volgen: afstelling standaard" if body.get("reset") else "Volgen: afstelling gewijzigd") if ok \
            else "Volgen: afstelling"
    elif path == "/api/track/learned":
        msg = "Volgen: draaisnelheid wordt opnieuw gemeten" if ok else "Volgen: draaisnelheid opnieuw meten"
    elif path == "/api/track/copy":
        wat = " en ".join(w for w, on in (("kader", body.get("frame", True)), ("hoe volgen", body.get("tune", True))) if on)
        naar = ", ".join((resp or {}).get("names") or []) if ok else ""
        msg = f"Volgen: {wat or 'instellingen'} gekopieerd" + (f" naar {naar}" if naar else "")
    elif path == "/api/track/limit":
        msg = {"left": "Volgen: grens links ingesteld", "right": "Volgen: grens rechts ingesteld"}.get(
            body.get("side"), "Volgen: grenzen gewist")
    elif path == "/api/pad/cal":
        msg = ("Xbox: sticks standaard afgesteld" if body.get("reset") else "Xbox: sticks afgesteld") if ok \
            else "Xbox: sticks afstellen"
        if body.get("profile") and body.get("profile") != "standaard":
            msg += f" (profiel {str(body.get('profile'))[:40]})"
    elif path == "/api/profile/prefs":
        msg = f"Profiel {str((resp or {}).get('name') or body.get('profile') or '')[:40]}: instellingen aangepast"
    elif path == "/api/thumb":
        msg = f"Foto van preset {body.get('n')} " + ("verwijderd" if body.get("delete") else "vernieuwd")
    elif path == "/api/config":
        msg = "Instellingen opgeslagen"
    elif path == "/api/workspaces":
        act = {"select": "Workspace gewisseld", "create": "Workspace gemaakt", "rename": "Workspace hernoemd",
               "delete": "Workspace verwijderd"}.get(body.get("action"), "Workspaces gewijzigd")
        target = body.get("name") or (_ws_name(body["id"]) if body.get("id") and body.get("action") != "delete" else body.get("id"))
        msg = act + (f": {target}" if target else "")
    elif path == "/api/quit":
        msg = "PTZ Control afgesloten"
    elif path == "/api/update/check":
        msg = "Op updates gecontroleerd"
    elif path == "/api/update/install":
        msg = "Bijwerken gestart"
    elif path == "/api/midi/config":
        msg = "Videomixer-instellingen gewijzigd"
    elif path == "/api/liederen/config":
        msg = "Liederen-instellingen gewijzigd"
    elif path == "/api/telemetrie/config":
        on = (resp or {}).get("enabled") if isinstance(resp, dict) else None
        msg = "Statistiek " + ("aangezet" if on else "uitgezet" if on is False else "instellen")
    elif path == "/api/meldingen/verwijder":
        n = (resp or {}).get("verwijderd") if isinstance(resp, dict) else None
        msg = "Meldingen uit de lijst gehaald" + (f" ({n})" if n else "")
    elif path == "/api/melding":
        nr = (resp or {}).get("nummer") if isinstance(resp, dict) else None
        msg = ("Probleem gemeld" if body.get("soort") == "probleem" else "Idee voorgesteld") + (f" ({nr})" if nr else "")
    elif path == "/api/midi/record":
        msg = "Verkenning videomixer " + ("gestart" if body.get("on") else "gestopt")
    elif path == "/api/backup/restore":
        msg = "Back-up teruggezet"
    elif path in ("/api/backup/capture", "/api/backup/apply", "/api/presets/load", "/api/presets/captest"):
        kind = {"capture": "capture", "apply": "apply", "load": "load", "captest": "captest"}[path.rsplit("/", 1)[1]]
        n = len(body.get("cams") or [])
        msg = f"Gestart: {JOB_LABEL[kind]} ({n} camera{'' if n == 1 else 's'})"
    elif path == "/api/backup/forget":
        msg = "Uitgelezen posities en beeld vergeten"
    elif path == "/api/access/unlock":
        if code == 429:
            return "Te veel foute pincodes", "fout", ""
        msg = "Ontgrendeld met pincode" if ok else None
        if not ok:
            return "Foute pincode ingevoerd", "fout", ""
    elif path == "/api/access/lock":
        msg = "Vergrendeld (alleen kijken)"
    elif path == "/api/access/set":
        msg = "Pincode ingesteld" if body.get("pin") else "Pincode verwijderd"
    elif path == "/api/access/logout_all":
        msg = "Alle apparaten uitgelogd"
    elif path == "/api/autobackup/now":
        msg = "Back-up gemaakt (handmatig)"
    elif path == "/api/scan":
        msg = "Netwerk doorzocht naar camera's"
    elif path == "/api/log/clear":
        msg = "Activiteitenlog gewist"
    elif path == "/api/practice":
        msg = "Oefenstand gestart (echte camera's bewegen niet)" if body.get("on") else "Oefenstand gestopt"
    if msg is None:
        return None
    if not ok:
        return f"{msg} mislukt" + (f": {err}" if err else ""), "fout", cname
    return msg, "actie", cname


# ---------------------------------------------------------------- YouTube (alleen kijken)
def _yt_channel():
    return (load_config().get("youtube") or {}).get("channel", "")


YT = _youtube.Watcher(_yt_channel, lambda st, changed: broadcast(st))


# ---------------------------------------------------------------- videomixer (Roland V-1HD via MIDI)
def _midi_cfg():
    return load_config().get("midi") or {}


def _midi_cams():
    return [{"id": c.get("id"), "name": c.get("name")} for c in load_config().get("cameras", [])]


MIDI = _midi.Watcher(_midi_cfg, _midi_cams, broadcast)


# ---------------------------------------------------------------- liederen (ProPresenter + Voordienst app → activiteitenlog)
def _liederen_cfg():
    return load_config().get("liederen") or {}


LD = _liederen.Watcher(_liederen_cfg, broadcast, lambda msg, kind, who: ACTLOG.add(msg, kind, who=who))


# ---------------------------------------------------------------- updates
def _restart():
    """Server opnieuw starten na bijwerken (zelfde Terminal-venster; browser niet opnieuw openen)."""
    args = [a for a in sys.argv[1:] if a != "--open"]
    sys.stdout.flush()
    TEL.clean_exit()
    os.execv(sys.executable, [sys.executable, os.path.abspath(__file__), *args])


UPD = _updater.Updater(HERE, FROZEN, RES_DIR, DATA_DIR, broadcast, _restart)


# ---------------------------------------------------------------- 🧑 statistiek (anoniem, naar je eigen Worker)
def _telem_info():
    """Cijfers voor het dagelijkse seintje: geen namen, adressen of geheimen."""
    cfg = load_config()
    cams = cfg.get("cameras") or []
    lied = _liederen.norm_cfg(cfg.get("liederen"))
    return {"soort": UPD.snapshot().get("mode") or ("app" if FROZEN else "bron"),
            "cameras": len(cams), "workspaces": len(WS["list"]),
            "profielen": 1 + len(cfg.get("pad_profiles") or []),
            "functies": {"videomixer": bool(_midi.norm_cfg(cfg.get("midi")).get("enabled")),
                         "propresenter": bool(lied["pp"]["enabled"]),
                         "liederenlijst": bool(lied["voordienst"]["enabled"]),
                         "youtube": bool((cfg.get("youtube") or {}).get("channel")),
                         "pincode": pin_set(), "volgen_beschikbaar": not tracking_error(),
                         "pan_grenzen": sum(1 for c in cams if c.get("track_limits"))},
            # 🧑 cameratype per camera (Camera 1, 2, … = plek in de lijst), None = nog niet bekend
            "camera_modellen": [caminfo_public(c) for c in cams]}


def _telem_cams():
    return [c.get("name") or c.get("id") for c in (load_config().get("cameras") or [])]

# ---- 🧑 Probleem melden / Idee voorstellen (Hulp-menu, alleen als iemand zelf op Versturen klikt)
REPORT_TOPICS = ("presets", "volgen", "xbox", "volledig", "anders")
_IP_RE = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b")


def _report_names():
    """Namen die nooit mee mogen: camera's (→ Camera n), presets, workspaces, profielen."""
    cfg = load_config()
    cams = [(c.get("name") or "", f"Camera {i + 1}") for i, c in enumerate(cfg.get("cameras") or [])]
    other = []
    for c in cfg.get("cameras") or []:
        pr = c.get("presets") or {}
        other += [(v.get("name") if isinstance(v, dict) else v) or "" for v in pr.values()] if isinstance(pr, dict) else []
    other += [w.get("name") or "" for w in WS["list"]]
    other += [p.get("name") or "" for p in cfg.get("pad_profiles") or []] + [cfg.get("pad_std_name") or ""]
    return [(n, r) for n, r in cams if len(n) >= 2], [n for n in other if isinstance(n, str) and len(n) >= 3]


def _report_clean(text, cams, other):
    for n, r in sorted(cams, key=lambda x: -len(x[0])):
        text = text.replace(n, r)
    for n in sorted(set(other), key=len, reverse=True):
        text = text.replace(n, "…")
    return _IP_RE.sub("x.x.x.x", text)


def report_attachments(want):
    """Bijlagen voor een melding, al geanonimiseerd. `want` = {log, meetlog, instellingen}: bools."""
    cams, other = _report_names()
    out = {}
    if want.get("log"):
        since = time.time() - 3600
        who_map, lines = {}, []
        for e in ACTLOG.all():
            if (e.get("last") or e.get("t") or 0) < since:
                continue
            w = e.get("who") or ""
            if w and (e.get("ip") or "(" in w) and w != "deze computer":     # een ander apparaat: naam + IP weg
                w = who_map.setdefault(w, f"Apparaat {len(who_map) + 1}")
            msg = "(lied)" if e.get("kind") == "lied" else _report_clean(e.get("msg") or "", cams, other)
            cam = _report_clean(e.get("cam") or "", cams, other)
            n = f" ×{e['n']}" if (e.get("n") or 1) > 1 else ""
            lines.append(f"{time.strftime('%H:%M:%S', time.localtime(e.get('t') or 0))}  {e.get('kind')}"
                         f"{'  ' + cam if cam else ''}{'  · ' + w if w else ''}  {msg}{n}")
        out["log"] = "\n".join(lines[-500:]) or "(geen regels in het laatste uur)"
    if want.get("meetlog"):
        names = [c for c, _ in cams]
        try:
            with open(TRACK_LOG_PATH, "r", encoding="utf-8-sig", errors="replace") as f:
                rows = f.read().splitlines()
            head, rows = rows[0], [r for r in rows[1:] if r.strip()][-3000:]
            out["meetlog"] = "\n".join([head] + [TEL._anon(r, names) for r in rows])
        except (OSError, IndexError):
            out["meetlog"] = "(nog geen meetlog)"
    if want.get("instellingen"):
        cfg = load_config()
        cams_out = []
        for c in cfg.get("cameras") or []:
            cams_out.append({"protocol": c.get("protocol"), "presets_met_naam": len(c.get("presets") or {}),
                             "posities_bewaard": len(c.get("saved_positions") or {}),
                             "inlog": bool(c.get("user")), "volgstream_eigen": bool(c.get("stream_url")),
                             "volgsnelheid": c.get("track_speed"), "omgekeerd": bool(c.get("track_invert")),
                             "kader": c.get("track_frame"), "afstelling": c.get("track_tune"),
                             "grenzen": bool(c.get("track_limits")), "geleerd": c.get("track_learned"),
                             "model": caminfo_public(c)})
        info = _telem_info()
        out["instellingen"] = json.dumps({"tegels": cfg.get("preset_count"), "cameras": cams_out,
                                          "functies": info.get("functies"), "profielen": info.get("profielen"),
                                          "workspaces": info.get("workspaces")}, ensure_ascii=False, indent=1)
    return out


REPORTS_DEL_MAX = 100


def report_body(body):
    soort = body.get("soort")
    if soort not in ("probleem", "idee"):
        raise ValueError("Onbekende soort melding")
    tekst = str(body.get("tekst") or "").strip()[:4000]
    if len(tekst) < 3:
        raise ValueError("Schrijf eerst wat er mis ging" if soort == "probleem" else "Schrijf eerst je idee")
    want = body.get("bijlagen") or {}
    if soort == "idee":
        want = {"instellingen": bool(want.get("instellingen"))}
    out = {"soort": soort, "tekst": tekst, "wanneer": str(body.get("wanneer") or "").strip()[:2000],
           "bijlagen": report_attachments({k: bool(v) for k, v in want.items()})}
    if soort == "idee":
        out["onderwerp"] = body.get("onderwerp") if body.get("onderwerp") in REPORT_TOPICS else "anders"
    return out



TEL = _telem.Telemetry(DATA_DIR, lambda: UPD.snapshot().get("current"), _telem_info, lambda: bool(TRACKERS),
                       _telem_cams, None, broadcast,
                       lambda msg, kind: ACTLOG.add(msg, kind, who="Statistiek"),
                       # 🧑 adres + token nooit in de UI: ingebouwd in een release (statistiek.json in RES_DIR) of
                       # PTZ_STAT_URL/PTZ_STAT_TOKEN; dan standaard aan, de app kan het alleen uitzetten
                       builtin=_telem.load_builtin(RES_DIR))
UPD.before_exit = TEL.clean_exit       # bijwerken stopt de app met os._exit: netjes afgesloten


# ---------------------------------------------------------------- helpers
def clamp(v, lo, hi):
    try:
        v = int(v)
    except (TypeError, ValueError):
        v = lo
    return max(lo, min(hi, v))


def http_get(cam, path, binary=False):
    url = f"http://{cam['host']}{path}"
    if cam.get("user"):
        mgr = urllib.request.HTTPPasswordMgrWithDefaultRealm()
        mgr.add_password(None, url, cam["user"], cam.get("password", ""))
        opener = urllib.request.build_opener(
            urllib.request.HTTPBasicAuthHandler(mgr),
            urllib.request.HTTPDigestAuthHandler(mgr),
        )
    else:
        opener = urllib.request.build_opener()
    with opener.open(url, timeout=TIMEOUT) as r:
        data = r.read()
        return (data, r.headers.get("Content-Type", "image/jpeg")) if binary else data.decode(errors="replace")


def visca_send(cam, hexstr, timeout=None):
    payload = bytes.fromhex(hexstr.replace(" ", ""))
    port = int(cam.get("visca_port") or 5678)
    with socket.create_connection((cam["host"].split(":")[0], port), timeout=timeout or TIMEOUT) as s:
        s.sendall(payload)
        s.settimeout(0.4)
        try:
            return s.recv(64).hex(" ")
        except socket.timeout:
            return ""


# ---------------------------------------------------------------- commands
def http_command(cam, action, a):
    if action == "move":
        d = a.get("dir")
        if d not in MOVE_DIRS:
            raise ValueError("ongeldige richting")
        q = f"ptzcmd&{d}&{clamp(a.get('pan'), 1, 24)}&{clamp(a.get('tilt'), 1, 20)}"
    elif action == "stop":
        q = "ptzcmd&ptzstop&0&0"
    elif action == "home":
        q = "ptzcmd&home"
    elif action == "zoom":
        d = a.get("dir")
        q = {"in": f"ptzcmd&zoomin&{clamp(a.get('speed'), 1, 7)}",
             "out": f"ptzcmd&zoomout&{clamp(a.get('speed'), 1, 7)}",
             "stop": "ptzcmd&zoomstop&0"}[d]
    elif action == "focus":
        d = a.get("dir")
        q = {"far": f"ptzcmd&focusin&{clamp(a.get('speed'), 1, 7)}",
             "near": f"ptzcmd&focusout&{clamp(a.get('speed'), 1, 7)}",
             "stop": "ptzcmd&focusstop&0"}[d]
    elif action == "preset_call":
        q = f"ptzcmd&poscall&{clamp(a.get('n'), 0, 254)}"
        if a.get("speed"):
            q += f"&{clamp(a.get('speed'), 1, 24)}"
    elif action == "preset_set":
        q = f"ptzcmd&posset&{clamp(a.get('n'), 0, 254)}"
    else:
        return None
    return http_get(cam, f"/cgi-bin/ptzctrl.cgi?{q}")


VISCA_DIR = {
    "up": "03 01", "down": "03 02", "left": "01 03", "right": "02 03",
    "leftup": "01 01", "rightup": "02 01", "leftdown": "01 02", "rightdown": "02 02",
}


def visca_command(cam, action, a):
    if action == "move":
        d = a.get("dir")
        if d not in VISCA_DIR:
            raise ValueError("ongeldige richting")
        p, t = clamp(a.get("pan"), 1, 24), clamp(a.get("tilt"), 1, 20)
        cmd = f"81 01 06 01 {p:02x} {t:02x} {VISCA_DIR[d]} FF"
    elif action == "stop":
        cmd = "81 01 06 01 01 01 03 03 FF"
    elif action == "home":
        cmd = "81 01 06 04 FF"
    elif action == "zoom":
        s = clamp(a.get("speed"), 1, 7)
        cmd = {"in": f"81 01 04 07 2{s} FF", "out": f"81 01 04 07 3{s} FF",
               "stop": "81 01 04 07 00 FF"}[a.get("dir")]
    elif action == "focus":
        s = clamp(a.get("speed"), 1, 7)
        cmd = {"far": f"81 01 04 08 2{s} FF", "near": f"81 01 04 08 3{s} FF",
               "stop": "81 01 04 08 00 FF"}[a.get("dir")]
    elif action == "preset_call":
        cmd = f"81 01 04 3F 02 {clamp(a.get('n'), 0, 254):02x} FF"
    elif action == "preset_set":
        cmd = f"81 01 04 3F 01 {clamp(a.get('n'), 0, 254):02x} FF"
    elif action == "autofocus":
        cmd = "81 01 04 38 02 FF" if a.get("on") else "81 01 04 38 03 FF"
    elif action == "onepush_af":
        # 🧑 one-push = daarna handmatige focus (op verzoek, 6 dec 2026): eerst AF uit, dan één keer scherpstellen;
        # de focus blijft daarna staan (one-push werkt bij Sony/PTZOptics ook alleen in handmatige stand)
        visca_send(cam, "81 01 04 38 03 FF")
        cmd = "81 01 04 18 01 FF"
    else:
        raise ValueError(f"onbekende actie: {action}")
    return visca_send(cam, cmd)


def run_command(cam, action, args):
    if action == "osd":
        return osd_command(cam, args.get("key"))
    if cam.get("protocol") == "http":
        result = http_command(cam, action, args)
        if result is not None:
            return result
    return visca_command(cam, action, args)


# ---------------------------------------------------------------- OSD-menu van de camera
# 🧑 Het OSD-menu (On Screen Display) van de camera bedienen vanuit de app (op verzoek, 10 nov 2026).
# ⚠️ Altijd via VISCA over TCP 5678 (zoals autofocus), bron: PTZOptics G2 VISCA over IP Command List:
#   openen = preset 95 oproepen (wisselt aan/uit), sluiten 81 01 06 06 03, navigeren = pan/tilt met snelheid 0E,
#   enter 81 01 06 06 05, terug 81 01 06 06 04. Niet getest op de camera's in de kerk.
# Het menu staat ook in de livestream; daarom houdt de server bij op welke camera het open staat en weigert hij
# daar andere bewegingen (die zouden door het menu navigeren) tot het weer dicht is.
OSD_KEYS = {
    "open": "81 01 04 3F 02 5F FF",
    "close": "81 01 06 06 03 FF",
    "up": "81 01 06 01 0E 0E 03 01 FF",
    "down": "81 01 06 01 0E 0E 03 02 FF",
    "left": "81 01 06 01 0E 0E 01 03 FF",
    "right": "81 01 06 01 0E 0E 02 03 FF",
    "enter": "81 01 06 06 05 FF",
    "back": "81 01 06 06 04 FF",
}
OSD = {}                 # cam_id -> tijdstip van het laatste OSD-commando (= menu staat open)
OSD_LOCK = threading.Lock()
OSD_TTL = float(os.environ.get("PTZ_OSD_TTL", 300))   # s zonder OSD-commando → aannemen dat het menu dicht is
OSD_ALLOWED = {"osd", "stop"}                          # mag ook als het menu open staat


def osd_snapshot():
    with OSD_LOCK:
        return {"type": "osd", "cams": {cid: True for cid in OSD}}


def osd_expire():
    """Na OSD_TTL zonder OSD-commando nemen we aan dat het menu dicht is (camera-time-out of afstandsbediening)."""
    now = time.time()
    with OSD_LOCK:
        gone = [cid for cid, t in OSD.items() if now - t > OSD_TTL]
        for cid in gone:
            OSD.pop(cid, None)
    if gone:
        broadcast(osd_snapshot())


def osd_is_open(cam_id):
    osd_expire()
    with OSD_LOCK:
        return cam_id in OSD


def osd_command(cam, key):
    if key not in OSD_KEYS:
        raise ValueError(f"onbekende OSD-toets: {key}")
    cid = cam["id"]
    was_open = osd_is_open(cid)
    if key not in ("open", "close") and not was_open:
        raise ValueError("Het OSD-menu staat niet open. Open het eerst.")
    res = ""
    if not (key == "open" and was_open):   # al open: niet nog eens preset 95 (dat zou het menu juist sluiten)
        if key == "open":
            if cid in TRACKERS or cid in FOLLOW_TIMERS:   # volgen stuurt pan-commando's: die zouden door het menu lopen
                stop_tracking(cid, halt=True, quiet=True)
            moving_cancel(cid)
        try:
            res = visca_send(cam, OSD_KEYS[key])
        except OSError as e:
            raise ValueError(f"Het OSD-menu gaat via VISCA (TCP-poort {cam.get('visca_port') or 5678}) en die reageert niet ({e})")
    with OSD_LOCK:
        if key == "close":
            OSD.pop(cid, None)
        else:
            OSD[cid] = time.time()
    if was_open != (key != "close"):
        broadcast(osd_snapshot())
    return res


def osd_close_all():
    """Alle open OSD-menu's sluiten (workspace wisselen, oefenstand, afsluiten). Fouten negeren."""
    with OSD_LOCK:
        ids = list(OSD)
    for cid in ids:
        try:
            visca_send(find_camera(cid), OSD_KEYS["close"])
        except Exception:  # noqa: BLE001
            pass
    with OSD_LOCK:
        OSD.clear()
    if ids:
        broadcast(osd_snapshot())


def thumb_path(cam, n, tdir=None):
    safe = "".join(ch for ch in cam["id"] if ch.isalnum() or ch in "-_")
    return os.path.join(tdir or THUMB_DIR, f"{safe}_{int(n)}.jpg")


def snapshot_thumb(cam, n, tries=2):
    """Sla een snapshot op als thumbnail voor preset n. Geeft "" bij succes, anders de reden."""
    err = ""
    for attempt in range(tries):
        if attempt:
            time.sleep(0.5)
        try:
            data, _ = http_get(cam, "/snapshot.jpg", binary=True)
        except Exception as e:  # noqa: BLE001
            err = f"geen snapshot van de camera ({e})"
            continue
        if not data.startswith(b"\xff\xd8"):  # geen JPEG, bv. een inlogpagina
            err = "camera gaf geen JPEG-beeld terug (inloggegevens?)"
            continue
        _store_thumb(cam, n, data)
        return ""
    return err


def capture_thumb(cam, n):
    """Zoals snapshot_thumb, maar geeft True/False."""
    return not snapshot_thumb(cam, n)


def _store_thumb(cam, n, data):
    os.makedirs(THUMB_DIR, exist_ok=True)
    tmp = thumb_path(cam, n) + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, thumb_path(cam, n))
    broadcast({"type": "thumb", "cam": cam["id"], "n": int(n)})


HAND_MOVING = set()    # {(cam_id, "move"|"zoom"|"focus")}: laatste commando was een doorlopende beweging


# ---------------------------------------------------------------- snelheid volgt de zoom
# 🧑 Pijlknoppen en pijltjestoetsen (args zs: 1) draaien langzamer naarmate de camera verder is ingezoomd.
# Niet voor de Xbox-controller en niet voor volgen (die sturen geen zs). De zoompositie komt via VISCA
# (81 09 04 47 FF), hooguit eens per ZOOM_AGE seconden per camera, op de achtergrond (een beweging wacht nooit);
# ook bijgewerkt na zoom-stop en door "onderweg" (leest de hele positie). Geen VISCA → geen schaling.
# ⚠️ Zoombereik per model niet gecontroleerd: 0 = uitgezoomd, ZOOM_MAX (0x4000, optisch bij Sony/PTZOptics) = helemaal in.
ZOOM = {}              # cam_id -> {"t": tijd laatste meting, "raw": zoomwaarde, "fail": tijd laatste fout, "busy": bool}
ZOOM_LOCK = threading.Lock()
ZOOM_AGE = 1.0
ZOOM_FAIL_WAIT = 60.0  # na een mislukte meting zo lang niet opnieuw proberen (geen VISCA = elke keer 2 s wachten)
try:
    ZOOM_MAX = max(1, int(os.environ.get("PTZ_ZOOM_MAX", "16384"), 0))
except ValueError:
    ZOOM_MAX = 16384
ZOOM_MIN_SCALE = 0.25


def zoom_scale_of(raw):
    """Zoomwaarde → snelheidsfactor. Uitgezoomd 1,0, helemaal ingezoomd 0,25; daartussen 0,25 + 0,75·(1 − z)²
    (z = raw / ZOOM_MAX): eerst snel omlaag, omdat de beeldhoek bij inzoomen ook eerst snel kleiner wordt.
    z = 0,25 → 67 %, 0,5 → 44 %, 0,75 → 30 %."""
    z = max(0.0, min(1.0, float(raw) / ZOOM_MAX))
    return ZOOM_MIN_SCALE + (1 - ZOOM_MIN_SCALE) * (1 - z) ** 2


def zoom_store(cam_id, raw):
    with ZOOM_LOCK:
        e = ZOOM.setdefault(cam_id, {})
        e.update(t=time.time(), raw=int(raw), fail=0)


def _zoom_read(cam):
    cid = cam["id"]
    try:
        with _backup.visca_session(cam) as sock:
            raw = _backup.nib(_backup.visca_inq(sock, "81 09 04 47 FF"))
        zoom_store(cid, raw)
    except Exception:  # noqa: BLE001  (geen VISCA of geen antwoord: niet schalen)
        with ZOOM_LOCK:
            ZOOM.setdefault(cid, {})["fail"] = time.time()
    finally:
        with ZOOM_LOCK:
            ZOOM.setdefault(cid, {})["busy"] = False


def zoom_refresh(cam, delay=0.0, wait=False):
    """Zoompositie opnieuw lezen (achtergrond, of wachtend met wait=True). Niet tijdens een taak of na een recente fout."""
    if JOB.get("running"):
        return
    cid = cam["id"]
    with ZOOM_LOCK:
        e = ZOOM.setdefault(cid, {})
        if e.get("busy") or (e.get("fail") and time.time() - e["fail"] < ZOOM_FAIL_WAIT):
            return
        e["busy"] = True

    def run():
        if delay:
            time.sleep(delay)
        _zoom_read(cam)

    if wait:
        run()
    else:
        threading.Thread(target=run, daemon=True, name=f"zoom-{cid}").start()


def zoom_scale(cam, wait=False):
    """Snelheidsfactor voor deze camera, of None (onbekend). Ouder dan ZOOM_AGE → opnieuw lezen."""
    with ZOOM_LOCK:
        e = dict(ZOOM.get(cam["id"]) or {})
    if not e.get("t") or time.time() - e["t"] > ZOOM_AGE:
        zoom_refresh(cam, wait=wait)
        if wait:
            with ZOOM_LOCK:
                e = dict(ZOOM.get(cam["id"]) or {})
    if e.get("raw") is None or (e.get("fail") and e.get("fail", 0) > e.get("t", 0)):
        return None
    return zoom_scale_of(e["raw"])


LOCK_ACTIONS = ("preset_call", "home")   # 🧑 springen naar een positie; handbediening (move/zoom/focus) blijft mogelijk


def onair_locked(cam_id):
    """True als deze camera IN BEELD is op de videomixer én bij de videomixer op slot staat."""
    try:
        m = _midi.norm_cfg(load_config().get("midi"))
        if not m["enabled"] or cam_id not in m["lock"]:
            return False
        snap = MIDI.snapshot()
        return bool(snap.get("connected")) and cam_id in (snap.get("live_cams") or [])
    except Exception:  # noqa: BLE001
        return False


def lock_error(cam):
    return ValueError(f"{cam.get('name') or 'Deze camera'} is in beeld en staat op slot: presets en home zijn geblokkeerd. "
                      "Bewegen met de controller kan wel (slot uit: slotje in de kolomkop).")


# ---------------------------------------------------------------- focus per preset
# 🧑 Autofocus bewaren en toepassen op een preset (18 nov 2026). Per preset cfg.cameras[i].preset_focus = {n: modus}:
#   (ontbreekt) = zoals bij opslaan: saved_positions[n].af (uitgelezen bij preset_set, back-up of laden van de camera)
#   "auto" = altijd autofocus · "manual" = handmatige focus (stand van de preset) · "off" = focus niet aanpassen
# Altijd via VISCA (zoals de AF-knoppen). Lukt VISCA niet, dan gaat de preset gewoon door (info["af_error"]).
PRESET_FOCUS_MODES = ("auto", "manual", "off")


def preset_focus_plan(cam, n):
    """(af, focus): af True = autofocus, False = handmatig, None = niets doen; focus = bewaarde stand (handmatig) of None."""
    mode = str((cam.get("preset_focus") or {}).get(str(n)) or "")
    saved = (cam.get("saved_positions") or {}).get(str(n)) or {}
    if mode == "off":
        return None, None
    if mode == "auto":
        return True, None
    if mode == "manual":
        return False, saved.get("focus") if "focus" in saved else None
    if "af" not in saved:
        return None, None                 # nooit uitgelezen (bv. HTTP-camera zonder VISCA): niets veranderen
    return (True, None) if saved["af"] else (False, saved.get("focus"))


def _focus_visca(cam, on):
    visca_send(cam, "81 01 04 38 02 FF" if on else "81 01 04 38 03 FF", timeout=1.0)   # kort: de preset mag niet wachten


def do_action(cam, action, args, info=None):
    """Voer een commando uit en houd alle schermen (en thumbnails) bij.
    Bij preset_set komt in info["thumb_error"] waarom de thumbnail niet lukte ("" = gelukt)."""
    if action in ("preset_call", "preset_set"):
        n = clamp(args.get("n"), 0, 254)
        if n in _backup.RESERVED:
            raise ValueError(f"Preset {n} is gereserveerd door PTZOptics (90 = home, 95 = OSD-menu, 91–99 vast). "
                             "Gebruik 1–89 of 100–254.")
    if action in LOCK_ACTIONS and onair_locked(cam["id"]):
        raise lock_error(cam)
    if action not in OSD_ALLOWED and not (action in ("zoom", "focus") and args.get("dir") == "stop") \
            and osd_is_open(cam["id"]):
        raise ValueError(f"Het OSD-menu staat open op {cam.get('name') or 'deze camera'}. "
                         "Sluit het eerst (Menu → 🖥 OSD-menu camera).")
    if action in STOPS_TRACKING and (cam["id"] in TRACKERS or cam["id"] in FOLLOW_TIMERS):
        # preset opslaan stuurt zelf geen beweging of stop: dan moet de tracker de camera stilzetten, anders
        # draait hij door en wordt de preset opgeslagen terwijl hij beweegt
        stop_tracking(cam["id"], halt=(action == "preset_set"))
    if action in ("move", "stop", "home", "preset_call", "preset_set"):
        moving_cancel(cam["id"])          # een nieuw commando beëindigt de "onderweg"-markering
    old = undo_snapshot(cam, clamp(args.get("n"), 0, 254)) if action == "preset_set" else None
    if action == "move" and args.get("zs"):   # 🧑 pijlen/pijltjestoetsen: langzamer als de camera ingezoomd is
        sc = zoom_scale(cam)
        if sc is not None:
            args = dict(args, pan=max(1, round(clamp(args.get("pan"), 1, 24) * sc)),
                        tilt=max(1, round(clamp(args.get("tilt"), 1, 20) * sc)))
        if info is not None:
            info["speed_scale"] = None if sc is None else round(sc * 100)
    af_plan = preset_focus_plan(cam, clamp(args.get("n"), 0, 254)) if action == "preset_call" else (None, None)
    af_err = ""
    if af_plan[0] is False:
        try:                              # handmatig vóór het oproepen: de camera gaat dan niet zelf scherpstellen
            _focus_visca(cam, False)
        except Exception as e:  # noqa: BLE001
            af_err = str(e)
    try:
        res = run_command(cam, action, args)
    except (urllib.error.URLError, OSError) as e:
        camstatus_set(cam["id"], False, str(e))
        raise
    camstatus_set(cam["id"], True)
    if af_plan[0] is True:
        try:
            _focus_visca(cam, True)
        except Exception as e:  # noqa: BLE001
            af_err = str(e)
    if action == "preset_call" and info is not None and af_plan[0] is not None:
        info["af"] = None if af_err else af_plan[0]
        if af_err:
            info["af_error"] = f"Focus niet ingesteld (VISCA): {af_err}"
    if action in ("move", "zoom", "focus"):   # doorlopende beweging: bij afsluiten stoppen (shutdown)
        key = (cam["id"], "move" if action == "move" else action)
        if action == "move" or args.get("dir") != "stop":
            HAND_MOVING.add(key)
        else:
            HAND_MOVING.discard(key)
    elif action in ("stop", "home", "preset_call", "preset_set"):
        HAND_MOVING.discard((cam["id"], "move"))
    if action in ("move", "home"):        # zoom/focus tellen niet als aangepast
        mark_adjusted(cam["id"])
    if action == "preset_call":
        TEL.count("presets")
    elif action == "preset_set":
        TEL.count("preset_opslaan")
    if action in ("zoom", "home", "preset_call") and (action != "zoom" or args.get("dir") == "stop"):
        with ZOOM_LOCK:                   # zoom veranderd: oude meting telt niet meer
            ZOOM.setdefault(cam["id"], {})["t"] = 0
        if action == "zoom":
            zoom_refresh(cam, delay=0.4)
        elif action == "home":
            zoom_refresh(cam, delay=2.5)  # home zet ook de zoom terug; na het bewegen opnieuw lezen
    if action == "preset_call":
        n = clamp(args.get("n"), 0, 254)
        broadcast({"type": "preset", "cam": cam["id"], "n": n})
        moving_watch(cam, n, focus=af_plan[1] if af_plan[0] is False and not af_err else None)
        if n in (cam.get("track_presets") or []) and not tracking_error():
            follow_after_preset(cam)
    elif action == "preset_set":
        n = clamp(args.get("n"), 0, 254)
        err = snapshot_thumb(cam, n)  # nieuwe positie vastgezet: meteen een thumbnail
        if info is not None:
            info["thumb_error"] = err
            info["undo"] = undo_register(cam, n, old)
        broadcast({"type": "preset", "cam": cam["id"], "n": n})
        remember_position(cam, n)
    return res


# ---------------------------------------------------------------- onderweg naar een preset
# 🧑 Na het oproepen van een preset krijgt de tegel "onderweg" tot de camera stilstaat (VISCA-positie
# twee keer gelijk). Lukt uitlezen niet, dan een vaste tijd. Elk nieuw commando op die camera stopt het.
MOVING = {}            # cam_id -> token
MOVING_FALLBACK = 3.0  # s, als de positie niet uit te lezen is


def moving_cancel(cam_id):
    if MOVING.pop(cam_id, None) is not None:
        broadcast({"type": "moving", "cam": cam_id, "moving": False})


def moving_watch(cam, n, focus=None):
    """focus = bewaarde handmatige focusstand: na aankomst zetten als de camera hem niet zelf terugzette."""
    if JOB.get("running"):
        return                                  # back-up/test gebruikt VISCA al; niet storen
    token = object()
    cid = cam["id"]
    MOVING[cid] = token
    broadcast({"type": "moving", "cam": cid, "n": n, "moving": True})

    def run():
        exact = False
        start = time.time()
        try:
            with _backup.visca_session(cam) as sock:
                last = None
                while MOVING.get(cid) is token and time.time() - start < 15:
                    time.sleep(0.35)
                    try:
                        p = _backup.read_position(sock)
                        zoom_store(cid, p["zoom"])   # gratis bijwerken voor "snelheid volgt de zoom"
                    except _backup.ViscaError:
                        continue
                    key = (p["pan"], p["tilt"], p["zoom"], p.get("focus"))
                    if key == last and time.time() - start >= 0.8:
                        exact = True
                        if focus is not None and p.get("focus") is not None and abs(p["focus"] - focus) > 2:
                            try:          # 🧑 handmatige focus van de preset terugzetten
                                _backup.visca_cmd(sock, f"81 01 04 48 {_backup.to_nib(int(focus), 4)} FF")
                            except Exception:  # noqa: BLE001
                                pass
                        break
                    last = key
        except Exception:  # noqa: BLE001  (geen VISCA: vaste tijd)
            while MOVING.get(cid) is token and time.time() - start < MOVING_FALLBACK:
                time.sleep(0.1)
        if MOVING.get(cid) is token:
            MOVING.pop(cid, None)
            broadcast({"type": "moving", "cam": cid, "n": n, "moving": False, "exact": exact})

    threading.Thread(target=run, daemon=True, name=f"onderweg-{cid}").start()


# ---------------------------------------------------------------- bereikbaarheid per camera
# 🧑 Groen/rood bolletje per camera. Elke 10 s een TCP-verbinding naar de camera (HTTP-poort of VISCA-poort),
# en direct bijwerken als een commando lukt of mislukt.
CAMSTATUS = {}
CAMSTATUS_LOCK = threading.Lock()
CAMSTATUS_INTERVAL = float(os.environ.get("PTZ_CAMSTATUS_INTERVAL", 10))


def camstatus_set(cam_id, ok, err=""):
    with CAMSTATUS_LOCK:
        old = CAMSTATUS.get(cam_id)
        CAMSTATUS[cam_id] = {"ok": bool(ok), "error": "" if ok else str(err)[:200], "checked": time.strftime("%H:%M:%S")}
        changed = not old or old["ok"] != bool(ok)
        snap = dict(CAMSTATUS)
    if changed:
        broadcast({"type": "camstatus", "cams": snap})


def _cam_port(cam):
    if cam.get("protocol") == "visca":
        return cam["host"].split(":")[0], int(cam.get("visca_port") or 5678)
    host, _, port = cam["host"].partition(":")
    return host, int(port or 80)


def camstatus_probe(cam):
    try:
        with socket.create_connection(_cam_port(cam), timeout=1.5):
            pass
        camstatus_set(cam["id"], True)
    except Exception as e:  # noqa: BLE001
        camstatus_set(cam["id"], False, f"niet bereikbaar ({e})")
        return
    caminfo_maybe(cam)


# ---------------------------------------------------------------- cameratype (🧑 13 dec 2026: voor de statistiek)
# Welk model en welke firmware een camera heeft, zodat in de statistiek te zien is op welke camera's het volgen
# goed of slecht gaat. Uitgelezen zodra een camera bereikbaar is (camstatus_loop), daarna hooguit eens per
# CAMINFO_EVERY opnieuw (firmware-update) en na een ander adres. Bewaard als `cam_info` in cameras.json (beschermd
# tegen POST /api/config, zoals track_learned). Nooit de apparaatnaam, het serienummer of het MAC-adres.
CAMINFO_EVERY = 7 * 86400
CAMINFO_RETRY = 600          # mislukt (geen VISCA en geen HTTP-antwoord): 10 min niet opnieuw
CAMINFO_TRIED = {}           # cam_id -> tijd van de laatste poging
CAMINFO_LOCK = threading.Lock()


def read_caminfo(cam):
    """{vendor_id, model_id, rom} via VISCA en/of {model, firmware} via HTTP; {} als geen van beide lukt."""
    info = {}
    try:
        with _backup.visca_session(cam) as sock:
            info.update(_backup.read_version(sock))
    except Exception:  # noqa: BLE001
        pass          # geen VISCA, of de camera kent de versie-opvraag niet
    if (cam.get("protocol") or "http") == "http":
        try:
            info.update(_backup.parse_device_conf(http_get(cam, "/cgi-bin/param.cgi?get_device_conf")))
        except Exception:  # noqa: BLE001
            pass
    return info


def caminfo_maybe(cam, force=False):
    """Cameratype uitlezen als dat nog niet bekend is (of oud, of van een ander adres). Op de achtergrond."""
    cid = cam.get("id")
    if not cid or JOB.get("running") or PRACTICE.get("on"):
        return
    old = cam.get("cam_info") or {}
    fresh = old.get("host") == cam.get("host") and time.time() - (old.get("gelezen") or 0) < CAMINFO_EVERY
    with CAMINFO_LOCK:
        if (fresh and not force) or time.time() - CAMINFO_TRIED.get(cid, 0) < CAMINFO_RETRY:
            return
        CAMINFO_TRIED[cid] = time.time()

    def run():
        info = read_caminfo(cam)
        if not info:
            return
        info.update(host=cam.get("host"), gelezen=int(time.time()))
        try:
            with LOCK:
                cfg = json.load(open(CONFIG_PATH, encoding="utf-8"))
                c = next((c for c in cfg.get("cameras", []) if c.get("id") == cid), None)
                if c is None or c.get("host") != cam.get("host"):
                    return
                c["cam_info"] = info
                _write(cfg)
        except (OSError, ValueError):
            pass
    threading.Thread(target=run, name="cameratype", daemon=True).start()


def caminfo_public(cam):
    """Cameratype zonder adres of tijd: voor de statistiek. None als het (nog) niet bekend is."""
    ci = cam.get("cam_info") or {}
    out = {k: ci[k] for k in ("model", "firmware", "vendor_id", "model_id", "rom") if ci.get(k)}
    return out or None


def camstatus_loop():
    if os.environ.get("PTZ_CAMSTATUS", "").lower() in ("0", "uit", "off"):
        return                       # bv. screenshots met demodata (camera's bestaan niet)
    while True:
        try:
            cams = load_config().get("cameras", [])
            ids = {c["id"] for c in cams}
            with CAMSTATUS_LOCK:
                for k in list(CAMSTATUS):
                    if k not in ids:
                        CAMSTATUS.pop(k)
            osd_expire()
            ts = [threading.Thread(target=camstatus_probe, args=(c,), daemon=True) for c in cams if c.get("host")]
            for t in ts:
                t.start()
            for t in ts:
                t.join(3)
        except Exception:  # noqa: BLE001
            pass
        time.sleep(CAMSTATUS_INTERVAL)


# ---------------------------------------------------------------- ongedaan maken na overschrijven
# 🧑 Bij preset_set onthouden we de oude positie (saved_positions) en foto. Binnen UNDO_TTL kan de app de camera
# terugzetten naar de oude positie en de preset opnieuw opslaan. Na elk opslaan wordt de nieuwe positie uitgelezen,
# zodat de volgende keer overschrijven ook ongedaan te maken is.
UNDO = {}
UNDO_TTL = 60


def _saved_pos(cam_id, n):
    for c in load_config().get("cameras", []):
        if c.get("id") == cam_id:
            return (c.get("saved_positions") or {}).get(str(n))
    return None


def undo_snapshot(cam, n):
    tp = thumb_path(cam, n)
    try:
        with open(tp, "rb") as f:
            thumb = f.read()
    except OSError:
        thumb = None
    return {"pos": _saved_pos(cam["id"], n), "thumb": thumb}


def undo_register(cam, n, old):
    if not old or not old.get("pos"):
        return False
    UNDO[(cam["id"], n)] = {"old": old, "t": time.time()}
    return True


def _write_saved_pos(cam_id, n, pos):
    with LOCK:
        cfg = json.load(open(CONFIG_PATH, encoding="utf-8"))
        for c in cfg.get("cameras", []):
            if c.get("id") == cam_id:
                sp = c.setdefault("saved_positions", {})
                if pos:
                    sp[str(n)] = pos
                else:
                    sp.pop(str(n), None)
        _write(cfg)


def remember_position(cam, n):
    """Positie van de zojuist opgeslagen preset uitlezen en bewaren (op de achtergrond)."""
    if JOB.get("running"):
        return

    def run():
        try:
            with _backup.visca_session(cam) as sock:
                pos = _backup.read_position(sock)
            pos["_captured"] = time.strftime("%Y-%m-%d %H:%M")
            _write_saved_pos(cam["id"], n, pos)
        except Exception:  # noqa: BLE001  (geen VISCA: dan geen ongedaan maken voor deze preset)
            pass

    threading.Thread(target=run, daemon=True, name="positie-onthouden").start()


def undo_preset(cam, n):
    e = UNDO.get((cam["id"], n))
    if not e or time.time() - e["t"] > UNDO_TTL:
        raise ValueError("Ongedaan maken kan niet meer (te lang geleden of oude positie onbekend).")
    if JOB.get("running"):
        raise ValueError("Er loopt een taak; probeer het daarna.")
    if osd_is_open(cam["id"]):
        raise ValueError("Het OSD-menu staat open op deze camera: sluit het eerst.")
    if onair_locked(cam["id"]):
        raise lock_error(cam)
    UNDO.pop((cam["id"], n), None)
    if cam["id"] in TRACKERS or cam["id"] in FOLLOW_TIMERS:
        stop_tracking(cam["id"], halt=True)
    moving_cancel(cam["id"])
    old = e["old"]
    with _backup.visca_session(cam) as sock:
        _backup.goto_position(sock, old["pos"])
        _backup.wait_still(sock)
    run_command(cam, "preset_set", {"n": n})
    if old["thumb"]:
        _store_thumb(cam, n, old["thumb"])
    else:
        try:
            os.remove(thumb_path(cam, n))
        except OSError:
            pass
        broadcast({"type": "thumb", "cam": cam["id"], "n": int(n)})
    _write_saved_pos(cam["id"], n, old["pos"])
    broadcast({"type": "preset", "cam": cam["id"], "n": n})


# ---------------------------------------------------------------- hulp bij instellen (wizard)
def camtest(c):
    """Test een (nog niet opgeslagen) camera: bereikbaar, VISCA-poort, snapshot."""
    pw = c.get("password") or ""
    if not pw and c.get("id"):          # bestaande camera: de UI kent het wachtwoord niet, dus het opgeslagen gebruiken
        pw = next((x.get("password") or "" for x in load_config().get("cameras", []) if x.get("id") == c.get("id")), "")
    cam = {"id": "test", "host": str(c.get("host") or "").strip(), "protocol": c.get("protocol") or "http",
           "visca_port": c.get("visca_port") or 5678, "user": c.get("user") or "", "password": pw}
    if not cam["host"]:
        raise ValueError("Vul een IP-adres in")
    res = {"http": False, "visca": False, "snapshot": False, "error": ""}
    host, _, port = cam["host"].partition(":")
    for key, prt in (("http", int(port or 80)), ("visca", int(cam["visca_port"]))):
        try:
            with socket.create_connection((host, prt), timeout=1.5):
                res[key] = True
        except OSError as e:
            res["error"] = res["error"] or str(e)
    if res["http"]:
        try:
            data, _ = http_get(cam, "/snapshot.jpg", binary=True)
            res["snapshot"] = data.startswith(b"\xff\xd8")
            if not res["snapshot"]:
                res["error"] = "camera gaf geen beeld (inloggegevens?)"
        except Exception as e:  # noqa: BLE001
            res["error"] = f"geen beeld: {e}"
    return res


def scan_network(port=5678, timeout=0.4):
    """⚠️ Zoek camera's in het eigen /24-netwerk: apparaten met de VISCA-poort (PTZOptics: 5678) open."""
    ip = local_ip()
    if ip.startswith("127."):
        return {"network": "", "found": []}
    base = ip.rsplit(".", 1)[0]
    found, lock = [], threading.Lock()

    def probe(i):
        h = f"{base}.{i}"
        if h == ip:
            return
        try:
            with socket.create_connection((h, port), timeout=timeout):
                with lock:
                    found.append(h)
        except OSError:
            pass

    ts = [threading.Thread(target=probe, args=(i,), daemon=True) for i in range(1, 255)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout + 1)
    return {"network": base + ".0/24", "found": sorted(found, key=lambda h: int(h.rsplit(".", 1)[1]))}


def first_run(cfg):
    """Nog niet ingesteld: geen camera's, of alleen de voorbeeldcamera uit DEFAULT_CONFIG."""
    cams = cfg.get("cameras") or []
    if not cams:
        return True
    d = DEFAULT_CONFIG["cameras"][0]
    return len(cams) == 1 and cams[0].get("host") == d["host"] and cams[0].get("name") == d["name"] \
        and not cams[0].get("presets")




# ---------------------------------------------------------------- volgen (alleen pan)
try:
    import tracker as _tracker
except Exception as _e:  # noqa: BLE001
    _tracker = None
if _tracker is not None:
    _tracker.ON_CRASH = lambda e: TEL.crash(type(e), e, e.__traceback__, "volgen")
TRACKERS = {}
TRACK_STATUS = {}
TRACK_LOCK = threading.Lock()
_DETECTOR = None
_FACES = None
FOLLOW_TIMERS = {}
STOPS_TRACKING = {"move", "stop", "home", "preset_call", "preset_set"}


# 🧑 Meetlog van het volgen (om af te stellen): één regel per bekeken beeld in DATA_DIR/volgen.csv; loopt door na een
# herstart en schuift na 150.000 regels door naar volgen.1.csv (tracker.TrackLog). PTZ_TRACK_LOG=0 zet het uit. Download: GET /api/track/log.csv.
TRACK_LOG = os.environ.get("PTZ_TRACK_LOG", "1") != "0"
# Noodrem: PTZ_TRACK_POLL=0 = tijdens volgen de camerapositie en zoom NIET via VISCA lezen (als de camera's slecht
# tegen de vele inquiries kunnen). De regelaar volgt dan op schatting; met pan-grenzen wordt er toch gelezen.
TRACK_POLL = os.environ.get("PTZ_TRACK_POLL", "1") != "0"
TRACK_LOG_PATH = os.path.join(DATA_DIR, "volgen.csv")
TEL.meetlog_path = TRACK_LOG_PATH if TRACK_LOG else None


def tracking_error():
    if _tracker is None:
        return "tracker.py niet gevonden"
    return "" if _tracker.available() else _tracker.CV_ERROR


def stream_url(cam):
    return cam.get("stream_url") or f"rtsp://{cam['host'].split(':')[0]}:554/2"


def person_model_dirs():
    return [RES_DIR, HERE, DATA_DIR]


def _track_status(cam_id, **kw):
    st = TRACK_STATUS.setdefault(cam_id, {"type": "track", "cam": cam_id, "on": False, "status": "",
                                          "problem": False, "detail": ""})
    st.update(kw)
    broadcast(dict(st))
    save_learned(cam_id)


LEARNED_SAVED = {}   # cam_id -> (tijd, waarde) van de laatste keer opslaan in cameras.json
LEARNED_EVERY = 30.0


def save_learned(cam_id, force=False):
    """Wat de regelaar over de camera leerde (draairichting, draaisnelheid per stap) bewaren in cameras.json, als
    `track_learned`. Hooguit eens per 30 s tijdens het volgen, en bij stoppen. Zo begint het volgen na een herstart
    meteen goed (eerst duurde het opnieuw leren 1 tot 30 s, soms minuten, en draaide hij al die tijd voorzichtig)."""
    if not _tracker:
        return
    val = _tracker.LEARNED.get(cam_id)
    last = LEARNED_SAVED.get(cam_id)
    if not val or (last and last[1] == val) or (not force and last and time.time() - last[0] < LEARNED_EVERY):
        return
    try:
        with LOCK:
            cfg = json.load(open(CONFIG_PATH, encoding="utf-8"))
            cam = next((c for c in cfg.get("cameras", []) if c.get("id") == cam_id), None)
            if cam is None:
                return
            cam["track_learned"] = json.loads(json.dumps(val))
            _write(cfg)
        LEARNED_SAVED[cam_id] = (time.time(), json.loads(json.dumps(val)))
    except (OSError, ValueError):
        pass      # niet erg: volgende keer opnieuw


def reset_learned(cam_id):
    """Draairichting en -snelheid vergeten (andere camera, anders opgehangen): hij meet ze opnieuw."""
    t = TRACKERS.get(cam_id)
    if t:
        t.forget_learned()       # een lopende tracker begint opnieuw met meten (de gekozen persoon blijft)
    if _tracker:
        _tracker.LEARNED.pop(cam_id, None)
    LEARNED_SAVED.pop(cam_id, None)
    with LOCK:
        cfg = json.load(open(CONFIG_PATH, encoding="utf-8"))
        cam = next((c for c in cfg.get("cameras", []) if c.get("id") == cam_id), None)
        if cam is None:
            raise KeyError(f"Camera {cam_id} niet gevonden")
        cam.pop("track_learned", None)
        _write(cfg)
    broadcast({"type": "config"})
    return {"ok": True}


def get_detector():
    global _DETECTOR
    with TRACK_LOCK:
        if _DETECTOR is None:
            _DETECTOR = _tracker.Detector(person_model_dirs())
        return _DETECTOR


def get_faces():
    """🧑 Gezichten vinden en herkennen (YuNet + SFace), gedeeld door alle camera's; `ok` onwaar zonder modellen."""
    global _FACES
    with TRACK_LOCK:
        if _FACES is None:
            _FACES = _tracker.Faces(person_model_dirs())
        return _FACES


def track_frame(cam):
    return _tracker.norm_frame(cam.get("track_frame") or _tracker.DEFAULT_FRAME)


def track_tune(cam):
    return _tracker.norm_tune(cam.get("track_tune"))


class PanReader:
    """Panpositie (en zoom) via VISCA met één blijvende verbinding (opnieuw verbinden na een fout)."""

    def __init__(self, cam):
        self.cam = cam
        self.sock = None

    def __call__(self):
        try:
            if self.sock is None:
                self.sock = _backup.visca_session(self.cam)
            return _backup.read_pan(self.sock)
        except Exception:
            self.close()
            raise

    def zoom(self):
        """Zoomstand (0 = uitgezoomd … ZOOM_MAX), voor de beeldhoek bij volgen."""
        try:
            if self.sock is None:
                self.sock = _backup.visca_session(self.cam)
            return _backup.nib(_backup.visca_inq(self.sock, "81 09 04 47 FF"))
        except Exception:
            self.close()
            raise

    def close(self):
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass
        self.sock = None


def read_pan_once(cam):
    with _backup.visca_session(cam) as sock:
        return _backup.read_pan(sock)


def _track_send(cam, action, args):
    """Commando van de tracker; een pan-beweging maakt de laatst gekozen preset AANGEPAST."""
    res = run_command(cam, action, args)
    if action == "move":
        mark_adjusted(cam["id"])
    return res


def start_tracking(cam, pick=None):
    """pick = (cx, kleurhistogram[, gezicht]) van een aangeklikte persoon, of None = automatisch de grootste."""
    err = tracking_error()
    if err:
        raise RuntimeError(err)
    if osd_is_open(cam["id"]):
        raise RuntimeError("Het OSD-menu staat open op deze camera: sluit het eerst.")
    stop_tracking(cam["id"], halt=True, quiet=True)
    TEL.count("volg_starts")
    if pick is not None:
        TEL.count("volg_aangeklikt")
    det = get_detector()
    faces = get_faces()
    with TRACK_LOCK:
        settings = {"max_speed": clamp(cam.get("track_speed") or 6, 1, 24),
                    "faces": faces if faces.ok else None,
                    "invert": bool(cam.get("track_invert")),
                    "frame": track_frame(cam),
                    "tune": track_tune(cam),
                    "pick": pick,
                    # de regelaar leest altijd de positie en zoom (echte draaisnelheid, beeldhoek); lukt dat
                    # niet via VISCA, dan volgt hij op schatting (status-event `note`)
                    "read_pan": PanReader(cam) if TRACK_POLL or _tracker.norm_limits(cam.get("track_limits")) else None,
                    "limits": _tracker.norm_limits(cam.get("track_limits")),
                    "zoom_max": ZOOM_MAX,
                    # draairichting en -snelheid van een vorige keer: dan hoeft hij die niet opnieuw te leren
                    "learned": _tracker.LEARNED.get(cam["id"]) or cam.get("track_learned"),
                    "log": TRACK_LOG_PATH if TRACK_LOG else None}
        t = _tracker.CameraTracker(
            cam, stream_url(cam), det,
            send=lambda a, args, c=cam: _track_send(c, a, args),
            on_status=lambda st, cid=cam["id"]: _track_status(cid, **st),
            settings=settings)
        TRACKERS[cam["id"]] = t
        t.start()
    _track_status(cam["id"], on=True, status="starten…", problem=False, detail="", detector=det.kind, picked=bool(pick))


# ---- volgbeeld: één beeld met de gevonden personen, om er een aan te klikken (geen live preview)
LOOKS = {}   # cam_id -> {"t", "jpeg", "people": [(cx, cy, w, h, score, hist, gezicht)]}; gezicht = vingerafdruk of None
# 🧑 De vingerafdruk van een gezicht staat alleen hier (hooguit 120 s, voor het aanklikken) en in de lopende tracker;
# hij wordt nooit naar schijf of naar de UI geschreven.


def track_look(cam):
    """Haal één beeld (van de lopende tracker, anders /snapshot.jpg), zoek personen en onthoud ze voor /api/track/pick."""
    err = tracking_error()
    if err:
        raise RuntimeError(err)
    cv2 = _tracker.cv2
    frame, source = None, "snapshot"
    faces = get_faces()
    t = TRACKERS.get(cam["id"])
    tframe = None
    if t:
        f, ts = t.grabber.latest()
        if f is not None and _tracker.clock() - ts < 1.5:
            tframe = f.copy()
    if tframe is not None and not faces.ok:
        frame, source = tframe, "volgbeeld"
    else:
        # 🧑 met gezichten liever de snapshot (hoofdstream, scherper) dan het kleine volgbeeld
        try:
            data, _ = http_get(cam, "/snapshot.jpg", binary=True)
            frame = cv2.imdecode(_tracker.np.frombuffer(data, _tracker.np.uint8), cv2.IMREAD_COLOR)
            if frame is None:
                raise RuntimeError("geen geldige JPEG")
        except Exception as e:  # noqa: BLE001
            if tframe is None:
                raise RuntimeError(f"Geen beeld van de camera: {e}") from e
            frame, source = tframe, "volgbeeld"
    people = get_detector().detect(frame)
    people = [p for p in people if p[3] > _tracker.CameraTracker.MIN_HEIGHT]
    people.sort(key=lambda p: p[0])
    hists = [_tracker.appearance(frame, p) for p in people]
    found = [faces.find(frame, p) if faces.ok else None for p in people]
    feats = [faces.feature(frame, f) if f else None for f in found]
    target = None
    tb = t.target_box() if t else None
    if tb and people:
        i = min(range(len(people)), key=lambda k: abs(people[k][0] - tb[0]))
        if abs(people[i][0] - tb[0]) < 0.15:
            target = i
    h, w = frame.shape[:2]
    if w > 960:
        frame = cv2.resize(frame, (960, int(h * 960 / w)))
    ok, jpg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
    now = time.time()
    LOOKS[cam["id"]] = {"t": now, "jpeg": jpg.tobytes() if ok else b"",
                        "people": [tuple(p[:5]) + (hh, ff) for p, hh, ff in zip(people, hists, feats)]}
    return {"ok": True, "source": source, "t": now, "aspect": round(w / h, 4) if h else 1.7778,
            "img": f"/api/track/look.jpg?cam={urllib.parse.quote(cam['id'])}&t={int(now * 1000)}",
            "people": [{"i": i, "cx": round(p[0], 4), "cy": round(p[1], 4), "w": round(p[2], 4), "h": round(p[3], 4),
                        "target": i == target,
                        # gezicht (alleen de plek, voor de uitsnede in de UI): ok = groot genoeg om te herkennen
                        "face": ({"x": round(f["box"][0], 4), "y": round(f["box"][1], 4), "w": round(f["box"][2], 4),
                                  "h": round(f["box"][3], 4), "px": f["px"], "ok": feats[i] is not None} if f else None)}
                       for i, (p, f) in enumerate(zip(people, found))],
            "faces": faces.ok, "faces_note": faces.note,
            "frame": track_frame(cam), "tune": track_tune(cam), "tune_default": _tracker.norm_tune(None),
            "tracking": bool(t), "picked": bool(t and t.picked), **track_limit_info(cam)}


def track_limit_info(cam):
    """Ingestelde pan-grenzen + huidige panpositie (als VISCA lukt) voor het venster."""
    lim = cam.get("track_limits") or {}
    info = {"limits": {k: lim[k] for k in ("left", "right") if isinstance(lim.get(k), int)}, "pan": None, "pan_error": ""}
    t = TRACKERS.get(cam["id"])
    if t and t.pan() is not None:
        info["pan"] = t.pan()
    elif time.time() - PAN_FAIL.get(cam["id"], (0, ""))[0] < 60:
        info["pan_error"] = PAN_FAIL[cam["id"]][1]    # net mislukt: niet bij elk beeld 2 s wachten
    else:
        try:
            info["pan"] = read_pan_once(cam)
            PAN_FAIL.pop(cam["id"], None)
        except Exception as e:  # noqa: BLE001
            info["pan_error"] = f"Panpositie niet te lezen via VISCA (poort {cam.get('visca_port') or 5678}): {e}"
            PAN_FAIL[cam["id"]] = (time.time(), info["pan_error"])
    return info


PAN_FAIL = {}   # cam_id -> (tijd, fout) van de laatste mislukte VISCA-positie


def set_track_limit(cam, side):
    """side = left/right: de huidige panpositie als grens, of clear = beide weg."""
    if side not in ("left", "right", "clear"):
        raise ValueError("Onbekende grens")
    pan = None
    PAN_FAIL.pop(cam["id"], None)
    if side != "clear":
        try:
            pan = read_pan_once(cam)
        except Exception as e:  # noqa: BLE001
            raise ValueError(f"Panpositie niet te lezen via VISCA (poort {cam.get('visca_port') or 5678}): {e}") from None
    with LOCK:
        cfg = json.load(open(CONFIG_PATH, encoding="utf-8"))
        for c in cfg.get("cameras", []):
            if c.get("id") == cam["id"]:
                if side == "clear":
                    c.pop("track_limits", None)
                else:
                    c.setdefault("track_limits", {})[side] = pan
                lim = c.get("track_limits")
        _write(cfg)
    t = TRACKERS.get(cam["id"])
    if t:
        t.set_limits(lim)
    broadcast({"type": "config"})
    return {"ok": True, **track_limit_info(find_camera(cam["id"]))}


def track_pick(cam, i=None, auto=False):
    """Persoon i uit het laatste volgbeeld volgen (start volgen als dat nog uit staat), of auto = de grootste."""
    t = TRACKERS.get(cam["id"])
    if auto:
        if t:
            t.release()
            _track_status(cam["id"], picked=False)
        return {"ok": True, "on": bool(t)}
    look = LOOKS.get(cam["id"])
    if not look or time.time() - look["t"] > 120:
        raise ValueError("Maak eerst een nieuw beeld (📷) en klik dan op een persoon.")
    try:
        p = look["people"][int(i)]
    except (TypeError, ValueError, IndexError):
        raise ValueError("Onbekende persoon: maak een nieuw beeld.") from None
    face = p[6] if len(p) > 6 else None
    if t:
        t.pick(p[0], p[5], face)
    else:
        start_tracking(cam, pick=(p[0], p[5], face))
    _track_status(cam["id"], picked=True)
    return {"ok": True, "on": True}


# ---------------------------------------------------------------- Xbox: sticks afstellen
# Afstelling voor alle schermen (per workspace, in back-ups): cfg.pad_cal = profiel "standaard".
# 🧑 Per knoppenprofiel (op verzoek, 6 dec 2026: "sticks instellingen koppelen aan profiel dat actief is"): een ander profiel
# heeft eigen "cal" in cfg.pad_profiles[i]; zonder "cal" gebruikt het die van standaard (bestaande profielen blijven gelijk).
# Per stick: dz = dode zone (0–0,4 van de uitslag), max = maximaal (0,5–1), curve = standaard|vertraagd|direct|eigen,
# pts = twee punten [[x, y], [x, y]] (0–1) van de eigen curve. Alleen via POST /api/pad/cal; /api/config behoudt hem.
PAD_CURVES = ("standaard", "vertraagd", "direct", "eigen")
PAD_CAL_DEFAULT = {
    # 🧑 standaardcurve = "direct" (lineair; op verzoek 2 dec 2026). "standaard" (v², UI: Geleidelijk) blijft als keuze.
    "left": {"dz": 0.18, "max": 1.0, "curve": "direct", "pts": [[0.33, 0.11], [0.67, 0.44]]},
    "right": {"dz": 0.35, "max": 1.0, "curve": "direct", "pts": [[0.33, 0.11], [0.67, 0.44]]},
}


def _num(v, lo, hi, default):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return default
    if v != v:   # NaN
        return default
    return round(max(lo, min(hi, v)), 3)


def norm_pad_cal(cal):
    """Afstelling controleren en aanvullen met de standaard (onbekende sleutels weg)."""
    cal = cal if isinstance(cal, dict) else {}
    out = {}
    for side, d in PAD_CAL_DEFAULT.items():
        c = cal.get(side) if isinstance(cal.get(side), dict) else {}
        pts = c.get("pts") if isinstance(c.get("pts"), list) and len(c.get("pts")) == 2 else d["pts"]
        try:
            (x1, y1), (x2, y2) = [(_num(p[0], 0.02, 0.98, 0.5), _num(p[1], 0, 1, 0.5)) for p in pts]
        except (TypeError, IndexError, ValueError):
            (x1, y1), (x2, y2) = d["pts"]
        if x1 > x2:
            (x1, y1), (x2, y2) = (x2, y2), (x1, y1)
        x2 = max(x2, min(0.98, x1 + 0.05))
        y2 = max(y2, y1)                       # curve loopt nooit terug
        out[side] = {"dz": _num(c.get("dz"), 0, 0.4, d["dz"]), "max": _num(c.get("max"), 0.5, 1, d["max"]),
                     "curve": c.get("curve") if c.get("curve") in PAD_CURVES else d["curve"],
                     "pts": [[x1, y1], [x2, y2]]}
    return out


def _cal_holder(cfg, profile):
    """(dict, sleutel) waar de afstelling van dit knoppenprofiel staat."""
    if not profile or profile == "standaard":
        return cfg, "pad_cal"
    for p in cfg.get("pad_profiles") or []:
        if isinstance(p, dict) and p.get("id") == profile:
            return p, "cal"
    raise ValueError("Knoppenprofiel niet gevonden")


# ---------------------------------------------------------------- Gebruikersprofielen
# 🧑 Op verzoek (7 dec 2026): bij het opstarten een gebruikersprofiel kiezen; de knoppenprofielen zijn de gebruikersprofielen
# (zelfde id's en namen, dus bestaande profielen gaan vanzelf mee). Per profiel: kleur (cfg.pad_std_color / prof["color"],
# gewoon via /api/config) en persoonlijke instellingen (cfg.pad_std_prefs / prof["prefs"]: snelheden, acceleratie,
# Xbox-opties, tegelgrootte, labels, thema). Prefs alleen via POST /api/profile/prefs; /api/config behoudt ze.
PROFILE_COLORS = ("indigo", "teal", "koraal", "roze", "amber", "groen", "blauw", "leisteen")
PROFILE_PREF_KEYS = ("ptz#spPan", "ptz#spTilt", "ptz#spZoom", "ptz#spFocus", "ptzAccel", "ptzAccBrake", "padSoftLevel",
                     "padInvY", "padPanOnly", "padSplit", "padMax", "tileLabels", "theme", "ptzTile")


def norm_prefs(prefs):
    """Alleen bekende sleutels, korte tekstwaarden (zoals ze in localStorage staan)."""
    out = {}
    if isinstance(prefs, dict):
        for k in PROFILE_PREF_KEYS:
            v = prefs.get(k)
            if v is None or isinstance(v, (dict, list)):
                continue
            v = str(v).strip()[:12]
            if v and re.fullmatch(r"[A-Za-z0-9.\-]+", v):
                out[k] = v
    return out


def _prefs_holder(cfg, profile):
    """(dict, sleutel) waar de instellingen van dit profiel staan."""
    if not profile or profile == "standaard":
        return cfg, "pad_std_prefs"
    for p in cfg.get("pad_profiles") or []:
        if isinstance(p, dict) and p.get("id") == profile:
            return p, "prefs"
    raise ValueError("Profiel niet gevonden")


def set_profile_prefs(profile, prefs):
    """Samenvoegen: waarde null = weg (standaard)."""
    with LOCK:
        cfg = json.load(open(CONFIG_PATH, encoding="utf-8"))
        holder, key = _prefs_holder(cfg, profile)
        cur = dict(holder.get(key) or {}) if isinstance(holder.get(key), dict) else {}
        for k, v in (prefs if isinstance(prefs, dict) else {}).items():
            if k not in PROFILE_PREF_KEYS:
                continue
            if v is None:
                cur.pop(k, None)
            else:
                cur[k] = v
        holder[key] = norm_prefs(cur)
        _write(cfg)
    broadcast({"type": "config"})
    return holder[key]


def set_pad_cal(cal, reset=False, profile=None):
    with LOCK:
        cfg = json.load(open(CONFIG_PATH, encoding="utf-8"))
        holder, key = _cal_holder(cfg, profile)
        if reset:
            if key == "pad_cal":
                cfg.pop("pad_cal", None)
            else:
                holder["cal"] = {}             # eigen afstelling = fabrieksstandaard
        else:
            src = holder.get(key) if key in holder else cfg.get("pad_cal")   # profiel zonder eigen: begint bij standaard
            stored = src if isinstance(src, dict) else {}
            cur = norm_pad_cal(stored)
            new = cal if isinstance(cal, dict) else {}
            sides = [k for k in PAD_CAL_DEFAULT if k in stored]
            for side in cur:                   # per stick samenvoegen: alleen meegestuurde velden wijzigen
                if isinstance(new.get(side), dict):
                    cur[side].update(new[side])
                    if side not in sides:
                        sides.append(side)
            cur = norm_pad_cal(cur)
            # 🧑 alleen sticks die echt zijn afgesteld opslaan: een ontbrekende stick = standaard
            # (rechter stick als tilt bij Gescheiden sticks dan 18 % dode zone i.p.v. 35 %, zie index.html padCal)
            holder[key] = {k: cur[k] for k in PAD_CAL_DEFAULT if k in sides}
        _write(cfg)
    broadcast({"type": "config"})
    return norm_pad_cal(holder.get(key))


def set_track_frame(cam_id, frame):
    frame = _tracker.norm_frame(frame)
    with LOCK:
        cfg = json.load(open(CONFIG_PATH, encoding="utf-8"))
        found = False
        for c in cfg.get("cameras", []):
            if c.get("id") == cam_id:
                c["track_frame"], found = frame, True
        if not found:
            raise KeyError(f"Camera {cam_id} niet gevonden")
        _write(cfg)
    t = TRACKERS.get(cam_id)
    if t:
        t.set_frame(frame)
    broadcast({"type": "config"})
    return frame


def _is_num(v):
    try:
        return v is not None and not isinstance(v, bool) and math.isfinite(float(v))
    except (TypeError, ValueError):
        return False


def set_track_tune(cam_id, tune, reset=False):
    """Afstelling van de pan-regelaar opslaan (reset = terug naar standaard) en een lopende tracker aanpassen."""
    with LOCK:
        cfg = json.load(open(CONFIG_PATH, encoding="utf-8"))
        cam = next((c for c in cfg.get("cameras", []) if c.get("id") == cam_id), None)
        if cam is None:
            raise KeyError(f"Camera {cam_id} niet gevonden")
        if reset:
            cam.pop("track_tune", None)
        elif not isinstance(tune, dict) or not (any(_is_num(tune.get(k)) for k in _tracker.TUNE_RANGE)
                                                or isinstance(tune.get("curve"), dict)):
            raise ValueError("Geen afstelling meegegeven (speed, lead, walk, fps of curve).")
        else:
            # ongeldige waarden laten de opgeslagen waarde staan (niet terug naar de standaard)
            cam["track_tune"] = _tracker.norm_tune(tune, _tracker.norm_tune(cam.get("track_tune")))
        val = _tracker.norm_tune(cam.get("track_tune"))
        _write(cfg)
    t = TRACKERS.get(cam_id)
    if t:
        t.set_tune(val)
    broadcast({"type": "config"})
    return val


def copy_track(cam_id, to, frame=True, tune=True):
    """🧑 Kader en/of afstelling van één camera naar andere camera's kopiëren (Volgen instellen → Geavanceerd).
    Grenzen (ruwe panwaarden, horen bij de plek van de camera) en de gekozen persoon gaan bewust niet mee."""
    if not (frame or tune):
        raise ValueError("Kies wat je wilt kopiëren (kader en/of hoe volgen).")
    to = [t for t in dict.fromkeys(to if isinstance(to, list) else []) if isinstance(t, str) and t != cam_id]
    if not to:
        raise ValueError("Kies minstens één andere camera.")
    with LOCK:
        cfg = json.load(open(CONFIG_PATH, encoding="utf-8"))
        cams = {c.get("id"): c for c in cfg.get("cameras", [])}
        src = cams.get(cam_id)
        if src is None:
            raise KeyError(f"Camera {cam_id} niet gevonden")
        missing = [t for t in to if t not in cams]
        if missing:
            raise KeyError(f"Camera {missing[0]} niet gevonden")
        for t in to:
            c = cams[t]
            if frame:
                if "track_frame" in src:
                    c["track_frame"] = _tracker.norm_frame(src["track_frame"])
                else:
                    c.pop("track_frame", None)
            if tune:
                if src.get("track_tune"):
                    c["track_tune"] = json.loads(json.dumps(src["track_tune"]))
                else:
                    c.pop("track_tune", None)
        vals = {t: (_tracker.norm_frame(cams[t].get("track_frame")), _tracker.norm_tune(cams[t].get("track_tune")))
                for t in to}
        _write(cfg)
    for t, (fr, tu) in vals.items():
        tr = TRACKERS.get(t)
        if tr:
            if frame:
                tr.set_frame(fr)
            if tune:
                tr.set_tune(tu)
    broadcast({"type": "config"})
    return {"ok": True, "to": to, "names": [cams[t].get("name") or t for t in to]}


def stop_tracking(cam_id, halt=True, quiet=False):
    timer = FOLLOW_TIMERS.pop(cam_id, None)
    if timer:
        timer.cancel()
    with TRACK_LOCK:
        t = TRACKERS.pop(cam_id, None)
    if t:
        t.stop(halt=halt)
        t.join(timeout=1.0)  # wacht tot de lopende detectie klaar is, zodat er geen pan meer achteraan komt
        save_learned(cam_id, force=True)
        telem_session(t)
    if not quiet and (t or TRACK_STATUS.get(cam_id, {}).get("on")):
        _track_status(cam_id, on=False, status="uit", problem=False, detail="", picked=False)


def telem_session(t):
    """🧑 Samenvatting van deze volgsessie naar de statistiek (alleen als die aan staat, en na ≥ 10 s volgen).
    De camera heet daar *Camera n* (plek in de lijst), nooit zijn naam."""
    if not TEL.active():
        return
    try:
        ids = [c.get("id") for c in (load_config().get("cameras") or [])]
        n = ids.index(t.cam_id) + 1 if t.cam_id in ids else 0
        cam = (load_config().get("cameras") or [])[n - 1] if n else {}
        s = t.summary({"camera": f"Camera {n}" if n else "Camera ?", "oefenstand": PRACTICE["on"],
                       "camera_model": caminfo_public(cam)})
        if s.get("gemeten_s", 0) >= 10:
            TEL.session(s)
    except Exception:  # noqa: BLE001
        pass      # statistiek mag het stoppen nooit hinderen


def follow_after_preset(cam, delay=2.5):
    """Na een preset met 'volgen' eerst de camera laten aankomen, dan pas volgen."""
    def go():
        FOLLOW_TIMERS.pop(cam["id"], None)
        try:
            start_tracking(cam)
        except Exception as e:  # noqa: BLE001
            _track_status(cam["id"], on=False, status=str(e), problem=True)
    t = threading.Timer(delay, go)
    t.daemon = True
    FOLLOW_TIMERS[cam["id"]] = t
    _track_status(cam["id"], on=True, status="wacht op preset…")
    t.start()


# ---------------------------------------------------------------- back-up en herstel

def ws_public():
    return {"active": ui_ws_id(), "list": WS["list"], "practice": PRACTICE["on"],
            "practice_from": PRACTICE["from"]}


def _practice_pos(n):
    """Verzonnen maar vaste positie voor een preset die de oefencamera nog niet kent."""
    return {"pan": ((n * 37) % 41 - 20) * 260, "tilt": ((n * 13) % 9 - 4) * 110,
            "zoom": (n * 1700) % 12000, "focus": 1000}


def practice_start():
    """Alle schermen naar een kopie van de actieve workspace met nagebootste camera's. De echte camera's
    krijgen dan geen commando's meer; de videomixer wordt losgekoppeld (tally zou anders verwarren)."""
    if PRACTICE["on"]:
        return
    if JOB.get("running"):
        raise ValueError("Er loopt nog een taak (uitlezen/terugzetten/laden). Wacht tot die klaar is.")
    src = WS["active"]
    s_cfg, s_thumbs = ws_paths(src)
    d_cfg, d_thumbs = ws_paths(PRACTICE_ID)
    shutil.rmtree(os.path.dirname(d_cfg), ignore_errors=True)
    os.makedirs(os.path.dirname(d_cfg), exist_ok=True)
    cfg = load_config()
    cams = []
    try:
        for cam in cfg.get("cameras", []):
            fc = _oefen.start_cam(cam.get("name") or cam["id"], label="OEFENEN")
            known = {int(n): {k: p.get(k, 0) for k in ("pan", "tilt", "zoom", "focus")}
                     for n, p in (cam.get("saved_positions") or {}).items() if str(n).isdigit()}
            nums = set(known) | {int(n) for n in (cam.get("presets") or {}) if str(n).isdigit()} | set(list_thumbs(cam, s_thumbs))
            for n in nums:
                fc.presets[n] = known.get(n) or _practice_pos(n)
            cams.append(fc)
            cam.update(host=f"127.0.0.1:{fc.http_port}", protocol="http", visca_port=fc.visca_port, user="", password="")
            cam.pop("stream_url", None)
        if cfg.get("midi"):
            cfg["midi"] = {**cfg["midi"], "enabled": False}
        with open(d_cfg, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)
        if os.path.isdir(s_thumbs):
            shutil.copytree(s_thumbs, d_thumbs, dirs_exist_ok=True)
        PRACTICE.update(on=True, cams=cams)
        PRACTICE["from"] = src
        _activate(PRACTICE_ID)
    except Exception:
        for fc in cams:
            fc.stop()
        PRACTICE.update(on=False, cams=[])
        PRACTICE["from"] = None
        raise


def practice_stop():
    """Terug naar de echte camera's; alles wat in de oefenstand veranderd is, vervalt."""
    if not PRACTICE["on"]:
        return
    src = PRACTICE["from"] or WS_DEFAULT
    cams = PRACTICE["cams"]
    PRACTICE.update(on=False, cams=[])
    PRACTICE["from"] = None
    try:
        _activate(src)
    finally:
        for fc in cams:
            fc.stop()
        shutil.rmtree(os.path.join(WS_DIR, PRACTICE_ID), ignore_errors=True)


def _ws_slug(name, taken):
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:30] or "workspace"
    slug, i = base, 2
    while slug in taken:
        slug, i = f"{base}-{i}", i + 1
    return slug


def ws_select(ws_id):
    """Andere workspace actief maken: alles wat met de vorige bezig is stoppen, paden omzetten."""
    if not any(w["id"] == ws_id for w in WS["list"]):
        raise ValueError("Onbekende workspace")
    if PRACTICE["on"]:
        raise ValueError("Stop eerst de oefenstand.")
    if ws_id == WS["active"]:
        return
    _activate(ws_id)


def ui_ws_id():
    """Workspace-id voor de schermen (localStorage-voorvoegsel): in de oefenstand die van de bron-workspace."""
    return PRACTICE["from"] if PRACTICE["on"] else WS["active"]


def _activate(ws_id):
    global CONFIG_PATH, THUMB_DIR
    if JOB.get("running"):
        raise ValueError("Er loopt nog een taak (uitlezen/terugzetten/laden). Wacht tot die klaar is.")
    osd_close_all()               # menu niet open laten staan op camera's van de vorige workspace
    for cam_id in list(TRACKERS) + list(FOLLOW_TIMERS):
        try:
            stop_tracking(cam_id, halt=True, quiet=True)
        except Exception:  # noqa: BLE001
            pass
    if _tracker:
        _tracker.LEARNED.clear()  # gemeten draaisnelheden horen bij de camera's van de vorige workspace
    with LOCK:
        WS["active"] = ws_id
        CONFIG_PATH, THUMB_DIR = ws_paths(ws_id)
        ws_save(WS)
    STATE.update(active=None, last_preset={}, adjusted={})
    JOB.update(running=False, kind="", cams={})
    with YT._lock:   # livestream van de vorige workspace niet laten hangen
        YT.state.update(channel="", live=False, upcoming=False, video_id=None, title=None, start=None, checked=None, error=None)
    load_config()          # maakt cameras.json aan als de workspace nog leeg is
    broadcast({"type": "workspace", "active": ui_ws_id(), "practice": PRACTICE["on"]})
    YT.refresh()
    MIDI.refresh()
    LD.refresh()
    with CAMSTATUS_LOCK:          # andere camera's: status, onderweg en ongedaan maken opnieuw
        CAMSTATUS.clear()
    MOVING.clear()
    UNDO.clear()


def ws_action(body):
    act = body.get("action")
    if PRACTICE["on"]:
        raise ValueError("Stop eerst de oefenstand.")
    taken = {w["id"] for w in WS["list"]}
    if act == "select":
        ws_select(str(body.get("id", "")))
    elif act == "create":
        name = str(body.get("name") or "").strip()[:60]
        if not name:
            raise ValueError("Geef de workspace een naam")
        if any(w["name"].lower() == name.lower() for w in WS["list"]):
            raise ValueError("Er is al een workspace met die naam")
        new_id = _ws_slug(name, taken)
        cfg_path, thumb_dir = ws_paths(new_id)
        os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
        src = body.get("copy_from")
        if src:
            if src not in taken:
                raise ValueError("Onbekende workspace om te kopiëren")
            s_cfg, s_thumbs = ws_paths(src)
            if os.path.exists(s_cfg):
                shutil.copyfile(s_cfg, cfg_path)
            if os.path.isdir(s_thumbs):
                shutil.copytree(s_thumbs, thumb_dir, dirs_exist_ok=True)
        else:
            empty = json.loads(json.dumps(DEFAULT_CONFIG))
            with open(cfg_path, "w", encoding="utf-8") as f:
                json.dump(empty, f, indent=2, ensure_ascii=False)
        WS["list"].append({"id": new_id, "name": name})
        ws_save(WS)
        broadcast({"type": "workspaces"})
        if body.get("select"):
            ws_select(new_id)
        return {**ws_public(), "created": new_id}
    elif act == "rename":
        w = next((w for w in WS["list"] if w["id"] == body.get("id")), None)
        name = str(body.get("name") or "").strip()[:60]
        if not w or not name:
            raise ValueError("Onbekende workspace of lege naam")
        w["name"] = name
        ws_save(WS)
        broadcast({"type": "workspaces"})
    elif act == "delete":
        ws_id = body.get("id")
        if ws_id == WS_DEFAULT:
            raise ValueError("De standaard-workspace kan niet weg")
        if ws_id == WS["active"]:
            raise ValueError("Kies eerst een andere workspace")
        if ws_id not in taken:
            raise ValueError("Onbekende workspace")
        WS["list"] = [w for w in WS["list"] if w["id"] != ws_id]
        ws_save(WS)
        shutil.rmtree(os.path.join(WS_DIR, ws_id), ignore_errors=True)
        broadcast({"type": "workspaces"})
    else:
        raise ValueError("Onbekende actie")
    return ws_public()


JOB = {"type": "job", "running": False, "kind": "", "cams": {}}
JOB_LOCK = threading.Lock()


def _safe_id(cam_id):
    return "".join(ch for ch in cam_id if ch.isalnum() or ch in "-_")


def list_thumbs(cam, tdir=None):
    prefix = _safe_id(cam["id"]) + "_"
    try:
        files = os.listdir(tdir or THUMB_DIR)
    except OSError:
        return []
    return sorted(int(f[len(prefix):-4]) for f in files
                  if f.startswith(prefix) and f.endswith(".jpg") and f[len(prefix):-4].isdigit())


def now_stamp():
    return datetime.datetime.now().isoformat(timespec="seconds")


def _ws_name(ws_id):
    if ws_id == PRACTICE_ID:
        return "Oefenstand"
    return next((w["name"] for w in WS["list"] if w["id"] == ws_id), ws_id)


def make_backup(with_passwords=True, ws_id=None):
    """Back-up van één workspace (standaard de actieve)."""
    ws_id = ws_id or WS["active"]
    if ws_id == WS["active"]:
        cfg, tdir = load_config(), THUMB_DIR
    else:
        cfg_path, tdir = ws_paths(ws_id)
        try:
            with open(cfg_path, encoding="utf-8") as f:
                cfg = json.load(f)
        except (OSError, ValueError):
            cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if not with_passwords:
        for cam in cfg.get("cameras", []):
            cam.pop("password", None)
        ((cfg.get("liederen") or {}).get("voordienst") or {}).pop("token", None)
    thumbs = {}
    for cam in cfg.get("cameras", []):
        for n in list_thumbs(cam, tdir):
            with open(thumb_path(cam, n, tdir), "rb") as f:
                thumbs[f"{cam['id']}/{n}"] = base64.b64encode(f.read()).decode()
    return {"type": "ptz-control-backup", "version": 1, "created": now_stamp(),
            "workspace": {"id": ws_id, "name": _ws_name(ws_id)},
            "with_passwords": with_passwords, "config": cfg, "thumbs": thumbs}


def make_backup_all(with_passwords=True):
    """Alle workspaces in één bestand."""
    return {"type": "ptz-control-backup-all", "version": 1, "created": now_stamp(),
            "with_passwords": with_passwords, "active": ui_ws_id(),
            "workspaces": [make_backup(with_passwords, w["id"]) for w in WS["list"]]}


# ---------------------------------------------------------------- automatische back-up
# 🧑 Elke dag en altijd vóór een update een back-up van alle workspaces (met wachtwoorden, want lokaal) in
# DATA_DIR/backups/; de laatste AUTOBK_KEEP blijven bewaard.
AUTOBK_DIR = os.path.join(DATA_DIR, "backups")
AUTOBK_KEEP = 10
AUTOBK_EVERY = float(os.environ.get("PTZ_AUTOBK_EVERY", 24 * 3600))
AUTOBK_LOCK = threading.Lock()


def autobackup_list():
    try:
        names = sorted((n for n in os.listdir(AUTOBK_DIR) if n.startswith("auto-") and n.endswith(".json")), reverse=True)
    except OSError:
        return []
    out = []
    for n in names:
        m = re.match(r"auto-(\d{8})-(\d{6})-(.+)\.json$", n)
        try:
            size = os.path.getsize(os.path.join(AUTOBK_DIR, n))
        except OSError:
            continue
        created = f"{m.group(1)[:4]}-{m.group(1)[4:6]}-{m.group(1)[6:]} {m.group(2)[:2]}:{m.group(2)[2:4]}" if m else ""
        out.append({"name": n, "created": created, "reason": (m.group(3) if m else "").replace("-", " "), "size": size})
    return out


def autobackup(reason="handmatig"):
    with AUTOBK_LOCK:
        os.makedirs(AUTOBK_DIR, exist_ok=True)
        data = make_backup_all(True)
        data["auto_reason"] = reason
        slug = re.sub(r"[^a-z0-9]+", "-", reason.lower()).strip("-") or "auto"
        name = f"auto-{datetime.datetime.now():%Y%m%d-%H%M%S}-{slug}.json"
        tmp = os.path.join(AUTOBK_DIR, name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, os.path.join(AUTOBK_DIR, name))
        for old in autobackup_list()[AUTOBK_KEEP:]:
            try:
                os.remove(os.path.join(AUTOBK_DIR, old["name"]))
            except OSError:
                pass
    broadcast({"type": "autobackup"})
    if reason != "handmatig":
        syslog(f"Automatische back-up gemaakt ({reason})")
    return name


def autobackup_file(name):
    if not re.fullmatch(r"auto-[0-9]{8}-[0-9]{6}-[a-z0-9-]+\.json", name or ""):
        raise KeyError("onbekende back-up")
    path = os.path.join(AUTOBK_DIR, name)
    if not os.path.isfile(path):
        raise KeyError("onbekende back-up")
    return path


def autobackup_loop():
    time.sleep(float(os.environ.get("PTZ_AUTOBK_FIRST", 60)))
    while True:
        try:
            last = autobackup_list()
            age = time.time() - os.path.getmtime(os.path.join(AUTOBK_DIR, last[0]["name"])) if last else None
            if age is None or age >= AUTOBK_EVERY:
                autobackup("dagelijks")
        except Exception as e:  # noqa: BLE001
            print(f"Automatische back-up mislukt: {e}")
        time.sleep(min(3600, AUTOBK_EVERY))


# ---------------------------------------------------------------- pincode / alleen kijken
# 🧑 Met een pincode kan iedereen op het netwerk meekijken, maar alleen wie de pincode heeft ingevoerd kan bedienen.
# Deze computer zelf (localhost en het eigen LAN-adres) heeft nooit een pincode nodig, zodat je jezelf niet buitensluit.
ACCESS_FILE = os.path.join(DATA_DIR, "toegang.json")
ACCESS_LOCK = threading.Lock()
TOKEN_DAYS = 180
FAILS = {}            # ip -> [tijdstippen van foute pogingen]
OPEN_POSTS = {"/api/access/unlock", "/api/access/lock"}


def _access():
    try:
        with open(ACCESS_FILE, encoding="utf-8") as f:
            a = json.load(f)
    except (OSError, ValueError):
        a = {}
    a.setdefault("tokens", {})
    return a


def _access_save(a):
    tmp = ACCESS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(a, f)
    os.replace(tmp, ACCESS_FILE)
    try:
        os.chmod(ACCESS_FILE, 0o600)
    except OSError:
        pass


def _pin_hash(pin, salt):
    return hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), 120_000).hex()


def pin_set():
    return bool(_access().get("pin_hash"))


def is_local(ip):
    if os.environ.get("PTZ_TEST_NOLOCAL"):     # tests: doen alsof elk verzoek van een ander apparaat komt
        return False
    return ip in ("127.0.0.1", "::1", "::ffff:127.0.0.1") or ip == local_ip()


def token_ok(token):
    if not token:
        return False
    with ACCESS_LOCK:
        a = _access()
        exp = a["tokens"].get(token)
        return bool(exp and exp > time.time())


def new_token():
    tok = secrets.token_urlsafe(24)
    with ACCESS_LOCK:
        a = _access()
        now = time.time()
        a["tokens"] = {t: e for t, e in a["tokens"].items() if e > now}
        a["tokens"][tok] = now + TOKEN_DAYS * 86400
        _access_save(a)
    return tok


def check_pin(ip, pin):
    now = time.time()
    FAILS[ip] = [t for t in FAILS.get(ip, []) if now - t < 60]
    if len(FAILS[ip]) >= 5:
        raise PermissionError("Te veel foute pogingen. Wacht een minuut.")
    a = _access()
    if not a.get("pin_hash"):
        return True
    ok = hmac.compare_digest(_pin_hash(str(pin), a["salt"]), a["pin_hash"])
    if not ok:
        FAILS[ip].append(now)
    return ok


def set_pin(pin):
    pin = str(pin or "").strip()
    with ACCESS_LOCK:
        a = _access()
        if not pin:
            a.pop("pin_hash", None)
            a.pop("salt", None)
        else:
            if not re.fullmatch(r"[0-9]{4,8}", pin):
                raise ValueError("Pincode: 4 tot 8 cijfers")
            a["salt"] = secrets.token_hex(16)
            a["pin_hash"] = _pin_hash(pin, a["salt"])
        a["tokens"] = {}           # nieuwe of geen pincode: alle apparaten opnieuw laten inloggen
        _access_save(a)


def restore_backup(data, ws_id=None):
    """Back-up van één workspace terugzetten in ws_id (standaard de actieve)."""
    if not isinstance(data, dict) or data.get("type") != "ptz-control-backup":
        raise ValueError("Dit is geen PTZ Control-back-upbestand")
    new = data.get("config") or {}
    if not isinstance(new.get("cameras"), list):
        raise ValueError("Back-up bevat geen camera's")
    ws_id = ws_id or WS["active"]
    active = ws_id == WS["active"]
    cfg_path, tdir = ws_paths(ws_id)
    try:
        with open(cfg_path, encoding="utf-8") as f:
            cur_cfg = json.load(f)
        current = {c["id"]: c for c in cur_cfg.get("cameras", [])}
    except (OSError, ValueError):
        cur_cfg, current = {}, {}
    # back-up zonder wachtwoorden: token van de Voordienst app houden
    new_vd = (new.get("liederen") or {}).get("voordienst")
    old_tok = ((cur_cfg.get("liederen") or {}).get("voordienst") or {}).get("token")
    if isinstance(new_vd, dict) and "token" not in new_vd and old_tok:
        new_vd["token"] = old_tok
    for cam in new["cameras"]:
        cam.pop("thumbs", None)
        old = current.get(cam.get("id"), {})
        if "password" not in cam and old.get("password"):   # back-up zonder wachtwoorden: huidige houden
            cam["password"] = old["password"]
    os.makedirs(tdir, exist_ok=True)
    with LOCK:
        tmp = cfg_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(new, f, indent=2, ensure_ascii=False)
        os.replace(tmp, cfg_path)
    count = 0
    cams = {c["id"]: c for c in new["cameras"]}
    for key, b64 in (data.get("thumbs") or {}).items():
        cam_id, _, n = key.rpartition("/")
        if cam_id in cams and n.isdigit():
            with open(thumb_path(cams[cam_id], int(n), tdir), "wb") as f:
                f.write(base64.b64decode(b64))
            count += 1
    if active:
        broadcast({"type": "config"})
        YT.refresh()
    return {"cameras": len(new["cameras"]), "thumbs": count, "workspace": ws_id}


def restore_any(body):
    """Terugzetten: één workspace (in de huidige of als nieuwe) of een back-up van alle workspaces."""
    if body.get("type") == "ptz-control-backup-all":
        done = []
        for item in body.get("workspaces") or []:
            src = item.get("workspace") or {}
            wid, name = str(src.get("id") or ""), str(src.get("name") or "").strip() or "Workspace"
            if not any(w["id"] == wid for w in WS["list"]):
                taken = {w["id"] for w in WS["list"]}
                wid = wid if re.fullmatch(r"[a-z0-9-]{1,40}", wid) and wid not in taken else _ws_slug(name, taken)
                WS["list"].append({"id": wid, "name": name})
                ws_save(WS)
            r = restore_backup(item, wid)
            done.append({"id": wid, "name": _ws_name(wid), "cameras": r["cameras"], "thumbs": r["thumbs"]})
        broadcast({"type": "workspaces"})
        return {"workspaces": done}
    target = body.pop("_target", "current")
    if target == "new":
        name = str(body.pop("_name", "") or (body.get("workspace") or {}).get("name") or "Teruggezet").strip()[:60]
        if any(w["name"].lower() == name.lower() for w in WS["list"]):
            name = f"{name} ({datetime.date.today().isoformat()})"
        created = ws_action({"action": "create", "name": name})["created"]
        r = restore_backup(body, created)
        return {**r, "created": created, "name": name}
    return restore_backup(body)


def _job_update(cam_id, **kw):
    with JOB_LOCK:
        JOB["cams"].setdefault(cam_id, {}).update(kw)
        snapshot = json.loads(json.dumps(JOB))
    broadcast(snapshot)


def start_job(kind, cam_ids, opts):
    """kind = 'capture' (uit camera lezen), 'apply' (terugzetten), 'load' (presets laden) of 'captest' (presetaantal testen)."""
    with JOB_LOCK:
        if JOB["running"]:
            raise RuntimeError("Er loopt al een back-uptaak")
        cfg = load_config()
        cams = [c for c in cfg.get("cameras", []) if c["id"] in cam_ids]
        if not cams:
            raise ValueError("Geen camera's gekozen")
        busy = [c.get("name") or c["id"] for c in cams if osd_is_open(c["id"])]
        if busy:
            raise ValueError("Het OSD-menu staat open op " + ", ".join(busy) + ": sluit het eerst.")
        JOB.update(running=True, kind=kind, cams={c["id"]: {"status": "wachten", "msg": "", "errors": []} for c in cams})
    preset_count = int(cfg.get("preset_count") or 12)
    stamp = now_stamp()
    results = {}

    def work(cam):
        cid = cam["id"]
        stop_tracking(cid, halt=True)
        try:
            prog = lambda m: _job_update(cid, status="bezig", msg=m)  # noqa: E731
            if kind == "captest":
                r = _backup.capacity_test(cam, prog)
                r["_tested"] = stamp
                results[cid] = r
                errs = [f"preset {t['n']}: {t['note']}" for t in r["tested"]
                        if "LET OP" in t["note"] or (not t["ok"] and t["n"] < r["max"])]
                left = [t["n"] for t in r["tested"] if t.get("left_test")]
                msg = (f"hoogste werkende preset: {r['max']} ({r['total']} bruikbaar)" if r["max"] else "geen enkele preset werkte") + \
                      (f" · testpositie staat nu in: {', '.join(map(str, left))}" if left else "")
                back = STATE["last_preset"].get(cid)
                if back:
                    try:
                        run_command(cam, "preset_call", {"n": back})
                    except Exception:  # noqa: BLE001
                        pass
                _job_update(cid, capacity=r)
            elif kind == "load":
                upto = clamp(opts.get("upto") or preset_count, 1, 254)
                presets = [n for n in range(1, upto + 1) if _backup.usable(n)]
                photos = bool(opts.get("thumbs"))
                shot = (lambda n, _pos, c=cam: capture_thumb(c, n)) if photos else None
                pos, _img, errs = _backup.capture_camera(cam, presets, True, False, prog, stamp, on_preset=shot)
                found = sorted(int(n) for n, p in pos.items() if p.get("moved"))
                empty = sorted(int(n) for n, p in pos.items() if not p.get("moved"))
                for n in empty:  # foto van een lege preset weggooien
                    try:
                        os.remove(thumb_path(cam, n))
                        broadcast({"type": "thumb", "cam": cid, "n": n})
                    except OSError:
                        pass
                results[cid] = ({str(n): pos[str(n)] for n in found}, None)
                back = STATE["last_preset"].get(cid)
                if back:
                    try:
                        run_command(cam, "preset_call", {"n": back})
                    except Exception:  # noqa: BLE001
                        pass
                msg = (f"{len(found)} presets gevonden: {', '.join(map(str, found))}" if found else "geen presets gevonden") + \
                      (f" · leeg: {', '.join(map(str, empty))}" if empty else "")
                _job_update(cid, found=found, empty=empty)
            elif kind == "capture":
                cam["thumbs"] = list_thumbs(cam)
                presets = _backup.preset_list(cam, preset_count, opts.get("presets", "used"))
                pos, img, errs = _backup.capture_camera(cam, presets, opts.get("positions"), opts.get("image"), prog, stamp)
                results[cid] = (pos, img)
                # camera terug naar de preset die LIVE stond
                back = STATE["last_preset"].get(cid)
                if back and opts.get("positions"):
                    try:
                        run_command(cam, "preset_call", {"n": back})
                    except Exception:  # noqa: BLE001
                        pass
                summary = []
                if opts.get("positions"):
                    summary.append(f"{len(pos)} presetposities")
                if img:
                    summary.append("beeldinstellingen")
                msg = "gelezen: " + ", ".join(summary) if summary else "niets gelezen"
            else:
                errs = _backup.restore_camera(cam, opts.get("positions"), opts.get("image"), prog)
                n = len(cam.get("saved_positions") or {}) if opts.get("positions") else 0
                msg = "teruggezet" + (f": {n} presets" if n else "") + (" + beeld" if opts.get("image") and cam.get("saved_image") else "")
            _job_update(cid, status="klaar" if not errs else "klaar met meldingen", msg=msg, errors=errs)
        except OSError as e:
            _job_update(cid, status="fout", msg=f"Camera niet bereikbaar via VISCA (poort {cam.get('visca_port') or 5678}): {e}")
        except Exception as e:  # noqa: BLE001
            _job_update(cid, status="fout", msg=str(e))

    def run_all():
        threads = [threading.Thread(target=work, args=(c,), daemon=True) for c in cams]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        if kind == "captest" and results:
            with LOCK:
                fresh = json.load(open(CONFIG_PATH, encoding="utf-8"))
                for cam in fresh.get("cameras", []):
                    if cam["id"] in results:
                        cam["preset_capacity"] = results[cam["id"]]
                _write(fresh)
            broadcast({"type": "config"})
        if kind in ("capture", "load") and results:
            with LOCK:
                fresh = json.load(open(CONFIG_PATH, encoding="utf-8"))
                top = 0
                for cam in fresh.get("cameras", []):
                    if cam["id"] in results:
                        pos, img = results[cam["id"]]
                        if pos:
                            cam.setdefault("saved_positions", {}).update(pos)
                            top = max([top] + [int(n) for n in pos])
                        if img:
                            cam["saved_image"] = img
                need = _backup.count_upto(top) if top else 0
                if kind == "load" and need > int(fresh.get("preset_count") or 12):
                    fresh["preset_count"] = min(244, need)   # genoeg tegels om de gevonden presets te tonen
                _write(fresh)
            broadcast({"type": "config"})
        with JOB_LOCK:
            JOB["running"] = False
            snapshot = json.loads(json.dumps(JOB))
        broadcast(snapshot)

    threading.Thread(target=run_all, daemon=True).start()


# ---------------------------------------------------------------- web server
class Handler(BaseHTTPRequestHandler):
    server_version = "PTZControl/1.0"

    def log_message(self, fmt, *args):  # rustigere console
        if "/api/snapshot" not in (str(args[0]) if args else ""):
            super().log_message(fmt, *args)

    def _send(self, code, body, ctype="application/json", headers=None):
        self._code, self._resp = code, body
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _token(self):
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "ptz_auth":
                return v
        return ""

    def _authorized(self):
        """Mag dit apparaat bedienen? Zonder pincode altijd; anders deze computer zelf of een geldige sessie."""
        return not pin_set() or is_local(self.client_address[0]) or token_ok(self._token())

    def _who(self):
        """Naam voor het activiteitenlog: de apparaatnaam die de UI meestuurt (X-PTZ-Device) + IP-adres."""
        ip = self.client_address[0]
        name = re.sub(r"[\x00-\x1f<>]", "", unquote(self.headers.get("X-PTZ-Device") or "")).strip()[:40]
        where = "deze computer" if is_local(ip) else ip
        return (f"{name} ({where})" if name else where), ip

    def _deny(self):
        return self._send(403, {"ok": False, "need_pin": True,
                                "error": "Alleen kijken: voer de pincode in om te bedienen."})

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):
        u = urlparse(self.path)
        if u.path in ("/", "/index.html"):
            with open(INDEX_PATH, "rb") as f:
                html = f.read()
            # workspace meegeven vóór er iets geladen wordt (per-apparaat-instellingen zijn per workspace)
            meta = (f'<meta name="ptz-workspace" content="{ui_ws_id()}">'
                    f'<meta name="ptz-practice" content="{1 if PRACTICE["on"] else 0}">').encode()
            return self._send(200, html.replace(b"<head>", b"<head>" + meta, 1), "text/html; charset=utf-8")
        if u.path == "/api/workspaces":
            return self._send(200, ws_public())
        if u.path == "/api/config":
            cfg = load_config()
            for cam in cfg.get("cameras", []):
                cam["thumbs"] = list_thumbs(cam)
                # 🔑 camerawachtwoord nooit naar een scherm (ook meekijkers zien GET's); alleen of er een is
                cam["password_set"] = bool(cam.pop("password", ""))
            cfg["tracking_error"] = tracking_error()
            cfg["first_run"] = first_run(cfg)
            stored_cal = cfg.get("pad_cal") if isinstance(cfg.get("pad_cal"), dict) else {}
            cfg["pad_cal_set"] = {k: k in stored_cal for k in PAD_CAL_DEFAULT}   # welke stick is zelf afgesteld
            cfg["pad_cal"] = norm_pad_cal(stored_cal)   # altijd volledig (ontbreekt = standaard)
            cfg["pad_cal_default"] = norm_pad_cal(None)
            for prof in cfg.get("pad_profiles") or []:   # eigen afstelling van een knoppenprofiel: zelfde vorm
                if isinstance(prof, dict) and isinstance(prof.get("cal"), dict):
                    prof["cal_set"] = {k: k in prof["cal"] for k in PAD_CAL_DEFAULT}
                    prof["cal"] = norm_pad_cal(prof["cal"])
            if cfg.get("liederen"):           # zonder token (de UI gebruikt /api/liederen; POST /api/config behoudt hem)
                cfg["liederen"] = _liederen.public_cfg(cfg["liederen"])
            return self._send(200, cfg)
        if u.path == "/api/access":
            return self._send(200, {"pin_set": pin_set(), "unlocked": self._authorized(), "local": is_local(self.client_address[0])})
        if u.path == "/api/autobackup":
            return self._send(200, {"list": autobackup_list(), "keep": AUTOBK_KEEP})
        if u.path == "/api/autobackup/file":
            if not self._authorized():
                return self._deny()
            try:
                path = autobackup_file(parse_qs(u.query).get("name", [""])[0])
            except KeyError as e:
                return self._send(404, {"error": e.args[0]})
            with open(path, "rb") as f:
                body = f.read()
            dl = parse_qs(u.query).get("download", ["0"])[0] == "1"
            return self._send(200, body, "application/json; charset=utf-8",
                              {"Content-Disposition": f'attachment; filename="ptz-control-{os.path.basename(path)}"'} if dl else None)
        if u.path == "/api/backup":
            if not self._authorized():
                return self._deny()
            q = parse_qs(u.query)
            pw = q.get("passwords", ["1"])[0] == "1"
            if q.get("all", ["0"])[0] == "1":
                data, label = make_backup_all(pw), "alle-workspaces"
            else:
                data = make_backup(pw)
                label = re.sub(r"[^a-z0-9]+", "-", _ws_name(WS["active"]).lower()).strip("-") or "workspace"
            body = json.dumps(data, ensure_ascii=False, indent=1).encode()
            who, ip = self._who()
            ACTLOG.add("Back-up gedownload" + (" (met wachtwoorden)" if pw else ""), who=who, ip=ip)
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Disposition",
                             f'attachment; filename="ptz-control-backup-{label}-{datetime.date.today().isoformat()}.json"')
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return None
        if u.path == "/api/job":
            return self._send(200, JOB)
        if u.path == "/api/state":
            return self._send(200, STATE)
        if u.path == "/api/youtube":
            return self._send(200, YT.snapshot())
        if u.path == "/api/update":
            return self._send(200, UPD.snapshot())
        if u.path == "/api/log":
            try:
                since = int(parse_qs(u.query).get("since", ["0"])[0])
            except ValueError:
                since = 0
            return self._send(200, {"entries": ACTLOG.since(since, 2000)})
        if u.path == "/api/log.txt":
            name = f"ptz-control-activiteit-{datetime.date.today().isoformat()}.txt"
            return self._send(200, ACTLOG.text(), "text/plain; charset=utf-8",
                              {"Content-Disposition": f'attachment; filename="{name}"'})
        if u.path == "/api/track/log.csv":   # meetlog van het volgen (geen geheimen: posities en snelheden)
            # ?vorige=1 = het doorgeschoven bestand (het log van vóór de laatste 150.000 regels)
            vorige = parse_qs(u.query).get("vorige", [""])[0] == "1"
            pad = os.path.splitext(TRACK_LOG_PATH)[0] + ".1.csv" if vorige else TRACK_LOG_PATH
            try:
                with open(pad, "rb") as f:
                    data = f.read()
            except OSError:
                data = b""
            if not data:
                return self._send(404, {"ok": False, "error": "Nog geen meetlog: zet eerst persoon volgen aan."})
            name = f"ptz-control-volgen-{datetime.date.today().isoformat()}{'-vorige' if vorige else ''}.csv"
            return self._send(200, data, "text/csv; charset=utf-8",
                              {"Content-Disposition": f'attachment; filename="{name}"'})
        if u.path == "/api/zoomscale":   # 🧑 snelheid volgt de zoom: huidige factor van een camera (wacht op een meting)
            try:
                cam = find_camera(parse_qs(u.query).get("cam", [""])[0])
            except KeyError as e:
                return self._send(404, {"ok": False, "error": e.args[0]})
            sc = zoom_scale(cam, wait=True)
            return self._send(200, {"ok": True, "cam": cam["id"], "scale": None if sc is None else round(sc * 100)})
        if u.path == "/api/camstatus":
            with CAMSTATUS_LOCK:
                return self._send(200, {"type": "camstatus", "cams": dict(CAMSTATUS)})
        if u.path == "/api/midi":
            return self._send(200, {**MIDI.snapshot(), "config": _midi.norm_cfg(_midi_cfg())})
        if u.path == "/api/liederen":
            return self._send(200, {**LD.snapshot(), "config": _liederen.public_cfg(_liederen_cfg())})
        if u.path == "/api/telemetrie":
            return self._send(200, TEL.public())
        if u.path == "/api/meldingen":            # 🧑 eigen meldingen + status van de makers (terugkoppeling)
            return self._send(200, TEL.reports_public())
        if u.path == "/api/melding/voorbeeld":     # 🧑 wat er verstuurd zou worden (alleen bij bedienrecht)
            if not self._authorized():
                return self._send(403, {"error": "Pincode nodig", "need_pin": True})
            q = parse_qs(u.query)
            want = {k: q.get(k, ["0"])[0] == "1" for k in ("log", "meetlog", "instellingen")}
            return self._send(200, {"bijlagen": report_attachments(want), "kan": TEL.can_report()})
        if u.path == "/api/midi/log":
            seq = int(parse_qs(u.query).get("since", ["0"])[0] or 0)
            return self._send(200, MIDI.log_since(seq))
        if u.path == "/api/midi/log.txt":
            body = MIDI.log_text().encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Disposition",
                             f'attachment; filename="v1hd-verkenning-{datetime.datetime.now():%Y%m%d-%H%M}.txt"')
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return None
        if u.path == "/api/events":
            return self._sse()
        if u.path == "/api/thumb":
            q = parse_qs(u.query)
            try:
                path = thumb_path(find_camera(q.get("cam", [""])[0]), clamp(q.get("n", ["0"])[0], 0, 254))
                with open(path, "rb") as f:
                    return self._send(200, f.read(), "image/jpeg")
            except (KeyError, OSError):
                return self._send(404, {"error": "geen thumbnail"})
        if u.path == "/api/track/look.jpg":
            look = LOOKS.get(parse_qs(u.query).get("cam", [""])[0])
            if not look or not look["jpeg"]:
                return self._send(404, {"error": "geen volgbeeld"})
            return self._send(200, look["jpeg"], "image/jpeg")
        if u.path == "/api/snapshot":
            cam_id = parse_qs(u.query).get("cam", [""])[0]
            try:
                data, ctype = http_get(find_camera(cam_id), "/snapshot.jpg", binary=True)
                return self._send(200, data, ctype)
            except Exception as e:  # noqa: BLE001
                return self._send(502, {"error": str(e)})
        self._send(404, {"error": "niet gevonden"})

    # --- Server-Sent Events: browsers houden de camerakeuze onderling gelijk
    def _sse(self):
        q = queue.Queue()
        with SUB_LOCK:
            SUBSCRIBERS.append(q)
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(f"data: {json.dumps({'type': 'state', **STATE})}\n\n".encode())
            if JOB["cams"]:
                self.wfile.write(f"data: {json.dumps(JOB)}\n\n".encode())
            for st in list(TRACK_STATUS.values()):
                self.wfile.write(f"data: {json.dumps(st)}\n\n".encode())
            self.wfile.write(f"data: {json.dumps(YT.snapshot())}\n\n".encode())
            self.wfile.write(f"data: {json.dumps(UPD.snapshot())}\n\n".encode())
            self.wfile.write(f"data: {json.dumps(MIDI.snapshot())}\n\n".encode())
            self.wfile.write(f"data: {json.dumps(LD.snapshot())}\n\n".encode())
            with CAMSTATUS_LOCK:
                self.wfile.write(f"data: {json.dumps({'type': 'camstatus', 'cams': dict(CAMSTATUS)})}\n\n".encode())
            self.wfile.write(f"data: {json.dumps(osd_snapshot())}\n\n".encode())
            for cid in list(MOVING):
                self.wfile.write(f"data: {json.dumps({'type': 'moving', 'cam': cid, 'moving': True})}\n\n".encode())
            self.wfile.flush()
            while True:
                try:
                    ev = q.get(timeout=15)
                    self.wfile.write(f"data: {json.dumps(ev)}\n\n".encode())
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            with SUB_LOCK:
                SUBSCRIBERS.remove(q)


    def do_HEAD(self):
        """Alleen bestaan-check van thumbnails (gebruikt door de interface)."""
        u = urlparse(self.path)
        code = 404
        if u.path == "/api/thumb":
            q = parse_qs(u.query)
            try:
                path = thumb_path(find_camera(q.get("cam", [""])[0]), clamp(q.get("n", ["0"])[0], 0, 254))
                code = 200 if os.path.exists(path) else 404
            except KeyError:
                code = 404
        elif u.path in ("/", "/index.html"):
            code = 200
        self.send_response(code)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def do_POST(self):
        self._code, self._resp, self._req = None, None, {}
        try:
            return self._do_post()
        finally:
            path = urlparse(self.path).path
            if path == "/api/log/clear" and self._code == 200:
                ACTLOG.clear()
            try:
                d = describe_request(path, self._req if isinstance(self._req, dict) else {}, self._code or 500, self._resp)
                if d:
                    who, ip = self._who()
                    ACTLOG.add(d[0], d[1], who=who, ip=ip, cam=d[2])
            except Exception as e:  # noqa: BLE001
                print(f"Activiteitenlog: {e}")

    def _do_post(self):
        u = urlparse(self.path)
        try:
            body = self._body()
        except json.JSONDecodeError:
            return self._send(400, {"error": "ongeldige JSON"})
        self._req = body
        if u.path not in OPEN_POSTS and not self._authorized():
            return self._deny()

        ip = self.client_address[0]
        if u.path == "/api/access/unlock":
            try:
                if not check_pin(ip, body.get("pin", "")):
                    return self._send(403, {"ok": False, "error": "Pincode klopt niet"})
            except PermissionError as e:
                return self._send(429, {"ok": False, "error": str(e)})
            tok = new_token()
            return self._send(200, {"ok": True}, headers={
                "Set-Cookie": f"ptz_auth={tok}; Path=/; Max-Age={TOKEN_DAYS * 86400}; HttpOnly; SameSite=Strict"})
        if u.path == "/api/access/lock":
            tok = self._token()
            with ACCESS_LOCK:
                a = _access()
                if a["tokens"].pop(tok, None) is not None:
                    _access_save(a)
            return self._send(200, {"ok": True}, headers={"Set-Cookie": "ptz_auth=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict"})
        if u.path == "/api/access/set":
            try:
                set_pin(body.get("pin", ""))
            except ValueError as e:
                return self._send(400, {"ok": False, "error": str(e)})
            broadcast({"type": "access"})
            hdr = None
            if body.get("pin") and not is_local(ip):    # dit apparaat blijft ingelogd
                hdr = {"Set-Cookie": f"ptz_auth={new_token()}; Path=/; Max-Age={TOKEN_DAYS * 86400}; HttpOnly; SameSite=Strict"}
            return self._send(200, {"ok": True, "pin_set": pin_set()}, headers=hdr)
        if u.path == "/api/access/logout_all":
            with ACCESS_LOCK:
                a = _access()
                a["tokens"] = {}
                _access_save(a)
            broadcast({"type": "access"})
            return self._send(200, {"ok": True})
        if u.path == "/api/autobackup/now":
            try:
                return self._send(200, {"ok": True, "name": autobackup("handmatig")})
            except Exception as e:  # noqa: BLE001
                return self._send(500, {"ok": False, "error": str(e)})

        if u.path == "/api/config":
            if not isinstance(body.get("cameras"), list):
                return self._send(400, {"error": "cameras ontbreekt"})
            body.pop("tracking_error", None)
            body.pop("first_run", None)
            body.pop("pad_cal_default", None)
            body.pop("pad_cal_set", None)
            body.pop("obs", None)  # OBS-koppeling (stream starten/stoppen) is verwijderd
            body.pop("scenes", None)  # scènes zijn verwijderd
            allow_empty = body.pop("allow_empty", None) is True
            old_cfg = load_config()
            # 🧑 beveiliging (14 dec 2026, na een leeggeraakte workspace bij de gebruiker): een opslag zonder camera's
            # over een workspace mét camera's alleen als iemand in Camera's zelf alles weghaalde (allow_empty).
            # Een scherm met een lege of verouderde cfg kan zo niet alles wissen.
            if not body["cameras"] and old_cfg.get("cameras") and not allow_empty:
                return self._send(409, {"error": "Opslaan geweigerd: dit zou alle camera's uit workspace "
                                                 f"{_ws_name(WS['active'])} verwijderen. Herlaad de pagina."})
            old_yt = (old_cfg.get("youtube") or {}).get("channel", "")
            yt = body.get("youtube") if isinstance(body.get("youtube"), dict) else old_cfg.get("youtube")
            if yt:
                chan = str(yt.get("channel") or "").strip()[:200]
                if chan:
                    try:
                        _youtube.channel_path(chan)
                    except ValueError as e:
                        return self._send(400, {"error": str(e)})
                body["youtube"] = {"channel": chan}
            else:
                body.pop("youtube", None)
            # videomixer-instellingen alleen via /api/midi/config (een verouderd scherm mag ze niet wissen)
            body.pop("midi", None)
            if old_cfg.get("midi"):
                body["midi"] = old_cfg["midi"]
            # liederen-koppeling idem: alleen via /api/liederen/config
            body.pop("liederen", None)
            if old_cfg.get("liederen"):
                body["liederen"] = old_cfg["liederen"]
            # Xbox-sticks afstellen idem: alleen via /api/pad/cal
            body.pop("pad_cal", None)
            if old_cfg.get("pad_cal"):
                body["pad_cal"] = old_cfg["pad_cal"]
            # afstelling per knoppenprofiel: bestaand profiel houdt wat de server heeft; een nieuw profiel (kopie) mag
            # zijn afstelling meesturen (alleen de sticks uit cal_set)
            old_cal = {p.get("id"): p.get("cal") for p in old_cfg.get("pad_profiles") or [] if isinstance(p, dict)}
            for prof in body.get("pad_profiles") or []:
                if not isinstance(prof, dict):
                    continue
                cset = prof.pop("cal_set", None)
                if prof.get("id") in old_cal:
                    if isinstance(old_cal[prof["id"]], dict):
                        prof["cal"] = old_cal[prof["id"]]
                    else:
                        prof.pop("cal", None)
                elif isinstance(prof.get("cal"), dict):
                    full = norm_pad_cal(prof["cal"])
                    prof["cal"] = {k: full[k] for k in PAD_CAL_DEFAULT if isinstance(cset, dict) and cset.get(k)}
            # persoonlijke instellingen per profiel: alleen via /api/profile/prefs (verouderd scherm wist niets);
            # een nieuw profiel mag zijn beginwaarden meesturen
            body.pop("pad_std_prefs", None)
            if isinstance(old_cfg.get("pad_std_prefs"), dict):
                body["pad_std_prefs"] = old_cfg["pad_std_prefs"]
            old_prefs = {p.get("id"): p.get("prefs") for p in old_cfg.get("pad_profiles") or [] if isinstance(p, dict)}
            for prof in body.get("pad_profiles") or []:
                if not isinstance(prof, dict):
                    continue
                if prof.get("id") in old_prefs:
                    if isinstance(old_prefs[prof["id"]], dict):
                        prof["prefs"] = old_prefs[prof["id"]]
                    else:
                        prof.pop("prefs", None)
                elif "prefs" in prof:
                    prof["prefs"] = norm_prefs(prof["prefs"])
                if prof.get("color") not in PROFILE_COLORS:
                    prof.pop("color", None)
            if body.get("pad_std_color") not in PROFILE_COLORS:
                body.pop("pad_std_color", None)
            existing = {c["id"]: c for c in old_cfg.get("cameras", [])}
            for cam in body["cameras"]:
                cam.pop("thumbs", None)
                # 🔑 wachtwoord: leeg of niet meegestuurd = het opgeslagen houden; zonder gebruikersnaam = geen wachtwoord
                cam.pop("password_set", None)
                if not str(cam.get("password") or ""):
                    cam["password"] = existing.get(cam.get("id"), {}).get("password", "")
                if not str(cam.get("user") or "").strip():
                    cam["password"] = ""
                # uitgelezen posities/beeld alleen via de back-uptaken wijzigen, nooit via een (mogelijk verouderd) scherm
                for key in ("saved_positions", "saved_image", "preset_capacity", "track_learned", "cam_info"):
                    cam.pop(key, None)
                    if key in existing.get(cam.get("id"), {}):
                        cam[key] = existing[cam["id"]][key]
                # volgkader: via /api/track/frame; een scherm dat hem niet meestuurt wist hem niet
                for key in ("track_frame", "track_limits", "track_tune"):
                    if key not in cam and key in existing.get(cam.get("id"), {}):
                        cam[key] = existing[cam["id"]][key]
            save_config(body)
            broadcast({"type": "config"})
            if (body.get("youtube") or {}).get("channel", "") != old_yt:
                YT.refresh()
            return self._send(200, {"ok": True})

        if u.path == "/api/workspaces":
            try:
                return self._send(200, ws_action(body))
            except ValueError as e:
                return self._send(400, {"error": str(e)})

        if u.path == "/api/quit":
            # 🧑 app afsluiten vanuit het menu (de losse Mac-app heeft geen venster om te sluiten)
            self._send(200, {"ok": True})
            threading.Timer(0.3, shutdown).start()   # na het antwoord; volgen/beweging stoppen, OSD-menu dicht
            return None

        if u.path == "/api/update/check":
            return self._send(200, UPD.check())
        if u.path == "/api/update/install":
            if JOB.get("running"):
                return self._send(409, {"error": "Er loopt nog een taak (back-up/laden/test); probeer het daarna."})
            if UPD.snapshot().get("available"):
                try:
                    autobackup("voor update")      # 🧑 altijd eerst een back-up
                except Exception as e:  # noqa: BLE001
                    print(f"Back-up vóór update mislukt: {e}")
            try:
                UPD.install()
            except RuntimeError as e:
                return self._send(400, {"error": str(e)})
            return self._send(200, {"ok": True})
        if u.path == "/api/practice":
            try:
                practice_start() if body.get("on") else practice_stop()
                return self._send(200, {"ok": True, **ws_public()})
            except ValueError as e:
                return self._send(409, {"ok": False, "error": str(e)})
        if u.path == "/api/log/clear":
            return self._send(200, {"ok": True})          # wissen zelf gebeurt in do_POST (daarna één regel "gewist")
        if u.path == "/api/youtube/check":
            YT.refresh()
            return self._send(200, {"ok": True})
        if u.path == "/api/preset/undo":
            try:
                undo_preset(find_camera(body.get("cam")), clamp(body.get("n"), 0, 254))
                return self._send(200, {"ok": True})
            except KeyError as e:
                return self._send(404, {"ok": False, "error": e.args[0]})
            except Exception as e:  # noqa: BLE001
                return self._send(400, {"ok": False, "error": str(e)})
        if u.path == "/api/camtest":
            try:
                return self._send(200, {"ok": True, **camtest(body)})
            except Exception as e:  # noqa: BLE001
                return self._send(400, {"ok": False, "error": str(e)})
        if u.path == "/api/scan":
            return self._send(200, {"ok": True, **scan_network()})
        if u.path == "/api/midi/config":
            with LOCK:
                cfg = json.load(open(CONFIG_PATH, encoding="utf-8"))
                old_midi = cfg.get("midi") or {}
                cfg["midi"] = _midi.norm_cfg({**old_midi, **body})
                _write(cfg)
            MIDI.config_changed(old_midi, cfg["midi"])
            broadcast({"type": "config"})
            return self._send(200, {"ok": True, "config": cfg["midi"]})
        if u.path == "/api/liederen/config":
            with LOCK:
                cfg = json.load(open(CONFIG_PATH, encoding="utf-8"))
                old = _liederen.norm_cfg(cfg.get("liederen"))
                new = {k: {**old[k], **(body.get(k) if isinstance(body.get(k), dict) else {})} for k in old}
                bvd = body.get("voordienst") if isinstance(body.get("voordienst"), dict) else {}
                # 🔑 token alleen bij een nieuwe waarde (de UI krijgt hem nooit terug), of wissen
                new["voordienst"]["token"] = (bvd.get("token") or ("" if bvd.get("token_clear") else old["voordienst"]["token"]))
                cfg["liederen"] = _liederen.norm_cfg(new)
                _write(cfg)
            LD.refresh()
            broadcast({"type": "config"})
            return self._send(200, {"ok": True, "config": _liederen.public_cfg(cfg["liederen"])})
        if u.path == "/api/liederen/check":
            return self._send(200, {"ok": True, **LD.check_now()})
        if u.path == "/api/telemetrie/config":
            try:
                return self._send(200, {"ok": True, **TEL.set_cfg(body)})
            except ValueError as e:
                return self._send(400, {"error": str(e)})
        if u.path == "/api/melding":
            try:
                return self._send(200, {"ok": True, "nummer": TEL.report(report_body(body))})
            except ValueError as e:
                return self._send(400, {"error": str(e)})
        if u.path == "/api/meldingen/verwijder":  # 🧑 alleen uit de eigen lijst; bij de makers blijven ze staan
            nrs = body.get("nummers")
            if not isinstance(nrs, list) or not nrs:
                return self._send(400, {"error": "Geen meldingen gekozen"})
            gone = TEL.reports_delete([str(n) for n in nrs][:REPORTS_DEL_MAX])
            return self._send(200, {"ok": True, "verwijderd": len(gone), **TEL.reports_public()})
        if u.path == "/api/meldingen/vernieuwen":  # bij het openen van Mijn meldingen (niet gelogd)
            return self._send(200, {"ok": True, **TEL.refresh_reports()})
        if u.path == "/api/meldingen/gezien":     # niet gelogd (zie describe_request)
            nrs = body.get("nummers")
            upd = body.get("update")
            return self._send(200, {"ok": True, **TEL.reports_seen(
                [str(n) for n in nrs] if isinstance(nrs, list) else ([] if isinstance(upd, list) else None),
                [str(n) for n in upd] if isinstance(upd, list) else None)})

        if u.path == "/api/midi/fake_press" and _midi.FAKE:   # alleen met PTZ_MIDI_FAKE (tests)
            if "fader" in body:
                _midi.FAKE.fader(clamp(body.get("fader"), 0, 127))
            else:
                _midi.FAKE.press("B" if body.get("bus") == "B" else "A", clamp(body.get("n", 1), 1, 4))
            return self._send(200, {"ok": True})
        if u.path == "/api/midi/record":
            MIDI.set_recording(bool(body.get("on")))
            return self._send(200, {"ok": True})

        if u.path == "/api/backup/restore":
            try:
                return self._send(200, {"ok": True, **restore_any(body)})
            except Exception as e:  # noqa: BLE001
                return self._send(400, {"ok": False, "error": str(e)})

        if u.path in ("/api/backup/capture", "/api/backup/apply", "/api/presets/load", "/api/presets/captest"):
            try:
                kind = {"load": "load", "captest": "captest", "capture": "capture", "apply": "apply"}[u.path.rsplit("/", 1)[1]]
                start_job(kind, body.get("cams") or [],
                          {"positions": bool(body.get("positions")), "image": bool(body.get("image")),
                           "presets": body.get("presets", "used"), "upto": body.get("upto"),
                           "thumbs": body.get("thumbs", True)})
                return self._send(200, {"ok": True})
            except Exception as e:  # noqa: BLE001
                return self._send(409, {"ok": False, "error": str(e)})

        if u.path == "/api/backup/forget":
            with LOCK:
                cfg = json.load(open(CONFIG_PATH, encoding="utf-8"))
                for cam in cfg.get("cameras", []):
                    if cam["id"] == body.get("cam"):
                        cam.pop("saved_positions", None)
                        cam.pop("saved_image", None)
                _write(cfg)
            broadcast({"type": "config"})
            return self._send(200, {"ok": True})

        if u.path == "/api/track":
            try:
                cam = find_camera(body.get("cam"))
                on = body.get("on")
                if on == "toggle":
                    on = not (cam["id"] in TRACKERS or cam["id"] in FOLLOW_TIMERS)
                start_tracking(cam) if on else stop_tracking(cam["id"])
                return self._send(200, {"ok": True, "on": bool(on)})
            except KeyError as e:
                return self._send(404, {"ok": False, "error": e.args[0]})
            except Exception as e:  # noqa: BLE001
                return self._send(400, {"ok": False, "error": str(e)})

        if u.path in ("/api/track/look", "/api/track/pick", "/api/track/frame", "/api/track/limit", "/api/track/tune",
                      "/api/track/copy", "/api/track/learned"):
            try:
                cam = find_camera(body.get("cam"))
                if u.path == "/api/track/copy":
                    return self._send(200, copy_track(cam["id"], body.get("to"), bool(body.get("frame", True)),
                                                      bool(body.get("tune", True))))
                if u.path == "/api/track/look":
                    return self._send(200, track_look(cam))
                if u.path == "/api/track/pick":
                    return self._send(200, track_pick(cam, body.get("i"), bool(body.get("auto"))))
                if u.path == "/api/track/limit":
                    return self._send(200, set_track_limit(cam, body.get("side")))
                if u.path == "/api/track/learned":
                    return self._send(200, reset_learned(cam["id"]))
                if u.path == "/api/track/tune":
                    return self._send(200, {"ok": True, "tune": set_track_tune(cam["id"], body.get("tune"),
                                                                               bool(body.get("reset")))})
                return self._send(200, {"ok": True, "frame": set_track_frame(cam["id"], body.get("frame"))})
            except KeyError as e:
                return self._send(404, {"ok": False, "error": e.args[0]})
            except Exception as e:  # noqa: BLE001
                return self._send(400, {"ok": False, "error": str(e)})

        if u.path == "/api/pad/cal":       # 🧑 sticks afstellen (alle schermen, per workspace)
            try:
                return self._send(200, {"ok": True, "cal": set_pad_cal(body.get("cal"), bool(body.get("reset")), body.get("profile"))})
            except Exception as e:  # noqa: BLE001
                return self._send(400, {"ok": False, "error": str(e)})

        if u.path == "/api/profile/prefs":   # 🧑 persoonlijke instellingen van een gebruikersprofiel
            try:
                prof = body.get("profile") or "standaard"
                prefs = set_profile_prefs(prof, body.get("prefs"))
                c = load_config()
                name = c.get("pad_std_name") or "Standaard" if prof == "standaard" else \
                    next((p.get("name") for p in c.get("pad_profiles") or [] if isinstance(p, dict) and p.get("id") == prof), prof)
                return self._send(200, {"ok": True, "prefs": prefs, "name": name})
            except Exception as e:  # noqa: BLE001
                return self._send(400, {"ok": False, "error": str(e)})

        if u.path == "/api/thumb":
            try:
                cam = find_camera(body.get("cam"))
            except KeyError as e:
                return self._send(404, {"ok": False, "error": e.args[0]})
            n = clamp(body.get("n"), 0, 254)
            if body.get("delete"):
                try:
                    os.remove(thumb_path(cam, n))
                except OSError:
                    pass
                broadcast({"type": "thumb", "cam": cam["id"], "n": n})
                return self._send(200, {"ok": True})
            err = snapshot_thumb(cam, n)
            return self._send(502 if err else 200, {"ok": not err, "error": ("Thumbnail mislukt: " + err) if err else None})

        if u.path == "/api/select":
            try:
                cam = find_camera(body.get("cam"))
            except KeyError as e:
                return self._send(404, {"ok": False, "error": e.args[0]})
            broadcast({"type": "select", "cam": cam["id"], "origin": body.get("origin")})
            return self._send(200, {"ok": True})

        if u.path == "/api/cmd":
            try:
                cam = find_camera(body.get("cam"))
                args = body.get("args") or {}
                info = {}
                res = do_action(cam, body.get("action"), args, info)
                return self._send(200, {"ok": True, "response": res, **info})
            except KeyError as e:
                return self._send(404, {"ok": False, "error": e.args[0]})
            except (urllib.error.URLError, OSError) as e:
                return self._send(502, {"ok": False, "error": f"Camera niet bereikbaar: {e}"})
            except Exception as e:  # noqa: BLE001
                return self._send(400, {"ok": False, "error": str(e)})

        self._send(404, {"error": "niet gevonden"})


def local_ip():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def _melding(tekst):
    """Foutmelding tonen, ook als de losse app geen consolevenster heeft."""
    print(tekst)
    if FROZEN and sys.platform == "win32":
        try:
            import ctypes  # noqa: PLC0415
            ctypes.windll.user32.MessageBoxW(None, tekst, "PTZ Control", 0x30)
        except Exception:  # noqa: BLE001
            pass
    elif FROZEN and sys.platform == "darwin":
        try:
            import subprocess  # noqa: PLC0415
            subprocess.run(["osascript", "-e", f'display alert "PTZ Control" message {json.dumps(tekst)}'], timeout=60)
        except Exception:  # noqa: BLE001
            pass


def _log_naar_bestand():
    """Losse app zonder console: uitvoer naar ptz_control.log in de instellingenmap."""
    if FROZEN and (sys.stdout is None or sys.stderr is None or not sys.stdout.isatty()):
        try:
            f = open(os.path.join(DATA_DIR, "ptz_control.log"), "a", buffering=1, encoding="utf-8")  # noqa: SIM115
            f.write(f"\n--- start {datetime.datetime.now():%Y-%m-%d %H:%M:%S} ---\n")
            sys.stdout = sys.stderr = f
        except OSError:
            pass


def _app_browser():
    """Pad naar Chrome/Edge/Chromium/Brave (die kennen --app), of None."""
    import shutil  # noqa: PLC0415
    kand = []
    if sys.platform == "darwin":
        for naam, exe in (("Google Chrome", "Google Chrome"), ("Microsoft Edge", "Microsoft Edge"),
                          ("Chromium", "Chromium"), ("Brave Browser", "Brave Browser")):
            for root in ("/Applications", os.path.expanduser("~/Applications")):
                kand.append(os.path.join(root, naam + ".app", "Contents", "MacOS", exe))
    elif sys.platform == "win32":
        roots = [os.environ.get(k) for k in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
        for root in filter(None, roots):
            kand += [os.path.join(root, "Google", "Chrome", "Application", "chrome.exe"),
                     os.path.join(root, "Microsoft", "Edge", "Application", "msedge.exe"),
                     os.path.join(root, "BraveSoftware", "Brave-Browser", "Application", "brave.exe")]
    else:
        for naam in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser",
                     "microsoft-edge", "brave-browser"):
            w = shutil.which(naam)
            if w:
                kand.append(w)
    return next((k for k in kand if os.path.isfile(k)), None)


def open_bediening(url):
    """Bediening openen als eigen app-venster (Chrome/Edge --app: geen adresbalk of tabbladen).

    Terugval: gewoon tabblad in de standaardbrowser. PTZ_BROWSER=tab forceert het tabblad."""
    exe = None if os.environ.get("PTZ_BROWSER", "").lower() == "tab" else _app_browser()
    if exe:
        try:
            import subprocess  # noqa: PLC0415
            kw = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "stdin": subprocess.DEVNULL}
            if sys.platform == "win32":
                kw["creationflags"] = 0x00000008 | 0x00000200   # DETACHED_PROCESS | NEW_PROCESS_GROUP
            else:
                kw["start_new_session"] = True
            subprocess.Popen([exe, f"--app={url.rstrip('/')}/?app"], **kw)  # noqa: S603  # ?app: na Afsluiten sluit de pagina het venster
            return
        except OSError:
            pass
    import webbrowser  # noqa: PLC0415
    webbrowser.open(url)


def _win_install_wanted(args):
    """Losse app op Windows die niet vanaf de vaste plek draait (bv. uit Downloads): moeten we aanbieden om hem te
    installeren? Niet bij draagbaar gebruik (cameras.json naast de .exe), niet na een eerder 'nee', niet na een
    update (dan draait hij al waar hij hoort), niet bij --no-open of PTZ_DATA (script/test) en niet met PTZ_INSTALL=0."""
    if not (FROZEN and sys.platform == "win32") or args.wacht_poort:
        return False
    # Alleen bij een gewone dubbelklik: gestart door een script/test (--no-open, eigen PTZ_DATA) = nooit een
    # venster dat op antwoord wacht (de rooktest in de bouw bleef daarop hangen).
    if args.no_open or os.environ.get("PTZ_DATA"):
        return False
    if os.environ.get("PTZ_INSTALL", "").lower() in ("0", "uit", "off", "no"):
        return False
    exe = os.path.abspath(sys.executable)
    if _wininstall.is_installed(exe) or os.path.isfile(os.path.join(os.path.dirname(exe), "cameras.json")):
        return False
    return not os.path.exists(os.path.join(DATA_DIR, "installeren-nee"))


def win_install(ask=True):
    """🧑 Losse app naar %LOCALAPPDATA%\\Programs\\PTZ Control kopiëren, snelkoppelingen maken en de geïnstalleerde
    versie starten. Geeft True als die gestart is (dan moet dit proces stoppen). Bij 'nee' wordt dat onthouden;
    installeren kan later via het icoon in het systeemvak."""
    exe = os.path.abspath(sys.executable)
    target = _wininstall.target_exe()
    if ask and not _wininstall.ask_yes_no(
            "PTZ Control installeren op deze computer?\n\n"
            f"De app komt in {_wininstall.install_dir()}, met een snelkoppeling in het Startmenu en op het "
            "bureaublad. Daar kan hij zichzelf bijwerken. Je instellingen blijven waar ze zijn.\n\n"
            "Nee = vanaf hier draaien (later alsnog via het icoon in het systeemvak)."):
        try:
            with open(os.path.join(DATA_DIR, "installeren-nee"), "w", encoding="utf-8") as f:
                f.write(exe + "\n")
        except OSError:
            pass
        return False
    try:
        _wininstall.swap_exe(exe, target)
    except RuntimeError as e:
        _melding(f"Installeren mislukt: {e}. PTZ Control draait vanaf de huidige plek.")
        return False
    _wininstall.make_shortcuts(target)
    _wininstall.start_exe(target, [a for a in sys.argv[1:] if a != "--wacht-poort"] + ["--wacht-poort"])
    print(f"Geïnstalleerd in {target}; die versie wordt gestart.")
    _wininstall.info(f"PTZ Control is geïnstalleerd in {_wininstall.install_dir()}.\n\n"
                     "Start hem voortaan via het Startmenu of het bureaublad. Het gedownloade bestand "
                     f"({os.path.basename(exe)}) mag je weggooien.")
    return True


def _tray(url, lan_url):
    """Icoon in de menubalk (Mac) / het systeemvak (Windows): openen, map, afsluiten. Blokkeert.

    Geeft False terug als pystray/Pillow ontbreekt; dan draait de server gewoon zonder icoon."""
    try:
        import pystray  # noqa: PLC0415
        from PIL import Image  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        return False
    import webbrowser  # noqa: PLC0415

    def open_map():
        import subprocess  # noqa: PLC0415
        if sys.platform == "win32":
            os.startfile(DATA_DIR)  # noqa: S606
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", DATA_DIR])

    def stoppen(icon, _item=None):
        syslog("PTZ Control afgesloten (via het icoon)")
        shutdown()

    img = Image.open(os.path.join(RES_DIR, "icon.png"))
    def installeren(icon, _item=None):
        if win_install(ask=False):   # geïnstalleerde versie wacht op de poort; dit proces stopt
            TEL.clean_exit()
            icon.stop()
            os._exit(0)

    items = [
        pystray.MenuItem("Bediening openen", lambda *_: open_bediening(url), default=True),
        pystray.MenuItem(f"Andere schermen: {lan_url}", lambda *_: webbrowser.open(lan_url)),
        pystray.MenuItem("Map met instellingen openen", lambda *_: open_map()),
    ]
    if sys.platform == "win32" and not _wininstall.is_installed(os.path.abspath(sys.executable)):
        items.append(pystray.MenuItem("Installeren op deze computer…", installeren))
    items += [pystray.Menu.SEPARATOR, pystray.MenuItem("PTZ Control afsluiten", stoppen)]
    global TRAY
    TRAY = pystray.Icon("PTZ Control", img, "PTZ Control", pystray.Menu(*items))
    TRAY.run()
    return True


# 🧑 Netjes afsluiten (15 nov 2026): menu Afsluiten, systeemvak-icoon, Ctrl+C, Terminal-/consolevenster sluiten.
# Alle threads zijn daemon en de nep-camera's van de oefenstand draaien in dit proces, dus os._exit stopt alles;
# vooraf wel de camera's stilzetten (volgen stuurt doorlopende pan-commando's) en het OSD-menu sluiten.
SHUTTING = threading.Event()
TRAY = None
_CONSOLE_HANDLER = None


def shutdown(code=0):
    if SHUTTING.is_set():
        return
    SHUTTING.set()

    def opruimen():
        for cid in list(TRACKERS) + list(FOLLOW_TIMERS):
            try:
                stop_tracking(cid, halt=True, quiet=True)   # tracker stuurt zelf nog ptzstop
            except Exception:  # noqa: BLE001
                pass
        for cid, what in list(HAND_MOVING):
            cam = find_camera(cid)
            if not cam:
                continue
            try:
                if what == "move":
                    run_command(cam, "stop", {})
                else:
                    run_command(cam, what, {"dir": "stop"})
            except Exception:  # noqa: BLE001
                pass
        osd_close_all()
        ACTLOG.flush()
        TEL.clean_exit()

    t = threading.Thread(target=opruimen, daemon=True, name="afsluiten")
    t.start()
    t.join(6)   # camera niet bereikbaar: niet eindeloos wachten
    if TRAY is not None:
        try:
            TRAY.stop()   # anders blijft op Windows een spookicoon in het systeemvak staan
        except Exception:  # noqa: BLE001
            pass
    os._exit(code)


def _signalen():
    """SIGTERM (kill, uitloggen), SIGHUP (Terminal-venster op de Mac dicht) en SIGBREAK (consolevenster op Windows
    dicht of Ctrl+Break) → netjes afsluiten. Ctrl+C komt als KeyboardInterrupt in main()."""
    import signal  # noqa: PLC0415

    waarom = {"SIGTERM": "gestopt door het systeem", "SIGHUP": "venster gesloten", "SIGBREAK": "venster gesloten"}

    def handler(signum, _frame):
        naam = signal.Signals(signum).name
        print(f"\nAfsluiten ({naam})…")
        syslog(f"PTZ Control afgesloten ({waarom.get(naam, naam)})")
        shutdown()
    for name in ("SIGTERM", "SIGHUP", "SIGBREAK"):
        sig = getattr(signal, name, None)
        if sig is not None:
            try:
                signal.signal(sig, handler)
            except (ValueError, OSError):
                pass
    if sys.platform == "win32":
        # consolevenster dicht (X), uitloggen, Windows afsluiten: komt niet als signaal binnen. Windows geeft ~5 s.
        try:
            import ctypes  # noqa: PLC0415
            proto = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_uint)

            def console(evt):
                if evt in (2, 5, 6):   # CTRL_CLOSE_EVENT, CTRL_LOGOFF_EVENT, CTRL_SHUTDOWN_EVENT
                    syslog("PTZ Control afgesloten (venster gesloten of Windows sluit af)")
                    shutdown()
                return False           # Ctrl+C/Ctrl+Break: gewone afhandeling
            global _CONSOLE_HANDLER
            _CONSOLE_HANDLER = proto(console)   # verwijzing bewaren, anders ruimt Python hem op
            ctypes.windll.kernel32.SetConsoleCtrlHandler(_CONSOLE_HANDLER, True)
        except Exception:  # noqa: BLE001
            pass


class PTZServer(ThreadingHTTPServer):
    """Op Windows laat SO_REUSEADDR een tweede programma op dezelfde poort binden (dan merken we niet dat hij bezet
    is): daar exclusief binden. Op Mac/Linux blijft SO_REUSEADDR (snel herstarten na een update)."""

    def handle_error(self, request, client_address):
        TEL.crash(*sys.exc_info(), where="http")   # 🧑 statistiek: fout in een verzoek (soort + plek, geen tekst)
        super().handle_error(request, client_address)
    if sys.platform == "win32":
        allow_reuse_address = False

        def server_bind(self):
            try:
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            except (AttributeError, OSError):
                pass
            super().server_bind()


PORT_TRIES = 20   # 🧑 poort bezet door een ander programma: de volgende vrije poort nemen (8080 → 8081 … 8099)


def _is_ptz(port):
    """Draait PTZ Control op deze poort? (herkend aan de Server-kop, niet alleen 'er antwoordt iets')"""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=2) as r:
            return r.headers.get("Server", "").startswith("PTZControl")
    except Exception:  # noqa: BLE001
        return False


def _kies_poort(bind, port):
    """(server, poort, draait_al): de eerste poort vanaf `port` die vrij is, tenzij PTZ Control daar al draait."""
    for p in range(port, port + PORT_TRIES):
        try:
            return PTZServer((bind, p), Handler), p, False
        except OSError:
            if _is_ptz(p):
                return None, p, True
    return None, port, False


def _poort_gewijzigd(wanted, port):
    """Andere poort gekozen: melden (log, console, melding zonder te wachten) en onthouden voor een herstart na een update."""
    tekst = (f"Poort {wanted} is bezet door een ander programma. PTZ Control draait nu op poort {port}: "
             f"http://{local_ip()}:{port}")
    STATE["port_moved"] = {"wanted": wanted, "port": port}
    syslog(tekst)
    # herstart na een update (os.execv / wininstall) gebruikt sys.argv: dan dezelfde poort houden
    if "--port" in sys.argv:
        i = sys.argv.index("--port")
        sys.argv[i + 1:i + 2] = [str(port)]
    else:
        sys.argv += ["--port", str(port)]
    threading.Thread(target=_melding, args=(tekst,), daemon=True, name="poortmelding").start()


def main():
    ap = argparse.ArgumentParser(description="Webbediening voor PTZOptics-camera's")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--bind", default="0.0.0.0")
    ap.add_argument("--open", action="store_true", help="open de bediening in de standaardbrowser")
    ap.add_argument("--no-open", action="store_true", help="losse app: browser níet openen")
    ap.add_argument("--tab", action="store_true", help="bediening in een gewoon browsertabblad openen i.p.v. een app-venster")
    ap.add_argument("--no-tray", action="store_true", help="losse app: geen icoon in menubalk/systeemvak")
    ap.add_argument("--workspace", help="starten in deze workspace (naam of id)")
    ap.add_argument("--wacht-poort", action="store_true",
                    help="intern (na bijwerken/installeren): eerst wachten tot de vorige versie de poort vrijgeeft")
    args = ap.parse_args()
    _log_naar_bestand()
    if args.tab:
        os.environ["PTZ_BROWSER"] = "tab"
    if FROZEN and not args.no_open:
        args.open = True   # dubbelklik op de app = bediening openen
    srv = None
    if args.wacht_poort:   # vorige versie stopt net; poort is zo vrij (max. ~20 s)
        for _ in range(40):
            try:
                srv = PTZServer((args.bind, args.port), Handler)
                break
            except OSError:
                time.sleep(0.5)
    wanted = args.port
    if srv is None:
        srv, port, running = _kies_poort(args.bind, args.port)
        if running:   # PTZ Control draait al: alleen de bediening openen
            url = f"http://localhost:{port}"
            print(f"PTZ Control draait al op {url}")
            if args.open:
                open_bediening(url)
            return
        if srv is None:
            _melding(f"Poort {wanted} tot en met {wanted + PORT_TRIES - 1} zijn bezet door andere programma's. PTZ Control kan niet starten.")
            raise SystemExit(1)
        args.port = port
    url = f"http://localhost:{args.port}"
    if _win_install_wanted(args):
        srv.server_close()
        if win_install():
            return
        srv = PTZServer((args.bind, args.port), Handler)
    if args.workspace:
        want = args.workspace.strip().lower()
        w = next((w for w in WS["list"] if w["id"] == want or w["name"].lower() == want), None)
        if w:
            ws_select(w["id"])
        else:
            print(f"Workspace '{args.workspace}' bestaat niet; gestart in '{WS['active']}'.")
    load_config()
    lan_url = f"http://{local_ip()}:{args.port}"
    STATE["server"] = f"{local_ip()}:{args.port}"
    STATE["app"] = {"frozen": FROZEN, "data_dir": DATA_DIR}
    _ncam = len(load_config().get("cameras") or [])
    _cams = "1 camera" if _ncam == 1 else f"{_ncam} camera's"
    syslog(f"PTZ Control gestart (versie {UPD.snapshot().get('current') or 'onbekend'}, workspace {_ws_name(WS['active'])}, "
           f"{_cams}, map: {_data_kind()})")
    if args.port != wanted:
        _poort_gewijzigd(wanted, args.port)
    YT.start()
    UPD.start()
    MIDI.start()
    LD.start()
    TEL.start()
    threading.Thread(target=camstatus_loop, daemon=True, name="camstatus").start()
    if os.environ.get("PTZ_AUTOBK", "").lower() not in ("0", "uit", "off"):
        threading.Thread(target=autobackup_loop, daemon=True, name="autobackup").start()
    srv.daemon_threads = True
    _signalen()
    print(f"PTZ Control draait op {url}  en  {lan_url}")
    print(f"Instellingen en foto's: {DATA_DIR}  (workspace: {WS['active']}, {_cams})")
    print("Stoppen met Ctrl+C (of dit venster sluiten)")
    if args.open:
        threading.Timer(1.0, lambda: open_bediening(url)).start()
    if FROZEN and not args.no_tray:
        threading.Thread(target=srv.serve_forever, daemon=True, name="http").start()
        if _tray(url, lan_url):
            os._exit(0)
        threading.Event().wait()   # geen icoon mogelijk: blijven draaien (afsluiten via het menu in de bediening)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nGestopt.")
        syslog("PTZ Control afgesloten (Ctrl+C)")
        shutdown()


if __name__ == "__main__":
    main()
