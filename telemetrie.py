"""🧑 Statistiek: anonieme gebruikscijfers en volgdata naar je **eigen** Cloudflare Worker (privé-repo `ptz-statistiek`).

🧑 Adres en token zijn **nooit** in te zien of in te vullen in de app (op verzoek, 11 dec 2026): de losse app uit een
release heeft ze ingebouwd (`statistiek.json`, door de bouw-workflow gemaakt uit de GitHub-secrets `PTZ_STAT_URL` /
`PTZ_STAT_TOKEN`), anders de omgevingsvariabelen `PTZ_STAT_URL` / `PTZ_STAT_TOKEN` (broncode, tests). Is er een adres,
dan staat de statistiek bij een nieuwe installatie standaard **aan**; de enige keuze in de app is uitzetten
(Instellingen ▸ Statistiek). Zonder adres doet dit niets.
Wat er gaat (alles met een willekeurig installatie-ID, nooit namen, IP-adressen van camera's, wachtwoorden,
presetnamen, beelden of gezichten):

* **Dagelijks seintje** (`/v1/ping`): versie, besturingssysteem, soort installatie, aantal camera's, minuten dat
  de app aanstond, minuten volgen, aantal opgeroepen presets, welke functies aan staan, en per camera het
  cameratype (`camera_modellen`: model, firmware, VISCA-fabrikant/model-ID/ROM; sinds 13 dec 2026, nooit de
  apparaatnaam, het serienummer of het adres).
* **Samenvatting per volgsessie** (`/v1/sessie`, `tracker.SessionStats`): hoe goed het volgen ging (buiten het
  kader, uit beeld, afwijking, richtingwissels, …) plus de afstelling en de gemeten draaisnelheid.
* **Stabiliteit** (in het dagelijkse seintje, sinds 11 dec 2026): fouten per soort uit het activiteitenlog
  (`fouten`: camera_weg, commando, volgen, mixer, liederen, taak, toegang, overig), fouten in de code (`crashes`:
  alleen het soort fout en de plek in de code, bijv. `KeyError` in `tracker.py:812 _pick`, **nooit** de
  foutmelding zelf: daar kan een IP-adres of naam in staan) en hoe vaak de app niet via *Afsluiten* stopte
  (`tellers.onverwacht_gestopt`; `tellers.computer_uit` als de computer sindsdien opnieuw is opgestart).
* **Melding** (`/v1/melding`, sinds 11 dec 2026): 🧑 alleen als iemand zelf in Hulp ▸ *Probleem melden* of
  *Idee voorstellen* op Versturen klikt (ook als de statistiek uit staat). Tekst, onderwerp en de bijlagen die
  aangevinkt waren (al geanonimiseerd door de server), met een meldingsnummer dat de app zelf maakt.
* **Meetlog** (`/v1/meetlog`): de nieuwe regels van `volgen.csv`, ingepakt (gzip), met de cameranaam vervangen
  door *Camera n*. Pas als er 2 minuten niet gevolgd wordt.

Alles komt eerst in de wachtrij `DATA_DIR/telemetrie/` (blijft staan bij geen internet of een herstart) en gaat
dan, oudste eerst, naar de Worker. Lukt versturen niet, dan probeert hij het later opnieuw; de app merkt er niets
van. Alleen stdlib.
"""
import glob
import gzip
import json
import os
import platform
import random
import re
import ssl
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import uuid

PING_EVERY = 24 * 3600      # s tussen twee dagelijkse seintjes
LOOP = 60                   # s tussen twee rondes (minuten tellen, wachtrij versturen)
IDLE_BEFORE_LOG = 120       # s zonder volgen voor het meetlog wordt verstuurd (niet midden in een dienst)
CHUNK_LINES = 100000        # regels meetlog per bestand
REPORT_MAX = 2 * 1024 * 1024    # een melding (met bijlagen) hooguit zo groot
QUEUE_MAX = 200 * 1024 * 1024   # wachtrij nooit groter dan dit (oudste eerst weg)
TIMEOUT = 30
RETRY = 300                 # s wachten na een mislukte verzending
STATUS_EVERY = int(os.environ.get("PTZ_MELDING_STATUS_S", 3600))   # 🧑 s tussen twee keer de status van eigen meldingen ophalen (elk uur)
STATUS_MIN = 60             # s: bij het openen van *Mijn meldingen* hooguit zo vaak extra ophalen
REPORTS_KEEP = 50           # zoveel eigen meldingen onthouden (alleen nummer, eerste regel tekst en de status)
REPORT_FINAL_DAYS = 60      # opgelost / n.v.t. langer dan dit geleden: niet meer opvragen
REPORT_STATUSES = ("nieuw", "bekeken", "gepland", "opgelost", "nvt")
URL_RE = re.compile(r"^https?://[A-Za-z0-9.\-]+(:\d+)?(/[A-Za-z0-9._~\-/]*)?$")
OFF = os.environ.get("PTZ_TELEMETRIE", "1") == "0"
BUILTIN_FILE = "statistiek.json"
CRASH_KEEP = 30             # verschillende code-fouten bewaren tot het volgende seintje
CRASH_SEND = 20             # hooguit zoveel in één seintje (de vaakst voorkomende)
# fouten van buitenaf (verbinding verbroken door de browser e.d.): geen fout in de code
CRASH_SKIP = ("KeyboardInterrupt", "SystemExit", "BrokenPipeError", "ConnectionResetError", "ConnectionAbortedError")
OWN_CODE = {"ptz_control.py", "tracker.py", "backup.py", "youtube.py", "updater.py", "wininstall.py", "midi.py",
            "roland_v1hd.py", "liederen.py", "actlog.py", "oefen.py", "telemetrie.py"}


