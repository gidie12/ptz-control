"""🧑 Statistiek: anonieme gebruikscijfers en volgdata naar je **eigen** Cloudflare Worker (map `telemetrie/`).

Staat standaard uit en stuurt niets zolang er geen adres en token zijn ingevuld (Instellingen ▸ Statistiek).
🧑 Uitzondering (op verzoek, 11 dec 2026): de **losse app** uit een release heeft een ingebouwd adres en token
(`statistiek.json`, door de bouw-workflow gemaakt uit de GitHub-secrets `PTZ_STAT_URL` / `PTZ_STAT_TOKEN`) en staat
dan bij een nieuwe installatie standaard **aan**. Het ingebouwde token komt nooit in de UI; uitzetten kan altijd.
Wat er gaat (alles met een willekeurig installatie-ID, nooit namen, IP-adressen van camera's, wachtwoorden,
presetnamen, beelden of gezichten):

* **Dagelijks seintje** (`/v1/ping`): versie, besturingssysteem, soort installatie, aantal camera's, minuten dat
  de app aanstond, minuten volgen, aantal opgeroepen presets, welke functies aan staan.
* **Samenvatting per volgsessie** (`/v1/sessie`, `tracker.SessionStats`): hoe goed het volgen ging (buiten het
  kader, uit beeld, afwijking, richtingwissels, …) plus de afstelling en de gemeten draaisnelheid.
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
import re
import ssl
import threading
import time
import urllib.error
import urllib.request
import uuid

PING_EVERY = 24 * 3600      # s tussen twee dagelijkse seintjes
LOOP = 60                   # s tussen twee rondes (minuten tellen, wachtrij versturen)
IDLE_BEFORE_LOG = 120       # s zonder volgen voor het meetlog wordt verstuurd (niet midden in een dienst)
CHUNK_LINES = 100000        # regels meetlog per bestand
QUEUE_MAX = 200 * 1024 * 1024   # wachtrij nooit groter dan dit (oudste eerst weg)
TIMEOUT = 30
RETRY = 300                 # s wachten na een mislukte verzending
URL_RE = re.compile(r"^https?://[A-Za-z0-9.\-]+(:\d+)?(/[A-Za-z0-9._~\-/]*)?$")
OFF = os.environ.get("PTZ_TELEMETRIE", "1") == "0"
BUILTIN_FILE = "statistiek.json"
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
    """Ingebouwd adres + token van een release (statistiek.json naast index.html in de app), of None."""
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
        if not st and self.builtin and not OFF:
            # nieuwe installatie van een release: standaard aan, met het ingebouwde adres en token
            st = {"enabled": True, "log_pos": {"offset": 0}}
            self.first_default = True
        st.setdefault("id", uuid.uuid4().hex)       # willekeurig, één keer verzonnen
        st.setdefault("enabled", False)
        st.setdefault("url", "")
        st.setdefault("token", "")
        st.setdefault("sessions", True)
        st.setdefault("meetlog", True)
        st.setdefault("minutes", 0.0)
        st.setdefault("counts", {})
        st.setdefault("last_ping", 0)
        st.setdefault("log_pos", None)
        st.setdefault("sent", {"ping": 0, "sessie": 0, "meetlog": 0})
        st.setdefault("last_sent", None)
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
        return self.st.get("url") or (self.builtin or {}).get("url") or ""

    def _token(self):
        """Eigen token gaat voor; anders het ingebouwde van de release (alleen als ook het ingebouwde adres geldt)."""
        if self.st.get("token"):
            return self.st["token"]
        b = self.builtin or {}
        return b.get("token", "") if not self.st.get("url") or self.st.get("url") == b.get("url") else ""

    def active(self):
        return not OFF and bool(self.st.get("enabled") and self._url() and self._token())

    def public(self):
        """Voor de UI (ook meekijkers): zonder het token."""
        with self.lock:
            return {"type": "telemetrie", "enabled": bool(self.st["enabled"]), "url": self.st["url"],
                    "token_set": bool(self.st["token"]), "builtin": bool(self.builtin),
                    "builtin_used": bool(self.builtin) and not self.st["token"] and not self.st["url"],
                    "sessions": bool(self.st["sessions"]),
                    "meetlog": bool(self.st["meetlog"]), "id": self.st["id"][:8], "off_env": OFF,
                    "active": self.active(), "queued": len(self._queue()), "error": self.error,
                    "last_sent": self.st.get("last_sent"), "sent": dict(self.st["sent"])}

    def set_cfg(self, body):
        """Vanuit POST /api/telemetrie/config. Token alleen bij een nieuwe waarde of token_clear (zoals liederen)."""
        with self.lock:
            st = self.st
            if "url" in body:
                st["url"] = norm_url(body.get("url"))
            tok = str(body.get("token") or "").strip()
            if tok.lower().startswith("bearer "):
                tok = tok[7:].strip()
            if tok:
                if len(tok) > 200 or not re.match(r"^[\x21-\x7e]+$", tok):
                    raise ValueError("Ongeldig token")
                st["token"] = tok
            elif body.get("token_clear"):
                st["token"] = ""
            was = st["enabled"]
            for k in ("enabled", "sessions", "meetlog"):
                if k in body:
                    st[k] = bool(body.get(k))
            if st["enabled"] and not was:
                # vanaf nu (en wat er al in het meetlog stond) versturen; meteen een seintje
                st["last_ping"] = 0
                if st.get("log_pos") is None:
                    st["log_pos"] = {"offset": 0}
            if not st["enabled"]:
                self._clear_queue()        # uit = niets meer versturen, ook niet wat nog klaarstond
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
        with self.lock:
            self.counts[key] = self.counts.get(key, 0) + n

    def session(self, summary):
        """Samenvatting van één volgsessie in de wachtrij (alleen als statistiek en sessies aan staan)."""
        if not summary or not self.active() or not self.st.get("sessions"):
            return
        body = dict(summary)
        body.update({"id": self.st["id"], "versie": self.version_fn() or "onbekend"})
        self._enqueue("sessie", json.dumps(body).encode())
        self.wake.set()

    # ---- wachtrij
    def _queue(self):
        return sorted(glob.glob(os.path.join(self.qdir, "*")))

    def _clear_queue(self):
        for p in self._queue():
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
    def _post(self, path, data, ctype, headers=None):
        url = self._url() + path
        req = urllib.request.Request(url, data=data, method="POST", headers={
            "Content-Type": ctype, "Authorization": "Bearer " + self._token(),
            "User-Agent": "PTZControl/" + str(self.version_fn() or "onbekend"), **(headers or {})})
        ctx = _ssl() if url.startswith("https://") else None
        with urllib.request.urlopen(req, timeout=TIMEOUT, context=ctx) as r:
            r.read()
            return r.status

    def flush(self):
        """Wachtrij versturen, oudste eerst; stopt bij de eerste fout (later opnieuw)."""
        if not self.active():
            return 0
        with self.flush_lock:
            return self._flush()

    def _flush(self):
        n = 0
        for p in self._queue():
            if p.endswith(".meta") or p.endswith(".tmp"):
                continue
            kind = "meetlog" if p.endswith(".csv.gz") else ("ping" if "-ping-" in os.path.basename(p) else "sessie")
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
                       413: "bestand te groot"}.get(e.code, f"HTTP {e.code}")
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
            counts = dict(self.st.get("counts") or {})
            for k, v in self.counts.items():
                counts[k] = counts.get(k, 0) + v
            self.counts = {}
            body = {"id": self.st["id"], "versie": self.version_fn() or "onbekend",
                    "os": {"Darwin": "macOS"}.get(platform.system(), platform.system()),
                    "minuten": int(self.st.get("minutes") or 0), "tellers": counts}
            try:
                body.update(self.info_fn() or {})
            except Exception:  # noqa: BLE001
                pass
            self.st["minutes"], self.st["counts"] = 0.0, {}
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
            if not self.active():
                return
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
            if self.st.get("meetlog") and not busy and now - self.idle_since >= IDLE_BEFORE_LOG:
                try:
                    self._cut_meetlog()
                except Exception as e:  # noqa: BLE001
                    self.error = f"meetlog lezen mislukt: {e}"
            self._save()
        if now >= self.retry_at:
            self.flush()

    def send_now(self):
        """Knop *Nu versturen*: seintje + meetlog (als er niet gevolgd wordt) + wachtrij."""
        if not self.active():
            raise ValueError("Statistiek staat uit of het adres/token ontbreekt")
        with self.lock:
            self._ping()
            busy = False
            try:
                busy = bool(self.busy_fn())
            except Exception:  # noqa: BLE001
                pass
            if self.st.get("meetlog") and not busy:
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
        if self.first_default:
            self.log("Statistiek staat aan: anonieme cijfers over gebruik en volgen (geen beelden, namen of "
                     "wachtwoorden). Uitzetten: Instellingen → Statistiek", "systeem")
            self._save()
        if not OFF:
            threading.Thread(target=self._loop, daemon=True, name="telemetrie").start()