def crash_sig(exc_type, tb, where=""):
    """Kenmerk van een fout in de code: soort + de laatste plekken in onze eigen bestanden. Bewust zonder de
    foutmelding (daar kan een IP-adres, cameranaam of pad in staan); bestandsnamen zonder map."""
    frames = []
    try:
        for fr in traceback.extract_tb(tb):
            base = os.path.basename(fr.filename or "")
            frames.append((base, fr.lineno, fr.name, base in OWN_CODE))
    except Exception:  # noqa: BLE001
        frames = []
    own = [f for f in frames if f[3]] or frames[-1:]
    plek = " < ".join(f"{b}:{n} {fn}" for b, n, fn, _ in reversed(own[-3:]))
    soort = getattr(exc_type, "__name__", str(exc_type))[:60]
    return {"soort": soort, "waar": (where or "")[:20], "plek": plek[:200]}


def _boot_time():
    """Wanneer de computer is opgestart (Unix-tijd), of None. ⚠️ Windows met *snel opstarten* telt een gewone
    uitschakeling niet als herstart; dan lijkt *computer uit* op *onverwacht gestopt*."""
    try:
        if sys.platform == "win32":
            import ctypes  # noqa: PLC0415
            k = ctypes.windll.kernel32
            k.GetTickCount64.restype = ctypes.c_ulonglong
            return time.time() - k.GetTickCount64() / 1000.0
        if sys.platform == "darwin":
            out = subprocess.run(["sysctl", "-n", "kern.boottime"], capture_output=True, text=True, timeout=3).stdout
            m = re.search(r"sec = (\d+)", out)
            return float(m.group(1)) if m else None
        with open("/proc/uptime", encoding="ascii") as f:
            return time.time() - float(f.read().split()[0])
    except Exception:  # noqa: BLE001
        return None
_MASK = b"ptz-control-statistiek"


def _unmask(v):
    """Token staat licht versleuteld in de app (niet als platte tekst te vinden met zoeken). Geen echte beveiliging:
    wie de app uit elkaar haalt kan het lezen; het token geeft alleen recht om statistiek te *sturen*."""
    import base64  # noqa: PLC0415
    raw = base64.b64decode(v)
    return bytes(b ^ _MASK[i % len(_MASK)] for i, b in enumerate(raw)).decode("utf-8")


def mask(token):
    import base64  # noqa: PLC0415
    raw = token.encode("utf-8")
    return base64.b64encode(bytes(b ^ _MASK[i % len(_MASK)] for i, b in enumerate(raw))).decode("ascii")


def load_builtin(res_dir):
    """Adres + token: omgevingsvariabelen PTZ_STAT_URL/PTZ_STAT_TOKEN, anders ingebouwd in een release
    (statistiek.json naast index.html in de app), of None."""
    eu, et = os.environ.get("PTZ_STAT_URL", "").strip(), os.environ.get("PTZ_STAT_TOKEN", "").strip()
    if eu and et:
        try:
            return {"url": norm_url(eu), "token": et}
        except ValueError:
            return None
    if not res_dir:
        return None
    try:
        with open(os.path.join(res_dir, BUILTIN_FILE), encoding="utf-8") as f:
            d = json.load(f)
        url, tok = norm_url(d.get("url")), _unmask(d.get("token") or "")
        return {"url": url, "token": tok} if url and tok else None
    except (OSError, ValueError, TypeError, UnicodeDecodeError):
        return None


def _ssl():
    ctx = ssl.create_default_context()
    try:
        import certifi  # noqa: PLC0415
        ctx.load_verify_locations(certifi.where())
    except Exception:  # noqa: BLE001
        pass
    return ctx


def norm_url(url):
    """https://… (of http:// voor tests op deze computer), zonder / aan het eind; '' = leeg. ValueError bij onzin."""
    url = str(url or "").strip().rstrip("/")
    if not url:
        return ""
    if not URL_RE.match(url):
        raise ValueError("Ongeldig adres: gebruik https://… (bijv. https://statistiek.jouwdomein.nl)")
    if url.startswith("http://") and not re.match(r"^http://(127\.0\.0\.1|localhost)(:\d+)?(/|$)", url):
        raise ValueError("Gebruik https:// (http alleen voor tests op deze computer)")
    return url


class Telemetry:
    def __init__(self, data_dir, version_fn, info_fn, busy_fn, cams_fn, meetlog_path, on_change=None, log=None,
                 builtin=None):
        """version_fn() → versie; info_fn() → dict met cijfers uit de config; busy_fn() → wordt er nu gevolgd;
        cams_fn() → cameranamen in volgorde (voor *Camera n*); log(msg, kind) → activiteitenlog."""
        self.path = os.path.join(data_dir, "telemetrie.json")
        self.qdir = os.path.join(data_dir, "telemetrie")
        self.version_fn, self.info_fn, self.busy_fn, self.cams_fn = version_fn, info_fn, busy_fn, cams_fn
        self.meetlog_path = meetlog_path
        self.on_change = on_change or (lambda st: None)
        self.log = log or (lambda msg, kind: None)
        self.builtin = builtin or None        # {"url", "token"} uit de release, of None
        self.first_default = False            # nieuwe installatie: standaard aan gezet (één logregel bij de start)
        self.lock = threading.RLock()
        self.flush_lock = threading.Lock()   # één verzending tegelijk (achtergrond en *Nu versturen*)
        self.wake = threading.Event()
        self.st = self._load()
        self.counts = {}             # sinds het laatste seintje (in het geheugen; bij opslaan in st)
        self.last_tick = time.monotonic()
        self.idle_since = time.monotonic()
        self.retry_at = 0.0
        self.error = ""
        self.sent_at = None

    # ---- opslag
    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                st = json.load(f)
        except (OSError, ValueError):
            st = {}
        if not isinstance(st, dict):
            st = {}
        for k in ("url", "token", "sessions", "meetlog"):
            st.pop(k, None)              # oude instellingen (adres/token waren eerst in te vullen): weg
        if "enabled" not in st and self.builtin and not OFF:
            # nieuwe installatie met een adres: standaard aan
            st.update({"enabled": True, "log_pos": {"offset": 0}})
            self.first_default = True
        st.setdefault("id", uuid.uuid4().hex)       # willekeurig, één keer verzonnen
        st.setdefault("enabled", False)
        st.setdefault("minutes", 0.0)
        st.setdefault("counts", {})
        st.setdefault("last_ping", 0)
        st.setdefault("log_pos", None)
        st.setdefault("sent", {"ping": 0, "sessie": 0, "meetlog": 0})
        st.setdefault("last_sent", None)
        st.setdefault("crashes", {})          # {kenmerk: {soort, waar, plek, n, versie}} tot het volgende seintje
        st.setdefault("run", None)            # {versie, beat}: draait nu; weg = netjes afgesloten
        st.setdefault("reports", {})          # 🧑 eigen meldingen: {nummer: {soort, tekst, t, status, opgelost_in, reactie, …}}
        st.setdefault("last_status", 0)
        st.setdefault("reports_all", False)   # 🧑 één keer alle meldingen van deze installatie opgehaald (ook van vóór v1.0.59)
        st.setdefault("reports_hidden", [])   # zelf uit de lijst gehaald: niet opnieuw toevoegen
        return st

    def _save(self):
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.st, f, indent=1)
            os.replace(tmp, self.path)
            try:
                os.chmod(self.path, 0o600)    # bevat het token
            except OSError:
                pass
        except OSError:
            pass

    # ---- instellingen
    def _url(self):
        return (self.builtin or {}).get("url") or ""

    def _token(self):
        return (self.builtin or {}).get("token") or ""

    def active(self):
        return not OFF and bool(self.st.get("enabled") and self._url() and self._token())

    def can_report(self):
        """Een melding kan altijd (ook met statistiek uit), zolang er een adres is."""
        return not OFF and bool(self._url() and self._token())

    def public(self):
        """Voor de UI (ook meekijkers): zonder het token."""
        with self.lock:
            # 🧑 geen adres of token naar de UI: alleen of het aan staat en of het kan
            return {"type": "telemetrie", "enabled": bool(self.st["enabled"]), "available": bool(self.builtin),
                    "off_env": OFF, "active": self.active(), "report": self.can_report()}

    def set_cfg(self, body):
        """Vanuit POST /api/telemetrie/config: alleen aan/uit (`enabled`)."""
        if "enabled" not in body:
            raise ValueError("Alleen aan/uit is in te stellen")
        with self.lock:
            st = self.st
            was = st["enabled"]
            st["enabled"] = bool(body.get("enabled"))
            if st["enabled"] and not was:
                # vanaf nu (en wat er al in het meetlog stond) versturen; meteen een seintje
                st["last_ping"] = 0
                if st.get("log_pos") is None:
                    st["log_pos"] = {"offset": 0}
            if not st["enabled"]:
                self._clear_queue()        # uit = niets meer versturen, ook niet wat nog klaarstond
                st["counts"], st["crashes"], st["minutes"], self.counts = {}, {}, 0.0, {}
            self.error = ""
            self.retry_at = 0.0
            self._save()
        self.wake.set()
        self._changed()
        return self.public()

    def _changed(self):
        try:
            self.on_change(self.public())
        except Exception:  # noqa: BLE001
            pass

    # ---- tellen (vanuit de server)
    def count(self, key, n=1):
        if not self.active():
            return               # uit: niets bijhouden
        with self.lock:
            self.counts[key] = self.counts.get(key, 0) + n

    def crash(self, exc_type, exc, tb, where=""):
        """Fout in de code (onverwachte uitzondering): meteen opslaan, het proces kan zo stoppen."""
        try:
            if getattr(exc_type, "__name__", "") in CRASH_SKIP or not self.active():
                return
            sig = crash_sig(exc_type, tb, where)
            key = "|".join((sig["soort"], sig["waar"], sig["plek"]))
            with self.lock:
                cr = self.st.setdefault("crashes", {})
                if key not in cr and len(cr) >= CRASH_KEEP:
                    return
                e = cr.setdefault(key, dict(sig, n=0, versie=str(self.version_fn() or "onbekend")[:40]))
                e["n"] += 1
                self._save()
        except Exception:  # noqa: BLE001
            pass                 # de statistiek mag nooit zelf voor een fout zorgen

    def _install_hooks(self):
        """Uitzonderingen die niemand opvangt (hoofdthread en andere threads) meetellen; daarna het oude gedrag."""
        old_sys, old_thr = sys.excepthook, threading.excepthook

        def sys_hook(t, e, tb):
            self.crash(t, e, tb, "hoofd")
            old_sys(t, e, tb)

        def thr_hook(args):
            name = getattr(args.thread, "name", "") or "thread"
            self.crash(args.exc_type, args.exc_value, args.exc_traceback, re.sub(r"[^A-Za-z_\-]", "", name)[:20])
            old_thr(args)
        sys.excepthook, threading.excepthook = sys_hook, thr_hook

    def _check_last_run(self):
        """Stopte de vorige keer niet netjes (geen *Afsluiten*)? Dan meetellen; bij een andere versie was het een
        update (die start de app zelf opnieuw)."""
        run = self.st.get("run")
        cur = str(self.version_fn() or "onbekend")
        if isinstance(run, dict) and run.get("versie") == cur:
            boot = _boot_time()
            key = "computer_uit" if boot and run.get("beat") and boot > float(run["beat"]) else "onverwacht_gestopt"
            self.count(key)
        self.st["run"] = {"versie": cur, "beat": int(time.time())}
        self._save()

    def clean_exit(self):
        """Netjes afgesloten (menu Afsluiten, icoon, Ctrl+C, venster dicht, herstart na een update)."""
        try:
            with self.lock:
                self._keep_counts()
                self.st["run"] = None
                self._save()
        except Exception:  # noqa: BLE001
            pass

    def _keep_counts(self):
        """Tellers uit het geheugen naar de opgeslagen stand (blijven zo bewaard na een herstart of crash)."""
        c = self.st.setdefault("counts", {})
        for k, v in self.counts.items():
            c[k] = c.get(k, 0) + v
        self.counts = {}

    def session(self, summary):
        """Samenvatting van één volgsessie in de wachtrij (alleen als statistiek en sessies aan staan)."""
        if not summary or not self.active():
            return
        body = dict(summary)
        body.update({"id": self.st["id"], "versie": self.version_fn() or "onbekend"})
        self._enqueue("sessie", json.dumps(body).encode())
        self.wake.set()

    # ---- meldingen (probleem / idee)
    def report(self, body):
        """Melding in de wachtrij en meteen proberen te versturen. `body` = {soort, tekst, …, bijlagen}; geeft
        het meldingsnummer terug (zelf gemaakt, dus ook zonder internet direct te tonen)."""
        if not self.can_report():
            raise ValueError("Melden kan niet in deze versie" if not OFF else "Melden staat uit op deze computer")
        nummer = "PTZ-" + "".join(random.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(6))
        data = dict(body, id=self.st["id"], nummer=nummer, versie=str(self.version_fn() or "onbekend"),
                    os={"Darwin": "macOS"}.get(platform.system(), platform.system()), t=int(time.time()))
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        if len(raw) > REPORT_MAX:
            raise ValueError("Melding te groot")
        with self.lock:
            self._enqueue("melding", raw)
            # 🧑 terugkoppeling: onthouden welke meldingen van deze computer komen (lokaal, korte tekst)
            first = (str(body.get("tekst") or "").strip().splitlines() or [""])[0]
            self.st["reports"][nummer] = {"soort": body.get("soort"), "tekst": first[:120], "t": data["t"],
                                          "status": "nieuw", "opgelost_in": None, "reactie": None, "bijgewerkt": None,
                                          "nieuw": False, "na_update": False}
            self._trim_reports()
            self._save()
        self.retry_at = 0.0
        self.wake.set()
        self._reports_changed()
        return nummer

    # ---- terugkoppeling op eigen meldingen
    def reports_public(self):
        """Voor de UI: eigen meldingen, nieuwste eerst, plus hoeveel er een nieuwe status hebben."""
        with self.lock:
            rows = [dict(v, nummer=k) for k, v in (self.st.get("reports") or {}).items()]
        rows.sort(key=lambda r: -(r.get("t") or 0))
        return {"type": "meldingen", "meldingen": rows, "nieuw": sum(1 for r in rows if r.get("nieuw")),
                "checked": self.st.get("last_status") or None}

    def _reports_changed(self):
        try:
            self.on_change(self.reports_public())
        except Exception:  # noqa: BLE001
            pass

    def reports_seen(self, nummers=None, update=None):
        """`nummers` = gezien in *Mijn meldingen* (None = alle); `update` = de melding *opgelost in deze versie*
        is getoond."""
        with self.lock:
            reps = self.st.setdefault("reports", {})
            for k in (reps if nummers is None else nummers):
                if k in reps:
                    reps[k]["nieuw"] = False
            for k in update or []:
                if k in reps:
                    reps[k]["na_update"] = True
            self._save()
        self._reports_changed()
        return self.reports_public()

    def _trim_reports(self):
        reps = self.st.setdefault("reports", {})
        if len(reps) > REPORTS_KEEP:
            for k in sorted(reps, key=lambda k: reps[k].get("t") or 0)[:-REPORTS_KEEP]:
                del reps[k]

    def reports_delete(self, nummers):
        """Uit de lijst *Mijn meldingen* halen (alleen op deze computer; bij de makers blijft de melding staan)."""
        with self.lock:
            reps = self.st.setdefault("reports", {})
            gone = [k for k in nummers if k in reps]
            for k in gone:
                del reps[k]
            self.st["reports_hidden"] = (list(self.st.get("reports_hidden") or []) + gone)[-200:]
            self._save()
        self._reports_changed()
        return gone

    def _to_check(self):
        grens = time.time() - REPORT_FINAL_DAYS * 86400
        return [k for k, v in (self.st.get("reports") or {}).items()
                if v.get("status") not in ("opgelost", "nvt") or (v.get("bijgewerkt") or v.get("t") or 0) > grens]

    def refresh_reports(self):
        """Vanuit *Mijn meldingen*: meteen ophalen, maar hooguit eens per minuut."""
        if time.time() - (self.st.get("last_status") or 0) >= STATUS_MIN:
            self.check_reports(force=True)
        return self.reports_public()

    def check_reports(self, force=False):
        """Status van eigen meldingen ophalen (elk uur). Alleen nummers van deze installatie; de Worker
        geeft alleen meldingen terug die met dezelfde id zijn verstuurd."""
        if not self.can_report():
            return False
        with self.lock:
            nrs = self._to_check()
            alle = not self.st.get("reports_all")
            if not (nrs or alle) or (not force and time.time() - (self.st.get("last_status") or 0) < STATUS_EVERY):
                return False
            if self._has_reports():
                return False          # eerst de melding zelf versturen
            req = {"id": self.st["id"], "nummers": nrs[:50]}
            if alle:
                req["alle"] = True    # ook meldingen die deze app niet kent (verstuurd met v1.0.58)
            body = json.dumps(req).encode()
        try:
            res = json.loads(self._post("/v1/melding/status", body, "application/json", raw=True) or b"{}")
        except urllib.error.HTTPError as e:
            if e.code == 404:          # oude Worker zonder terugkoppeling: morgen weer
                with self.lock:
                    self.st["last_status"] = int(time.time())
                    self._save()
            return False
        except (urllib.error.URLError, OSError, ValueError):
            return False
        changed = []
        with self.lock:
            reps = self.st.setdefault("reports", {})
            hidden = set(self.st.get("reports_hidden") or [])
            for m in res.get("meldingen") or []:
                nr = str(m.get("nummer") or "")
                if nr not in reps and res.get("alle") and m.get("soort") in ("probleem", "idee") \
                        and nr not in hidden and re.match(r"^PTZ-[A-Z0-9]{6}$", nr):
                    reps[nr] = {"soort": m["soort"], "tekst": str(m.get("tekst") or "")[:120], "t": int(m.get("t") or 0),
                                "status": "nieuw", "opgelost_in": None, "reactie": None, "bijgewerkt": None,
                                "nieuw": False, "na_update": False}
                r = reps.get(nr)
                if not r:
                    continue
                st = m.get("status") if m.get("status") in REPORT_STATUSES else "nieuw"
                new = {"status": st, "opgelost_in": (str(m["opgelost_in"])[:20] if m.get("opgelost_in") else None),
                       "reactie": (str(m["reactie"])[:1000] if m.get("reactie") else None)}
                if any(r.get(k) != v for k, v in new.items()):
                    r.update(new, bijgewerkt=m.get("bijgewerkt") or int(time.time()), nieuw=True)
                    changed.append((m["nummer"], r))
            self.st["last_status"] = int(time.time())
            if res.get("alle"):
                self.st["reports_all"] = True      # oude Worker kent `alle` niet: morgen opnieuw proberen
            self._trim_reports()
            self._save()
        for nr, r in changed:
            label = {"bekeken": "bekeken", "gepland": "gepland",
                     "opgelost": "opgelost" + (f" in {r['opgelost_in']}" if r.get("opgelost_in") else ""),
                     "nvt": "afgesloten", "nieuw": "weer open"}[r["status"]]
            self.log(f"{'Idee' if r.get('soort') == 'idee' else 'Melding'} {nr} is {label} door de makers"
                     + (" (met reactie)" if r.get("reactie") else ""), "systeem")
        self._reports_changed()
        return bool(changed)

    def _has_reports(self):
        return any("-melding-" in os.path.basename(p) for p in self._queue())

    # ---- wachtrij
    def _queue(self):
        return sorted(glob.glob(os.path.join(self.qdir, "*")))

    def _clear_queue(self):
        for p in self._queue():
            if "-melding-" in os.path.basename(p):
                continue          # zelf verstuurde melding: blijft, ook als de statistiek uit gaat
            try:
                os.remove(p)
            except OSError:
                pass

    def _enqueue(self, kind, data, meta=None):
        os.makedirs(self.qdir, exist_ok=True)
        name = "%d-%s-%s" % (int(time.time() * 1000), kind, uuid.uuid4().hex[:6])
        ext = ".csv.gz" if kind == "meetlog" else ".json"
        path = os.path.join(self.qdir, name + ext)
        with open(path + ".tmp", "wb") as f:
            f.write(data)
        if meta is not None:
            with open(os.path.join(self.qdir, name + ".meta"), "w", encoding="utf-8") as f:
                json.dump(meta, f)
        os.replace(path + ".tmp", path)
        self._trim()

    def _trim(self):
        files = [p for p in self._queue() if not p.endswith(".meta")]
        total = sum(os.path.getsize(p) for p in files if os.path.exists(p))
        while files and total > QUEUE_MAX:
            p = files.pop(0)
            try:
                total -= os.path.getsize(p)
                os.remove(p)
                meta = re.sub(r"\.(csv\.gz|json)$", ".meta", p)
                if os.path.exists(meta):
                    os.remove(meta)
            except OSError:
                pass

    # ---- versturen
    def _post(self, path, data, ctype, headers=None, raw=False):
        url = self._url() + path
        req = urllib.request.Request(url, data=data, method="POST", headers={
            "Content-Type": ctype, "Authorization": "Bearer " + self._token(),
            "User-Agent": "PTZControl/" + str(self.version_fn() or "onbekend"), **(headers or {})})
        ctx = _ssl() if url.startswith("https://") else None
        with urllib.request.urlopen(req, timeout=TIMEOUT, context=ctx) as r:
            out = r.read()
            return out if raw else r.status

    def flush(self):
        """Wachtrij versturen, oudste eerst; stopt bij de eerste fout (later opnieuw)."""
        if not self.active() and not (self.can_report() and self._has_reports()):
            return 0
        with self.flush_lock:
            return self._flush()

    def _flush(self):
        n = 0
        for p in self._queue():
            if p.endswith(".meta") or p.endswith(".tmp"):
                continue
            base = os.path.basename(p)
            kind = ("meetlog" if p.endswith(".csv.gz") else "ping" if "-ping-" in base
                    else "melding" if "-melding-" in base else "sessie")
            if kind != "melding" and not self.active():
                continue          # statistiek uit: alleen zelf verstuurde meldingen
            try:
                try:
                    with open(p, "rb") as f:
                        data = f.read()
                except FileNotFoundError:
                    continue          # net weggehaald (uitgezet of te veel in de wachtrij)
                if kind == "meetlog":
                    meta_p = p[:-len(".csv.gz")] + ".meta"
                    try:
                        meta = json.load(open(meta_p, encoding="utf-8"))
                    except (OSError, ValueError):
                        meta = {}
                    hdr = {"X-PTZ-Id": self.st["id"], "X-PTZ-Versie": str(self.version_fn() or "onbekend"),
                           "X-PTZ-Regels": str(meta.get("lines", 0)), "X-PTZ-Van": str(meta.get("from", "")),
                           "X-PTZ-Tot": str(meta.get("to", ""))}
                    self._post("/v1/meetlog", data, "application/gzip", hdr)
                    if os.path.exists(meta_p):
                        os.remove(meta_p)
                else:
                    self._post("/v1/" + kind, data, "application/json")
                os.remove(p)
                n += 1
                with self.lock:
                    self.st["sent"][kind] = self.st["sent"].get(kind, 0) + 1
                    self.st["last_sent"] = int(time.time())
            except urllib.error.HTTPError as e:
                msg = {401: "token klopt niet", 403: "token klopt niet", 404: "adres klopt niet (404)",
                       413: "bestand te groot", 429: "dagelijkse grens bereikt, morgen weer"}.get(e.code, f"HTTP {e.code}")
                if e.code in (400, 413):      # wordt nooit geaccepteerd: weggooien, anders blokkeert hij alles
                    try:
                        os.remove(p)
                    except OSError:
                        pass
                self._fail(msg)
                if e.code not in (400, 413):
                    break
            except (urllib.error.URLError, OSError, ValueError) as e:
                self._fail(f"niet bereikbaar ({getattr(e, 'reason', e)})")
                break
        else:
            if self.error:
                self.log("Statistiek: versturen werkt weer", "systeem")
            self.error = ""
        if n:
            self._save()
        self._changed()
        return n

    def _fail(self, msg):
        if msg != self.error:
            self.log(f"Statistiek: versturen mislukt: {msg}", "fout")
        self.error = msg
        self.retry_at = time.monotonic() + RETRY

    # ---- dagelijks seintje
    def _ping(self):
        with self.lock:
            self._keep_counts()
            counts = dict(self.st.get("counts") or {})
            fouten = {k[5:]: v for k, v in counts.items() if k.startswith("fout_")}
            counts = {k: (round(v, 1) if isinstance(v, float) else v) for k, v in counts.items()
                      if not k.startswith("fout_")}
            crashes = sorted((self.st.get("crashes") or {}).values(), key=lambda e: -e.get("n", 0))[:CRASH_SEND]
            body = {"id": self.st["id"], "versie": self.version_fn() or "onbekend",
                    "os": {"Darwin": "macOS"}.get(platform.system(), platform.system()),
                    "minuten": int(self.st.get("minutes") or 0), "tellers": counts,
                    "fouten": fouten, "crashes": crashes}
            try:
                body.update(self.info_fn() or {})
            except Exception:  # noqa: BLE001
                pass
            self.st["minutes"], self.st["counts"], self.st["crashes"] = 0.0, {}, {}
            self.st["last_ping"] = int(time.time())
            self._enqueue("ping", json.dumps(body).encode())
            self._save()

    # ---- meetlog
    def _anon(self, line, names):
        parts = line.rstrip("\r\n").split(";")
        if len(parts) > 2:
            nm = parts[2]
            parts[2] = f"Camera {names.index(nm) + 1}" if nm in names else "Camera ?"
        return ";".join(parts)

    def _cut_meetlog(self):
        """Nieuwe regels van volgen.csv (sinds de vorige keer) ingepakt in de wachtrij."""
        if not self.meetlog_path:
            return
        pos = self.st.get("log_pos") or {"offset": 0}
        cur = self.meetlog_path
        old = os.path.splitext(cur)[0] + ".1.csv"
        try:
            size = os.path.getsize(cur)
        except OSError:
            size = 0
        off = int(pos.get("offset") or 0)
        parts = []          # (pad, vanaf)
        if size < off or pos.get("head") and pos["head"] != self._head(cur):
            # doorgeschoven naar volgen.1.csv: daar de rest, dan het nieuwe bestand vanaf het begin
            if os.path.exists(old) and pos.get("head") == self._head(old):
                parts.append((old, off))
            parts.append((cur, 0))
        elif size > off:
            parts.append((cur, off))
        if not parts:
            return
        try:
            names = list(self.cams_fn() or [])
        except Exception:  # noqa: BLE001
            names = []
        header, rows, end = None, [], 0
        for p, start in parts:
            try:
                with open(p, "rb") as f:
                    head = f.readline()
                    begin = max(start, len(head))
                    f.seek(begin)
                    data = f.read()
            except OSError:
                continue
            data = data[:data.rfind(b"\n") + 1]     # halve regel (wordt nog geschreven): de volgende keer
            if p == cur:
                end = begin + len(data)
            h = head.decode("utf-8-sig", "replace").strip()
            if header is None:
                header = h
            elif h != header:
                self._emit(header, rows)    # ander formaat: apart bestand
                header, rows = h, []
            text = data.decode("utf-8", "replace")
            for ln in text.splitlines():
                if ln.strip():
                    rows.append(self._anon(ln, names))
                    if len(rows) >= CHUNK_LINES:
                        self._emit(header, rows)
                        rows = []
        self._emit(header, rows)
        # nieuwe positie: tot de laatste hele regel van het huidige bestand
        self.st["log_pos"] = {"offset": end, "head": self._head(cur)}
        self._save()

    @staticmethod
    def _head(path):
        """Eerste dataregel (tijd) als kenmerk van een bestand: zo zien we of het doorgeschoven is."""
        try:
            with open(path, "rb") as f:
                f.readline()
                ln = f.readline().decode("utf-8", "replace")
            return ln.split(";", 1)[0] if ln.strip() else None
        except OSError:
            return None

    def _emit(self, header, rows):
        if not header or not rows:
            return

        def t(ln):
            try:
                return float(ln.split(";", 1)[0].replace(",", "."))
            except ValueError:
                return None
        data = gzip.compress(("﻿" + header + "\n" + "\n".join(rows) + "\n").encode("utf-8"), 6)
        self._enqueue("meetlog", data, {"lines": len(rows), "from": t(rows[0]), "to": t(rows[-1])})

    # ---- lus
    def tick(self):
        now = time.monotonic()
        with self.lock:
            dt = min(now - self.last_tick, 2 * LOOP)
            self.last_tick = now
            if isinstance(self.st.get("run"), dict):
                self.st["run"]["beat"] = int(time.time())   # leeft nog (voor *onverwacht gestopt*)
            self._keep_counts()
            if not self.active():
                self._save()
                report = self.can_report() and self._has_reports()
            else:
                report = None
        if report is not None:
            if report and now >= self.retry_at:
                self.flush()
            self.check_reports()
            return
        with self.lock:
            self.st["minutes"] = float(self.st.get("minutes") or 0) + dt / 60.0
            busy = False
            try:
                busy = bool(self.busy_fn())
            except Exception:  # noqa: BLE001
                pass
            if busy:
                self.idle_since = now
                self.count("volg_minuten", dt / 60.0)
            if time.time() - (self.st.get("last_ping") or 0) >= PING_EVERY:
                self._ping()
            if not busy and now - self.idle_since >= IDLE_BEFORE_LOG:
                try:
                    self._cut_meetlog()
                except Exception as e:  # noqa: BLE001
                    self.error = f"meetlog lezen mislukt: {e}"
            self._save()
        if now >= self.retry_at:
            self.flush()
        self.check_reports()

    def send_now(self):
        """Seintje + meetlog (als er niet gevolgd wordt) + wachtrij meteen versturen (tests; niet in de UI)."""
        if not self.active():
            raise ValueError("Statistiek staat uit of het adres/token ontbreekt")
        with self.lock:
            self._ping()
            busy = False
            try:
                busy = bool(self.busy_fn())
            except Exception:  # noqa: BLE001
                pass
            if not busy:
                self._cut_meetlog()
        self.retry_at = 0.0
        n = self.flush()
        return {"sent": n, **self.public()}

    def _loop(self):
        while True:
            self.wake.wait(LOOP)
            self.wake.clear()
            try:
                self.tick()
            except Exception:  # noqa: BLE001
                pass

    def start(self):
        if not OFF:
            self._install_hooks()
            with self.lock:
                self._check_last_run()
            self.count("app_starts")
            with self.lock:
                self._keep_counts()
                self._save()
        if self.first_default:
            self.log("Statistiek staat aan: anonieme cijfers over gebruik en volgen (geen beelden, namen of "
                     "wachtwoorden). Uitzetten: Menu → Instellingen → Statistiek", "systeem")
            self._save()
        if not OFF:
            threading.Thread(target=self._loop, daemon=True, name="telemetrie").start()
