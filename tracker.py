"""
Volgmodule voor PTZ Control: volgt een persoon op het podium en stuurt ALLEEN pan bij.
Tilt en zoom worden nooit aangeraakt.

Vereist:  pip install opencv-python numpy
Detectors, in deze volgorde:
  1. YOLOv8n via `ultralytics` (als geïnstalleerd; gebruikt de Apple-chip/GPU).
  2. YOLOX-tiny als ONNX via OpenCV (`cv2.dnn`, geen torch nodig): zo werkt de losse app.
     Het modelbestand `yolox_tiny.onnx` (Apache 2.0) haal je met `packaging/haal_model.py`.
  3. OpenCV HOG: herkent alleen HELE personen (van top tot teen). Een half silhouet
     (ingezoomd) ziet hij nooit, daarom alleen als laatste terugval.

De pan-regelaar (`PanFollower`), het vasthouden van één persoon (`Identity`, galerij van zijn uiterlijk) en het
meetlog (`TrackLog`) zijn overgezet van Churchfront Video (Tracker.swift, Identity.swift),
Copyright 2026 Churchfront LLC, Apache License 2.0: https://github.com/Churchfront/churchfront-video
Gewijzigd voor deze app: alleen pan; VISCA-snelheidsstappen (1–24) i.p.v. graden per seconde; kleurhistogram
i.p.v. Apple Vision; het volgkader als dode zone; vooruitrekenen over de beeldvertraging en die vertraging meten;
terugval zonder positie van de camera. Zie NOTICE.
"""
import os
import threading
import time

try:
    import cv2
    import numpy as np
    CV_ERROR = ""
except Exception as e:  # noqa: BLE001
    cv2 = None
    CV_ERROR = f"OpenCV ontbreekt ({e}). Installeer met: pip install opencv-python numpy"


def available():
    return cv2 is not None


# ---------------------------------------------------------------- videobron
class FrameGrabber(threading.Thread):
    """Leest de stream continu en bewaart alleen het nieuwste beeld (geen opgebouwde vertraging)."""

    def __init__(self, url):
        super().__init__(daemon=True)
        self.url = url
        self.frame = None
        self.ts = 0.0
        self.running = True
        self.error = self.error_detail = ""
        self.lock = threading.Lock()

    def run(self):
        while self.running:
            cap = cv2.VideoCapture(self.url, cv2.CAP_FFMPEG) if self.url.startswith(("rtsp", "http")) \
                else cv2.VideoCapture(self.url)
            try:
                cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            except Exception:  # noqa: BLE001
                pass
            if not cap.isOpened():
                self.error = "geen verbinding met de camerastream"
                self.error_detail = f"Niet te openen: {self.url} — staat RTSP aan op de camera en klopt het adres?"
                time.sleep(2)
                continue
            self.error = self.error_detail = ""
            fails = 0
            is_file = not self.url.startswith(("rtsp", "http", "udp", "srt"))
            delay = 1.0 / (cap.get(cv2.CAP_PROP_FPS) or 25) if is_file else 0
            while self.running:
                ok, frame = cap.read()
                if not ok and is_file:  # testbestand: opnieuw afspelen
                    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                    continue
                if delay:
                    time.sleep(delay)
                if not ok:
                    fails += 1
                    if fails > 25:
                        self.error = "Stream onderbroken"
                        break
                    time.sleep(0.02)
                    continue
                fails = 0
                with self.lock:
                    self.frame, self.ts = frame, clock()
            cap.release()
            if self.running:
                time.sleep(1)

    def latest(self):
        with self.lock:
            return self.frame, self.ts

    def stop(self):
        self.running = False


# ---------------------------------------------------------------- persoonsdetectie
YOLOX_FILE = "yolox_tiny.onnx"
YOLOX_SIZE = 416        # invoermaat van yolox_tiny / yolox_nano
CROP_SIZE = 320         # invoermaat voor een uitsnede rond de gevolgde persoon (zie CameraTracker._view)
MIN_SCORE = 0.35


def find_model(dirs):
    """Zoek het YOLOX-modelbestand: PTZ_PERSON_MODEL, daarna <map>/models/ en <map>/ voor elke map."""
    env = os.environ.get("PTZ_PERSON_MODEL")
    cands = [env] if env else []
    for d in dirs or []:
        if d:
            cands += [os.path.join(d, "models", YOLOX_FILE), os.path.join(d, YOLOX_FILE)]
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return None


class Yolox:
    """YOLOX (Megvii, Apache 2.0) als ONNX via cv2.dnn. Herkent ook halve silhouetten (bovenlichaam)."""

    def __init__(self, path, size=YOLOX_SIZE):
        self.net = cv2.dnn.readNetFromONNX(path)
        self.size = size
        self.grids = {}

    def _grid(self, size):
        """Raster en stappen voor deze invoermaat (het model werkt ook op andere maten dan 416)."""
        if size not in self.grids:
            grids, strides = [], []
            for st in (8, 16, 32):
                n = size // st
                yv, xv = np.meshgrid(np.arange(n), np.arange(n), indexing="ij")
                grids.append(np.stack((xv, yv), 2).reshape(-1, 2))
                strides.append(np.full((n * n, 1), st))
            self.grids[size] = (np.concatenate(grids).astype(np.float32), np.concatenate(strides).astype(np.float32))
        return self.grids[size]

    def detect(self, frame, min_score=MIN_SCORE, size=None):
        h, w = frame.shape[:2]
        size = size or self.size
        grid, stride = self._grid(size)
        r = min(size / h, size / w)
        nw, nh = max(1, int(w * r)), max(1, int(h * r))
        pad = np.full((size, size, 3), 114, np.uint8)       # zoals YOLOX traint: links-boven, grijze rand
        pad[:nh, :nw] = cv2.resize(frame, (nw, nh))
        self.net.setInput(cv2.dnn.blobFromImage(pad, 1.0, (size, size), swapRB=False))
        out = self.net.forward()[0]                         # (N, 85): cx, cy, w, h, obj, 80 klassen
        score = out[:, 4] * out[:, 5]                       # klasse 0 = persoon
        keep = score >= min_score
        if not keep.any():
            return []
        out, score = out[keep], score[keep]
        xy = (out[:, :2] + grid[keep]) * stride[keep] / r
        wh = np.exp(out[:, 2:4]) * stride[keep] / r
        boxes = [[float(x - bw / 2), float(y - bh / 2), float(bw), float(bh)] for (x, y), (bw, bh) in zip(xy, wh)]
        idx = cv2.dnn.NMSBoxes(boxes, score.tolist(), min_score, 0.45)
        res = []
        for i in np.array(idx).flatten():
            x, y, bw, bh = boxes[int(i)]
            x2, y2 = min(w, x + bw), min(h, y + bh)          # binnen het beeld houden
            x, y = max(0.0, x), max(0.0, y)
            res.append(((x + x2) / 2 / w, (y + y2) / 2 / h, (x2 - x) / w, (y2 - y) / h, float(score[int(i)])))
        return res


class Detector:
    """Geeft personen terug als (cx, cy, w, h, score), genormaliseerd 0..1.
    model_dirs = mappen waarin naar yolox_tiny.onnx gezocht wordt."""

    def __init__(self, model_dirs=None):
        self.lock = threading.Lock()
        self.kind = "hog"
        self.model = None
        self.device = "cpu"
        self.note = ""
        try:
            from ultralytics import YOLO  # type: ignore
            import torch  # type: ignore
            self.device = "cuda" if torch.cuda.is_available() else \
                "mps" if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available() else "cpu"
            self.model = YOLO("yolov8n.pt")
            self.kind = "yolo"
            return
        except Exception:  # noqa: BLE001
            pass
        path = find_model(model_dirs)
        if path:
            try:
                self.model = Yolox(path)
                self.kind = "yolox"
                return
            except Exception as e:  # noqa: BLE001
                self.note = f"YOLOX-model niet te laden ({e})"
        else:
            self.note = "geen YOLOX-model gevonden: alleen hele personen worden herkend"
        if not hasattr(cv2, "HOGDescriptor"):
            raise RuntimeError("Geen persoonsdetector: installeer 'ultralytics' of opencv-python 4.x "
                               "(pip install -r requirements.txt)")
        self.hog = cv2.HOGDescriptor()
        self.hog.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())

    def detect(self, frame, small=False):
        """small = uitsnede rond de gevolgde persoon: YOLOX dan op CROP_SIZE (sneller, en de persoon staat
        er groter in dan in het hele beeld op 416)."""
        h, w = frame.shape[:2]
        with self.lock:
            if self.kind == "yolox":
                return self.model.detect(frame, size=CROP_SIZE if small else None)
            if self.kind == "yolo":
                res = self.model(frame, classes=[0], conf=0.35, imgsz=640, device=self.device, verbose=False)[0]
                res = res.cpu()
                out = []
                for (x1, y1, x2, y2), s in zip(res.boxes.xyxy.tolist(), res.boxes.conf.tolist()):
                    out.append(((x1 + x2) / 2 / w, (y1 + y2) / 2 / h, (x2 - x1) / w, (y2 - y1) / h, float(s)))
                return out
            scale = 480.0 / w
            img = cv2.resize(frame, (480, int(h * scale))) if w > 480 else frame
            sw = img.shape[1]
            sh = img.shape[0]
            rects, weights = self.hog.detectMultiScale(img, winStride=(8, 8), padding=(8, 8), scale=1.05)
            out = []
            for (x, y, rw, rh), s in zip(rects, weights):
                s = float(s[0] if hasattr(s, "__len__") else s)
                if s < 0.4:
                    continue
                out.append(((x + rw / 2) / sw, (y + rh / 2) / sh, rw / sw, rh / sh, s))
            return out


# ---------------------------------------------------------------- gezichten (aanklikken en herkennen)
# 🧑 Gezicht aanklikken om te volgen + herkennen tijdens het volgen. YuNet (gezicht vinden, MIT) en SFace
# (vingerafdruk van 128 getallen, Apache 2.0) uit de OpenCV Zoo, via cv2.FaceDetectorYN / cv2.FaceRecognizerSF:
# geen torch nodig. De vingerafdruk bestaat alleen in het geheugen zolang er gevolgd wordt (nooit opgeslagen).
FACE_DET_FILE = "face_detection_yunet_2023mar.onnx"
FACE_REC_FILE = "face_recognition_sface_2021dec_int8.onnx"
FACE_MIN_PX = 20        # kleinere gezichten (breedte in pixels) zijn niet te herkennen: 'te klein'
FACE_SAME = 0.40        # cosinus vanaf hier = dezelfde persoon (OpenCV noemt 0,363; iets strenger)
FACE_OTHER = 0.20       # hieronder = duidelijk iemand anders


def find_file(name, dirs, env=None):
    """Zoek een modelbestand: omgevingsvariabele, daarna <map>/models/ en <map>/ voor elke map."""
    cands = [os.environ.get(env)] if env and os.environ.get(env) else []
    for d in dirs or []:
        if d:
            cands += [os.path.join(d, "models", name), os.path.join(d, name)]
    return next((c for c in cands if c and os.path.isfile(c)), None)


class Faces:
    """Gezichten zoeken binnen een persoonsbox en vergelijken. Zonder modellen: `ok` is onwaar en alles geeft
    None terug; volgen werkt dan zoals altijd op kleding."""

    def __init__(self, model_dirs=None):
        self.lock = threading.Lock()
        self.ok, self.note = False, ""
        if cv2 is None or not hasattr(cv2, "FaceDetectorYN"):
            self.note = "deze OpenCV-versie kan geen gezichten zoeken"
            return
        det = find_file(FACE_DET_FILE, model_dirs, "PTZ_FACE_DET")
        rec = find_file(FACE_REC_FILE, model_dirs, "PTZ_FACE_REC")
        if not det or not rec:
            self.note = "geen gezichtsmodellen gevonden (packaging/haal_model.py): volgen gaat op kleding"
            return
        try:
            self.det = cv2.FaceDetectorYN.create(det, "", (320, 320), 0.6, 0.3, 20)
            self.rec = cv2.FaceRecognizerSF.create(rec, "")
            self.ok = True
        except Exception as e:  # noqa: BLE001
            self.note = f"gezichtsmodellen niet te laden ({e})"

    def find(self, frame, box):
        """Het gezicht van de persoon in box (cx, cy, w, h genormaliseerd), of None. Zoekt alleen in het
        bovenste deel van zijn box; een klein stuk wordt eerst vergroot (YuNet ziet dan kleinere gezichten).
        Geeft {row: YuNet-rij in beeldpixels (voor de vingerafdruk), box: (x, y, w, h) genormaliseerd, px}."""
        if not self.ok or frame is None:
            return None
        fh, fw = frame.shape[:2]
        cx, cy, bw, bh = box[:4]
        top = cy - bh / 2
        x1, x2 = int(max(0, (cx - bw * 0.6) * fw)), int(min(fw, (cx + bw * 0.6) * fw))
        y1, y2 = int(max(0, (top - bh * 0.05) * fh)), int(min(fh, (top + bh * 0.55) * fh))
        if x2 - x1 < 12 or y2 - y1 < 12:
            return None
        crop = frame[y1:y2, x1:x2]
        scale = max(1.0, min(4.0, 240.0 / max(1, x2 - x1)))
        if scale > 1.0:
            crop = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_LINEAR)
        with self.lock:
            self.det.setInputSize((crop.shape[1], crop.shape[0]))
            _, found = self.det.detect(crop)
        if found is None or not len(found):
            return None
        # het grootste gezicht met het midden in de bovenste helft van zijn box
        best = max(found, key=lambda f: f[2] * f[3] * float(f[-1]))
        row = best.copy()
        row[:14] = row[:14] / scale         # x, y, w, h, dan 5 oriëntatiepunten (x, y)
        row[[0, 4, 6, 8, 10, 12]] += x1
        row[[1, 5, 7, 9, 11, 13]] += y1
        x, y, w, h = (float(v) for v in row[:4])
        return {"row": row, "px": int(round(w)), "box": (x / fw, y / fh, w / fw, h / fh)}

    def feature(self, frame, face):
        """Vingerafdruk (128 getallen) van een gevonden gezicht, of None als het te klein is."""
        if not self.ok or not face or face["px"] < FACE_MIN_PX:
            return None
        with self.lock:
            return self.rec.feature(self.rec.alignCrop(frame, face["row"])).copy()

    def match(self, a, b):
        """Cosinus tussen twee vingerafdrukken (−1 … 1), of None."""
        if not self.ok or a is None or b is None:
            return None
        with self.lock:
            return float(self.rec.match(a, b, cv2.FaceRecognizerSF_FR_COSINE))


# ---------------------------------------------------------------- uiterlijk (om één persoon vast te houden)
def appearance(frame, box):
    """Kleurhistogram (HSV, tint x verzadiging) van het bovenlijf in box = (cx, cy, w, h, …) genormaliseerd.
    Zo blijft de tracker bij dezelfde persoon als iemand anders kruist of dichtbij komt."""
    if frame is None or cv2 is None:
        return None
    fh, fw = frame.shape[:2]
    cx, cy, bw, bh = box[:4]
    top = cy - bh / 2
    x1, x2 = int((cx - bw * 0.3) * fw), int((cx + bw * 0.3) * fw)
    y1, y2 = int((top + bh * 0.15) * fh), int((top + bh * 0.6) * fh)   # schouders/borst, ook bij een half silhouet
    x1, x2 = max(0, x1), min(fw, x2)
    y1, y2 = max(0, y1), min(fh, y2)
    if x2 - x1 < 4 or y2 - y1 < 4:
        return None
    hsv = cv2.cvtColor(frame[y1:y2, x1:x2], cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist([hsv], [0, 1], None, [16, 8], [0, 180, 0, 256])
    cv2.normalize(hist, hist, 1, 0, cv2.NORM_L1)
    return hist


def distance(a, b):
    """Hoe verschillend twee uiterlijken zijn: 0 = zelfde kleuren, 1 = totaal anders, None = niet te zeggen.
    `b` mag ook een galerij (lijst) zijn: dan de kleinste afstand tot een van de beelden."""
    if a is None or b is None:
        return None
    if isinstance(b, (list, tuple)):
        ds = [d for d in (distance(a, g) for g in b) if d is not None]
        return min(ds) if ds else None
    return max(0.0, min(1.0, float(cv2.compareHist(a, b, cv2.HISTCMP_BHATTACHARYYA))))


class Identity:
    """Welke persoon in een nieuw beeld is degene die we volgen? Uit waar iedereen staat en hoe ze eruitzien.
    Overgezet van `IdentityMatch` in Churchfront Video (Identity.swift). Zonder beelden of camera's,
    zodat het los te testen is.

    Een kandidaat = (positie, uiterlijk): afstand tot de laatste plek van de gevolgde persoon (deel van het
    beeld) en hoe verschillend hij eruitziet (0..1, None = niet te zeggen)."""

    @staticmethod
    def limit(own, others):
        """Hoe verschillend iemand er hooguit uit mag zien om nog de gevolgde persoon te zijn als er niemand
        is om mee te vergelijken. Halverwege 'hij' en 'de anderen' zodra beide bekend zijn; daarvoor ruim,
        want de goede persoon ten onrechte weigeren stopt het volgen helemaal."""
        if own is None:
            return None
        if others is not None and others > own:
            return max(0.45, own + (others - own) * 0.5)
        return max(0.6, own * 3)

    @staticmethod
    def choose(people, reach, gone, own=None, others=None, unsure=0.0):
        """reach = hoe ver hij sinds de laatste keer gekomen kan zijn; gone = s sinds hij gezien is;
        own/others = geleerd verschil van hemzelf en van de mensen om hem heen; unsure = s sinds zijn
        uiterlijk het voor het laatst bevestigde. Geeft (index, zeker) of None = shot vasthouden en zoeken."""
        near = [i for i, p in enumerate(people) if p[0] < reach]
        if not near:
            return None
        nearest = min(near, key=lambda i: people[i][0])
        known = sorted((i for i in near if people[i][1] is not None), key=lambda i: people[i][1])
        continuous = gone < 0.7     # net nog gezien: de plek telt zwaar; na een gat niet meer
        lim = Identity.limit(own, others)
        if len(known) >= 2:
            # twee of meer die het kunnen zijn (gekruist, of naast elkaar): wie het meest lijkt, als dat
            # duidelijk is. Geen vast getal: één moet duidelijk beter passen dan de volgende.
            best, nxt = people[known[0]][1], people[known[1]][1]
            if best < nxt * 0.8 and (lim is None or best < lim * 1.3):
                return known[0], True
            return (nearest, False) if continuous else None
        if len(known) == 1 and len(near) == 1 and lim is not None:
            # één persoon. Was hij even weg, dan moet het uiterlijk kloppen, anders pakt de camera wie er
            # toevallig in het gat loopt. Afwijking van Churchfront: ook zonder gat volgen we iemand die er
            # duidelijk anders uitziet hooguit 1,5 s op zijn plek (anders blijft de camera bij degene die
            # voor de gevolgde persoon langs liep).
            if people[known[0]][1] <= lim:
                return nearest, True
            return (nearest, False) if continuous and unsure < 1.5 else None
        return nearest, False       # niets om ze mee uit elkaar te houden: de dichtstbijzijnde


# ---------------------------------------------------------------- volgkader
DEFAULT_FRAME = {"l": 0.3, "r": 0.7, "x": 0.5}


def norm_frame(f):
    """Volgkader {l, r, x} als deel van de beeldbreedte: staat de persoon stil, dan mag hij tussen l en r
    staan zonder dat de camera beweegt; komt hij erbuiten of loopt hij, dan houdt de camera hem op x.
    Ongeldig → standaard."""
    try:
        l, r = float(f["l"]), float(f["r"])
        x = float(f.get("x", (l + r) / 2))
    except (TypeError, KeyError, ValueError):
        return dict(DEFAULT_FRAME)
    l, r = max(0.0, min(0.9, l)), max(0.1, min(1.0, r))
    if r - l < 0.1:
        return dict(DEFAULT_FRAME)
    x = max(l + 0.02, min(r - 0.02, x))
    return {"l": round(l, 3), "r": round(r, 3), "x": round(x, 3)}


# ---------------------------------------------------------------- afstelling van de pan-regelaar (per camera)
clock = time.monotonic   # alle tijden in deze module: loopt altijd vooruit, ook als Windows de klok gelijkzet


def _envf(name, default):
    try:
        return float(os.environ.get(name) or default)
    except ValueError:
        return float(default)


# grenzen per instelling: (min, max)
TUNE_RANGE = {"speed": (0.5, 2.0), "lead": (0.1, 1.5), "walk": (0.05, 0.4), "fps": (1.0, 25.0)}
DEFAULT_TUNE = {"speed": 1.0, "lead": 0.45, "walk": 0.12, "fps": 8.0}   # + "curve" (zie norm_curve)
for _k, _e in (("speed", "PTZ_TRACK_SPEED"), ("lead", "PTZ_TRACK_LEAD"), ("walk", "PTZ_TRACK_WALK"),
               ("fps", "PTZ_TRACK_FPS")):
    _lo, _hi = TUNE_RANGE[_k]
    DEFAULT_TUNE[_k] = max(_lo, min(_hi, _envf(_e, DEFAULT_TUNE[_k])))


# 🧑 curve van het terughalen: afstand tot de doelpositie (0 … CURVE_SPAN beeldbreedte) → correctie (deel van de
# rechte lijn kp·afstand bij CURVE_SPAN). Drie ankerpunten (x oplopend, y niet terug) plus (0,0) en (1,1).
# 'standaard' = recht evenredig (precies de regelaar van vóór de curve), 'rustig' = dichtbij het doel zachter
# bijsturen, 'krachtig' = eerder en harder terughalen, 'eigen' = punten van de gebruiker (1–8, zelf toe te voegen).
CURVE_SPAN = 0.5
CURVE_PRESETS = {"standaard": [[0.25, 0.25], [0.5, 0.5], [0.75, 0.75]],
                 "rustig": [[0.25, 0.08], [0.5, 0.3], [0.75, 0.6]],
                 "krachtig": [[0.25, 0.45], [0.5, 0.72], [0.75, 0.9]]}
CURVE_MIN_PTS, CURVE_MAX_PTS = 1, 8   # 🧑 ankerpunten zelf toevoegen/weghalen (eigen curve)
DEFAULT_CURVE = {"mode": "standaard", "pts": [p[:] for p in CURVE_PRESETS["standaard"]]}


def norm_curve(v, base=None):
    """Curve {mode, pts}: een voorkeuze geeft altijd zijn eigen punten; 'eigen' = 1–8 punten, x oplopend
    (0,02–0,98, minstens 0,05 uit elkaar), y 0–1 en niet teruglopend. Ongeldig → `base` (of standaard)."""
    out = {"mode": base["mode"], "pts": [p[:] for p in base["pts"]]} if isinstance(base, dict) and "pts" in base \
        else {"mode": DEFAULT_CURVE["mode"], "pts": [p[:] for p in DEFAULT_CURVE["pts"]]}
    if not isinstance(v, dict):
        return out
    mode = v.get("mode")
    if mode in CURVE_PRESETS:
        return {"mode": mode, "pts": [p[:] for p in CURVE_PRESETS[mode]]}
    if mode != "eigen":
        return out
    try:
        pts = [[float(p[0]), float(p[1])] for p in v["pts"]]
    except (KeyError, TypeError, ValueError, IndexError):
        return out
    n = len(pts)
    if not CURVE_MIN_PTS <= n <= CURVE_MAX_PTS or any(a != a or b != b for a, b in pts):
        return out
    pts.sort(key=lambda p: p[0])
    lo_x, lo_y = 0.0, 0.0
    for i, p in enumerate(pts):
        p[0] = max(lo_x + (0.02 if i == 0 else 0.05), min(0.98 - 0.05 * (n - 1 - i), p[0]))
        p[1] = max(lo_y, min(1.0, p[1]))
        lo_x, lo_y = p[0], p[1]
        p[0], p[1] = round(p[0], 3), round(p[1], 3)
    return {"mode": "eigen", "pts": pts}


def curve_at(curve, v):
    """Curve op v = afstand ÷ CURVE_SPAN (≥ 0) → 0 … 1; voorbij 1 recht door (zelfde helling als de lijn ernaartoe
    vanaf de oorsprong), zodat een persoon helemaal aan de rand nog steeds harder teruggehaald wordt."""
    if v >= 1:
        return v
    P = [[0.0, 0.0]] + curve["pts"] + [[1.0, 1.0]]
    for (x0, y0), (x1, y1) in zip(P, P[1:]):
        if v <= x1:
            return y0 + (y1 - y0) * (v - x0) / max(1e-6, x1 - x0)
    return 1.0


def norm_tune(v, base=None):
    """Afstelling {speed, lead, walk, fps, curve}: volgsnelheid (×), vertraging van het beeld (s), loopdrempel
    (beeldbreedte/s: daarboven telt het als lopen), detecties per seconde, curve van het terughalen (norm_curve). Ontbrekend/ongeldig → waarde uit
    `base` (al genormaliseerd), anders de standaard (of omgeving). Onbekende sleutels (de afstelling van de
    regelaar van vóór v1.0.40: scale0, settle) vallen weg."""
    out = dict(base) if base else dict(DEFAULT_TUNE)
    if isinstance(v, dict):
        for k, (lo, hi) in TUNE_RANGE.items():
            try:
                x = float(v[k])
            except (KeyError, TypeError, ValueError):
                continue
            if x == x:   # geen NaN
                out[k] = round(max(lo, min(hi, x)), 2)
    out["curve"] = norm_curve(v.get("curve") if isinstance(v, dict) else None, out.get("curve"))
    return out


def norm_limits(v):
    """Pan-grenzen {left, right} als ruwe VISCA-panwaarden van de camera (beide nodig), anders None."""
    try:
        left, right = int(v["left"]), int(v["right"])
    except (TypeError, KeyError, ValueError):
        return None
    return {"left": left, "right": right} if left != right else None


# ---------------------------------------------------------------- beeldhoek en eenheden van de camera
# ⚠️ Aannames (zoals `VISCAUnits.ptzOptics` in Churchfront Video; het cameramodel is niet bekend):
WIDE_FOV = max(5.0, _envf("PTZ_TRACK_FOV", 58.0))          # horizontale beeldhoek helemaal uitgezoomd (graden)
ZOOM_RATIO = max(1.01, _envf("PTZ_TRACK_ZOOMX", 20.0))      # optische zoom (20x); de beeldhoek loopt gelijkmatig terug
COUNTS_PER_DEG = max(0.1, _envf("PTZ_TRACK_CPD", 14.4))    # VISCA-pantellen per graad (0x0990 tellen = 170 graden)
# graden/s per pan-snelheidsstap, als beginwaarde: wordt gemeten. Meetlog uit de kerk (nov/dec 2026): de camera's
# draaien 1–1,7 graden/s per stap (eerst stond hier 4, de aanname van Churchfront)
DEG_PER_STEP = max(0.1, _envf("PTZ_TRACK_DEGSTEP", 1.5))


def fov_of(zoom, zoom_max=16384):
    """Horizontale beeldhoek (graden) bij een VISCA-zoomwaarde. Schatting voor een 20x-lens; op een 12x valt hij
    te smal uit, dat maakt het volgen rustiger, niet schokkeriger."""
    try:
        z = max(0.0, min(1.0, float(zoom) / float(zoom_max or 16384)))
    except (TypeError, ValueError):
        return WIDE_FOV
    return WIDE_FOV * (1.0 / ZOOM_RATIO) ** z


class CameraPoller(threading.Thread):
    """Leest tijdens het volgen een paar keer per seconde de panpositie (en elke seconde de zoom) via VISCA.
    Daaruit komt hoe snel de camera echt draait en hoe breed het beeld is (voor de regelaar), en hij stopt de
    camera vóór een pan-grens. read_pan() -> int (gooit een fout als het niet lukt); read_zoom() -> int.
    Welke kant 'rechts' is bij de grenzen volgt uit de twee ingestelde waarden (rechts > links of andersom),
    dus het maakt niet uit hoe de camera telt of of hij ondersteboven hangt."""
    POLL = 0.15
    REACT = 0.35     # s: zo ver vooruit kijken bij een grens (reactietijd + uitlopen)
    ZOOM_EVERY = 1.0
    KEEP = 40        # metingen bewaren (6 s: genoeg om de beeldvertraging aan te meten)

    def __init__(self, read_pan, limits, on_block, read_zoom=None):
        super().__init__(daemon=True)
        self.read_pan = read_pan
        self.read_zoom = read_zoom
        self.limits = limits
        self.on_block = on_block      # on_block(direction): direct stoppen als we die kant op draaien
        self.running = True
        self.pan = None
        self.zoom = None
        self.vel = 0.0
        self.polls = []               # [(tijd, pan)]
        self.error = ""
        self.zoom_error = ""          # zoom niet te lezen: de beeldhoek is dan onbekend
        self.lock = threading.Lock()

    def set_limits(self, limits):
        with self.lock:
            self.limits = limits

    def recent(self):
        """Laatste metingen [(tijd, pan)] en de zoom (None = onbekend)."""
        with self.lock:
            return list(self.polls), self.zoom

    def blocked(self, direction):
        """True als de camera die kant ('left'/'right') niet verder mag."""
        with self.lock:
            lim, pan, vel = self.limits, self.pan, self.vel
        if not lim or pan is None or direction not in ("left", "right"):
            return False
        sign = 1 if lim["right"] > lim["left"] else -1
        span = abs(lim["right"] - lim["left"])
        margin = span * 0.01 + abs(vel) * self.REACT
        if direction == "right":
            return (lim["right"] - pan) * sign <= margin
        return (pan - lim["left"]) * sign <= margin

    def run(self):
        last_t, last_p, fails, zoom_t = None, None, 0, 0.0
        while self.running:
            try:
                p = self.read_pan()
                t = clock()
                with self.lock:
                    if last_p is not None and t > last_t:
                        v = (p - last_p) / (t - last_t)
                        self.vel = 0.5 * v + 0.5 * self.vel
                    self.pan = p
                    self.polls.append((t, p))
                    del self.polls[:-self.KEEP]
                last_t, last_p, fails, self.error = t, p, 0, ""
                for d in ("left", "right"):
                    if self.blocked(d):
                        self.on_block(d)
                if self.read_zoom and t - zoom_t >= self.ZOOM_EVERY:
                    zoom_t = t
                    try:
                        z = self.read_zoom()
                        with self.lock:
                            self.zoom = z
                        self.zoom_error = ""
                    except Exception as e:  # noqa: BLE001
                        self.zoom_error = f"zoom niet te lezen ({e})"   # de regelaar houdt de laatste beeldhoek aan
            except Exception as e:  # noqa: BLE001
                fails += 1
                with self.lock:
                    if fails >= 3:
                        self.pan = None
                        self.polls = []
                self.error = f"panpositie niet te lezen ({e})"
                time.sleep(min(10.0, 0.3 * fails))   # geen VISCA: niet blijven hameren
            time.sleep(self.POLL)
        close = getattr(self.read_pan, "close", None)
        if close:
            close()

    def stop(self):
        self.running = False


# ---------------------------------------------------------------- pan-regelaar
ON_CRASH = None   # server: fout in de volglus → statistiek (alleen soort + plek in de code)
LEARNED = {}   # cam_id -> wat de regelaar over de camera leerde (`PanFollower.learned()`); de server bewaart het


def norm_learned(v):
    """Geleerde draairichting en -snelheid van een camera (uit cameras.json): {sign, gain, spd: {stap: graden/s}},
    plus `fov_k` (gemeten correctie op de beeldhoek) als die er is; None als er niets bruikbaars in staat."""
    if not isinstance(v, dict):
        return None
    try:
        sign = int(v.get("sign") or 0)
        gain = float(v.get("gain") or 0)
    except (TypeError, ValueError):
        return None
    if sign not in (-1, 1) or not 0.05 <= gain <= 3.0:
        return None
    spd = {}
    for k, d in (v.get("spd") or {}).items() if isinstance(v.get("spd"), dict) else ():
        try:
            k, d = int(k), float(d)
        except (TypeError, ValueError):
            continue
        if 1 <= k <= 24 and 0.05 <= d <= 120:
            spd[k] = round(d, 3)
    out = {"sign": sign, "gain": round(gain, 3), "spd": spd}
    try:
        fk = float(v.get("fov_k") or 0)
    except (TypeError, ValueError):
        fk = 0.0
    if PanFollower.FOV_K[0] <= fk <= PanFollower.FOV_K[1]:
        out["fov_k"] = round(fk, 3)
    return out


class Core:
    """Waar iemand staat zonder zijn armen: een gestrekte of wijzende arm maakt de box breder aan één kant,
    en dan zou de camera met een gebaar meedraaien. Naar Churchfront Video (22 nov 2026: volgen op hoofd en
    romp i.p.v. het hele lichaam). Zij hebben schouders en hoofd uit Apple Vision; wij hebben alleen een box,
    dus: onthoud hoe breed hij normaal is en welke randen stilstonden. Wordt de box ineens duidelijk breder
    en beweegt vooral één rand, dan is dat een arm: houd de andere rand vast en neem de normale breedte."""
    WIDER = 1.3        # zoveel breder dan normaal = een gebaar
    HOLD = 3.0         # s: langer breder = hij is echt groter in beeld (dichterbij, ingezoomd)

    def __init__(self):
        self.w0 = None             # normale breedte (deel van het beeld)
        self.l0 = self.r0 = None   # rustige randen
        self.since = None          # sinds wanneer breder dan normaal
        self.active = False
        self.t = None              # laatste beeld

    def reset(self):
        self.__init__()

    def __call__(self, x1, x2, now):
        w = x2 - x1
        gone = self.t is None or now - self.t > 0.6    # even kwijt of een ander doel: opnieuw beginnen
        self.t = now
        if gone or self.w0 is None or w <= 0:
            self.w0, self.l0, self.r0, self.since, self.active = max(w, 1e-3), x1, x2, None, False
            return (x1 + x2) / 2, x1, x2
        out_l, out_r = self.l0 - x1, x2 - self.r0              # hoe ver elke rand naar buiten ging
        one_side = min(out_l, out_r) < 0.4 * max(out_l, out_r)  # aan beide kanten breder = groter in beeld
        if w > self.w0 * self.WIDER and one_side:
            if self.since is None:
                self.since = now
            if now - self.since < self.HOLD:
                if out_r >= out_l:     # arm rechts: de linkerrand is het lichaam
                    c1, c2 = x1, x1 + self.w0
                else:
                    c1, c2 = x2 - self.w0, x2
                self.active = True
                return (c1 + c2) / 2, c1, c2
            self.w0 = w                # al een tijd zo breed: dat is zijn breedte nu
        self.since, self.active = None, False
        # normale breedte: smaller meteen (armen omlaag), breder heel langzaam (dichterbij, inzoomen)
        self.w0 += (w - self.w0) * (0.5 if w < self.w0 else 0.03)
        self.l0, self.r0 = x1, x2
        return (x1 + x2) / 2, x1, x2


class PanFollower:
    """Houdt de persoon op de doelpositie door de pan-SNELHEID te regelen: zijn eigen loopsnelheid plus een
    correctie richting de doelpositie. Overgezet van `AutoTracker.steer`/`poll` in Churchfront Video
    (Tracker.swift), alleen de pan-as: tilt en zoom doet deze app nooit.

    - Rekent in echte hoeken: de beeldhoek komt uit de zoom, de echte draaisnelheid uit de panpositie
      (`observe`). Zo weet hij hoe snel de PERSOON loopt (zijn verschuiving in het beeld plus hoe snel de
      camera draaide toen dat beeld gemaakt werd) en hoe snel de camera echt draait per snelheidsstap (`gain`).
    - Alleen duidelijk, gelijkmatig bewegen gedurende een halve seconde telt als lopen; kleiner is gewicht
      verplaatsen of meetruis, en dan houdt de camera gewoon het kader vast.
    - Dode zone = het volgkader: staat hij stil binnen het kader, dan beweegt de camera niet. Begint pas
      als hij eruit komt, loopt of de beeldrand nadert; komt tot rust als hij stilstaat op de doelpositie.
    - Optrekken is begrensd (rustig begin), afremmen gaat sneller; bij de beeldrand harder.
    - Geen positie via VISCA (`sign` blijft 0)? Dan schat hij de camerasnelheid uit wat hij zelf stuurde en
      meet de echte snelheid aan het beeld (hoeveel de persoon verschuift door een beweging).

    Alles in 'commando-ruimte': positief = commando rechts. Tijd komt van de aanroeper (los te testen)."""

    CORRECTION = 1.2   # trek naar de doelpositie (per seconde), × volgsnelheid
    REACT = 0.15       # s: zo laat reageert de camera op een commando
    STOP_AT = 0.03     # dichter dan dit bij de doelpositie = erop
    MIN_DEAD = 0.07    # kleinste dode zone (deel van het beeld): zo ver mag hij altijd wiegen zonder dat de camera jaagt
    CAREFUL = 2        # hoogste snelheidsstap zolang de echte snelheid nog niet gemeten is
    MIN_CORRECT = 0.15  # buiten het kader: vanaf zoveel van een stap al de kleinste stap (Churchfront, 22 nov 2026:
                        # afronden naar stilstaan liet ingezoomd een kleine afwijking nooit herstellen)
    FADE = 0.12        # staat hij zoveel (deel van het beeld) achter de doelpositie terwijl hij 'loopt', dan telt
                       # zijn loopsnelheid niet meer mee: de camera is hem dan al voorbij (meetlog 13 dec 2026)
    FOV_K = (0.25, 5.0)  # grenzen van de gemeten correctie op de beeldhoek uit de zoom
    FOV_HIST = 7         # zoveel laatste schattingen van fov_k tellen mee (mediaan)

    def __init__(self, max_speed=6, tune=None, gain=None, learned=None):
        self.max_speed = max(1, int(max_speed))
        self.gain = float(gain) if gain else 1.0   # echte snelheid ÷ gevraagde (DEG_PER_STEP per stap)
        self.gain_known = bool(gain)
        self.sign = 0          # telt de camera op (+1) of af (−1) bij commando rechts? 0 = (nog) onbekend
        self._votes = 0
        # gemeten graden/s per snelheidsstap (alleen met positie): de stappen van een PTZ-camera lopen niet
        # gelijk op (meetlog uit de kerk: stap 1 ≈ 1,7 en stap 6 ≈ 7,6 graden/s)
        self.spd = {}
        # gemeten correctie op de beeldhoek uit de zoom (fov_of is een schatting voor een 20x-lens; meetlog Camera 3,
        # 13 dec 2026: het beeld bleek een stuk breder). Wordt per camera onthouden: hoort bij het model/de lens.
        self.fov_k, self.fov_k_known = 1.0, False
        self.fov_hist = []         # laatste schattingen van fov_k (mediaan, zie _measure)
        self.from_memory = False   # begonnen met wat een vorige keer geleerd is
        lr = norm_learned(learned)
        if lr:
            # onthouden van een vorige keer: meteen goed beginnen. Eén stem, zodat een omgedraaide camera na
            # een paar metingen (~1 s) toch de juiste telrichting krijgt
            self.sign, self._votes = lr["sign"], lr["sign"]
            self.gain, self.gain_known = lr["gain"], True
            self.spd = dict(lr["spd"])
            if lr.get("fov_k"):
                self.fov_k, self.fov_k_known = lr["fov_k"], True
                self.fov_hist = [lr["fov_k"]] * 2   # onthouden telt mee: één afwijkende meting verschuift weinig
            self.from_memory = True
        self.zoom_fov = WIDE_FOV   # beeldhoek volgens de zoom, zonder correctie
        self.fov = WIDE_FOV
        self.fov_known = False # is de zoom (dus de beeldhoek) ooit gelezen? Zo niet: positie niet bruikbaar
        self.sent = 0          # laatst gegeven snelheidsstap, met teken
        self.sent_log = [(0.0, 0)]
        self.rate = 0.0        # gevraagde camerasnelheid (beeldbreedte/s), vóór afronden op een stap
        self.panning = False
        self.eye = None        # gladgestreken plek van de persoon
        self.last_x = None     # (x, tijd) van het vorige beeld
        self.img_v = 0.0       # zijn snelheid in het beeld (beeldbreedte/s)
        self.move = 0.0        # zijn echte snelheid (beeldbreedte/s, rechts positief)
        self.walk_dir, self.walk_since = 0, 0.0
        self.last_pos = None   # laatst verwerkte positiemeting
        self._stuck = None     # sinds wanneer hij wil draaien maar onder de kleinste stap blijft
        self._lead = None
        self.obs = []          # (tijd, x) van de laatste 2,5 s, voor het meten van de beeldvertraging
        self._lat_at = 0.0
        self.dbg = {}
        self.set_tune(tune)

    def set_tune(self, tune):
        t = norm_tune(tune)
        self.k, self.walk_min, self.curve = t["speed"], t["walk"], t["curve"]
        if t["lead"] != self._lead:      # alleen als de beginwaarde zelf verandert: anders blijft de meting staan
            self._lead = self.lat = t["lead"]   # zoveel loopt het beeld achter (s); wordt daarna gemeten

    def uses_position(self):
        """Rekent de regelaar met de gemeten camerapositie? Alleen als de telrichting bekend is én de zoom
        gelezen is: zonder beeldhoek zeggen pantellen niets over het beeld."""
        return bool(self.sign) and self.fov_known

    # --- wat de camera echt doet
    def _asked(self, t0, t1):
        """Hoeveel stap·seconden er tussen t0 en t1 gevraagd is (met teken)."""
        total, log = 0.0, self.sent_log
        for i, (at, step) in enumerate(log):
            start = max(t0, at)
            end = min(t1, log[i + 1][0] if i + 1 < len(log) else t1)
            if end > start:
                total += step * (end - start)
        return total

    def observe(self, polls, zoom, zoom_max=16384):
        """Nieuwe positiemetingen [(tijd, pan)]: beeldhoek, telrichting en echte draaisnelheid leren."""
        if zoom is not None:
            self.zoom_fov, self.fov_known = fov_of(zoom, zoom_max), True
            self.fov = self.zoom_fov * self.fov_k
        if not self.fov_known:
            return          # geen beeldhoek: volgen op schatting (alles wordt dan aan het beeld gemeten)
        for t, pan in polls:
            last = self.last_pos
            if last is None or t - last[0] > 1.5:
                self.last_pos = (t, pan)
                continue
            dt = t - last[0]
            if dt <= 0.28:                # over minstens twee metingen: het precieze moment telt dan minder
                continue
            # graden die gevraagd zijn in die tijd (de camera reageert ~0,15 s later), tegen wat hij echt
            # draaide. Alleen leren van duidelijke bewegingen één kant op.
            asked = self._asked(last[0] - self.REACT, t - self.REACT) * DEG_PER_STEP
            moved = (pan - last[1]) / COUNTS_PER_DEG
            self.last_pos = (t, pan)
            if abs(asked) <= 0.3 or abs(moved) <= 0.1:
                continue
            self._votes = max(-4, min(4, self._votes + (1 if moved * asked > 0 else -1)))
            if abs(self._votes) >= 2:
                self.sign = 1 if self._votes > 0 else -1
            if self.sign and moved * asked * self.sign > 0:
                seen = abs(moved) / abs(asked)
                self.gain += (max(0.1, min(3.0, seen)) - self.gain) * 0.25
                self.gain_known = True
                steps = self._steps(last[0] - self.REACT, t - self.REACT)
                if len(steps) == 1 and steps[0]:
                    # de hele tijd dezelfde stap: dan is dit de snelheid van precies die stap
                    k, d = abs(steps[0]), max(0.05, min(120.0, abs(moved) / dt))
                    self.spd[k] = d if k not in self.spd else self.spd[k] + (d - self.spd[k]) * 0.25

    def _steps(self, t0, t1):
        """Welke snelheidsstappen er tussen t0 en t1 gevraagd zijn."""
        out, log = [], self.sent_log
        for i, (at, step) in enumerate(log):
            end = log[i + 1][0] if i + 1 < len(log) else t1
            if min(t1, end) > max(t0, at) and step not in out:
                out.append(step)
        return out

    def _table(self):
        """Graden/s per stap 0..max als oplopende lijst. Gemeten stappen uit `spd`, daartussen rechte stukken,
        erbuiten naar verhouding van de dichtstbijzijnde meting; zonder metingen (of zonder positie, dan zit de
        zoom in `gain`) gewoon DEG_PER_STEP × gain per stap."""
        n = max(self.max_speed, 1)
        base = [DEG_PER_STEP * max(0.05, self.gain) * s for s in range(n + 1)]
        known = sorted(k for k in self.spd if k <= n) if self.uses_position() else []
        if not known:
            return base
        out = [0.0]
        for s in range(1, n + 1):
            lo = max((k for k in known if k <= s), default=None)
            hi = min((k for k in known if k >= s), default=None)
            if lo == s:
                v = self.spd[s]
            elif lo is not None and hi is not None:
                v = self.spd[lo] + (self.spd[hi] - self.spd[lo]) * (s - lo) / (hi - lo)
            else:
                k = lo if lo is not None else hi
                v = self.spd[k] * s / k
            out.append(max(v, out[-1] + 0.01))   # oplopend houden (nodig om terug te rekenen)
        return out

    def deg(self, step):
        """Graden/s bij een snelheidsstap (met teken)."""
        tab = self._table()
        a = min(abs(int(step)), len(tab) - 1)
        return tab[a] if step >= 0 else -tab[a]

    def _asked_deg(self, t0, t1):
        """Hoeveel graden er tussen t0 en t1 gevraagd is (met teken)."""
        total, log = 0.0, self.sent_log
        for i, (at, step) in enumerate(log):
            start = max(t0, at)
            end = min(t1, log[i + 1][0] if i + 1 < len(log) else t1)
            if end > start and step:
                total += self.deg(step) * (end - start)
        return total

    def learned(self):
        """Wat de regelaar over deze camera weet, om te onthouden (alleen echt gemeten, met positie)."""
        if not (self.sign and self.gain_known and self.uses_position()):
            return None
        out = {"sign": self.sign, "gain": round(self.gain, 3),
               "spd": {str(k): round(v, 3) for k, v in sorted(self.spd.items())}}
        if self.fov_k_known:
            out["fov_k"] = round(self.fov_k, 3)
        return out

    def _cam_rate(self, now, polls):
        """Hoe snel de camera draaide (beeldbreedte/s) toen het beeld van nu gemaakt werd."""
        ta = now - self.lat + 0.05
        if self.uses_position() and polls:
            before = [p for p in polls if p[0] <= ta]
            if len(before) >= 2 and ta - before[-1][0] < 0.6:
                # over de laatste drie metingen, zodat starten en stoppen van de camera zelf er niet uitzien
                # als lopen van de persoon
                a, b = before[max(0, len(before) - 3)], before[-1]
                dt = b[0] - a[0]
                if 0.05 < dt < 1:
                    return self.sign * (b[1] - a[1]) / dt / (COUNTS_PER_DEG * self.fov)
        step = 0
        for at, s in self.sent_log:       # geen meting: wat we zelf vroegen
            if at <= ta - self.REACT:
                step = s
        return self.deg(step) / self.fov

    def _cam_shift(self, now, polls):
        """Hoeveel de camera gedraaid is (beeldbreedtes) sinds het beeld van nu gemaakt werd. Het beeld loopt
        achter: zonder dit stuurt de regelaar op waar de persoon WAS en schiet hij voorbij (slingeren)."""
        ta = now - self.lat
        if self.uses_position() and polls and now - polls[-1][0] < 0.5 and polls[0][0] <= ta:
            pan_then = polls[0][1]
            for (t0, p0), (t1, p1) in zip(polls, polls[1:]):
                if t0 <= ta <= t1:
                    pan_then = p0 + (p1 - p0) * ((ta - t0) / (t1 - t0) if t1 > t0 else 0)
                    break
            else:
                pan_then = polls[-1][1]
            turned = self.sign * (polls[-1][1] - pan_then) / (COUNTS_PER_DEG * self.fov)
            # na de laatste meting: wat we zelf vroegen
            return turned + self._asked_deg(polls[-1][0] - self.REACT, now - self.REACT) / self.fov
        return self._asked_deg(ta - self.REACT, now - self.REACT) / self.fov

    def _measure(self, now, x, polls):
        """Eens per seconde, over de laatste 2,5 s: hoeveel loopt het beeld achter, en (zonder camerapositie) hoe
        snel draait de camera echt? De plek van de persoon in het beeld plus de stand van de camera op het moment
        dat het beeld gemaakt werd is zijn echte plek, en die verloopt vloeiend. Bij de juiste vertraging (en
        draaisnelheid) valt het draaien van de camera precies weg; anders blijft elke start en stop van de camera
        als knik zichtbaar. Alleen als de camera in die tijd duidelijk van snelheid veranderde en één uitkomst
        duidelijk het best past.
        - Met positie: de camerastand is gemeten (in graden). Per vertraging wordt uitgerekend hoe breed het beeld
          echt is (de factor die het draaien van de camera het best uit het beeld wegstreept): dat corrigeert de
          beeldhoek uit de zoom (`fov_k`), die bij een andere lens dan 20x flink kan afwijken.
        - Zonder positie: de camerastand is wat we zelf vroegen (in stappen); de draaisnelheid per stap (`gain`,
          dan met de onbekende zoom erin) wordt per vertraging uitgerekend als de waarde die het best past."""
        self.obs.append((now, x))
        while self.obs and now - self.obs[0][0] > 2.5:
            self.obs.pop(0)
        if now - self._lat_at < 1.0 or len(self.obs) < 10 or now - self.obs[0][0] < 1.8:
            return
        self._lat_at = now
        t0 = self.obs[0][0] - 1.5
        measured = self.uses_position() and polls and polls[0][0] <= t0
        if measured:
            k = self.sign / (COUNTS_PER_DEG * self.fov)

            def pos(t):
                for (ta, pa), (tb, pb) in zip(polls, polls[1:]):
                    if ta <= t <= tb:
                        return k * (pa + (pb - pa) * ((t - ta) / (tb - ta) if tb > ta else 0))
                return k * (polls[-1][1] if t > polls[-1][0] else polls[0][1])
        elif self.uses_position() or self.sent_log[0][0] > t0 - self.REACT:
            return          # nog te weinig metingen of geschiedenis
        else:
            unit = DEG_PER_STEP / self.fov           # beeldbreedte per stap·seconde, zonder gain

            def pos(t):
                return self._asked(t0 - self.REACT, t - self.REACT) * unit

        ts = [t - self.obs[0][0] for t, _ in self.obs]
        n, mt = len(ts), sum(ts) / len(ts)
        var = sum((t - mt) ** 2 for t in ts)

        def rest(vals):       # wat overblijft na een rechte lijn (constante snelheid)
            mv = sum(vals) / n
            b = sum((t - mt) * (v - mv) for t, v in zip(ts, vals)) / var
            return [v - mv - b * (t - mt) for t, v in zip(ts, vals)]

        xr = rest([xx for _, xx in self.obs])
        cands = [0.05 * i for i in range(31)]          # 0 … 1,5 s
        res, gains = [], []
        for c in cands:
            cr = rest([pos(t - c) for t, _ in self.obs])
            cc = sum(v * v for v in cr) / n
            # welke schaal het draaien van de camera het best uit het beeld wegstreept: zonder positie de
            # draaisnelheid per stap, met positie de verhouding geschatte ÷ echte beeldbreedte
            g = -sum(a * b for a, b in zip(xr, cr)) / (cc * n) if cc > 1e-9 else 0.0
            gains.append(g)
            res.append(sum((a + g * b) ** 2 for a, b in zip(xr, cr)) / n if cc >= 0.0004 * (1 if measured else 0.05)
                       else float("inf"))
        low = min(res)
        if low == float("inf"):
            return          # camera stond stil of draaide gelijkmatig: niets te meten
        # de KLEINSTE vertraging die (bijna) het best past: bij heen en weer draaien past een hele slag later
        # even goed, en een te hoog geschatte vertraging laat de regelaar zelf slingeren
        best = next(i for i, r in enumerate(res) if r <= low * 1.25 + 1e-9)
        if best >= len(res) - 1:
            return
        # tegen de huidige schatting afgezet: omhoog alleen bij duidelijk bewijs (een te hoge vertraging laat de
        # regelaar zelf heen en weer draaien, en dat heen en weer draaien lijkt dan weer op een hoge vertraging)
        ci = min(range(len(cands)), key=lambda i: abs(cands[i] - self.lat))
        cur = res[ci]
        lat_ok = best == ci or cur == float("inf") or res[best] <= cur * (0.4 if cands[best] > self.lat else 0.85)
        if not lat_ok:
            if cur == float("inf"):
                return
            best = ci       # de vertraging blijft staan; de schaal is bij de huidige schatting wel te meten
        finite = sorted(r for r in res if r != float("inf"))
        if res[best] >= 0.5 * finite[len(finite) // 2]:
            return          # geen duidelijke winnaar
        g = gains[best]
        moved = sum(v * v for v in xr) / n
        explains = moved >= 0.0001 and res[best] <= 0.3 * moved   # de camera verklaart ≥ 70% van het beeld
        if measured:
            if explains and 0.2 <= g <= 5.0:
                # g < 1: het beeld schuift minder dan verwacht, dus het beeld is breder dan de zoom zegt
                self._fov_update(g)
                self.fov = self.zoom_fov * self.fov_k
            if lat_ok:
                self._lat_to(cands[best])
            return
        if not 0.05 <= g <= 25.0 or not explains:
            return          # het draaien van de camera verklaart het beeld niet (de persoon bewoog zelf)
        self.gain += (g - self.gain) * (0.5 if not self.gain_known else 0.3)
        self.gain_known = True
        if lat_ok:
            self._lat_to(cands[best])

    def _fov_update(self, g):
        """🧑 Beeldhoek rustiger meten (14 dec 2026, meetlogs: binnen één sessie sprong fov_k tussen 1,2 en 2,1).
        Elke meting geeft een schatting (fov_k ÷ g; g < 1 = het beeld schuift minder dan verwacht, dus breder dan
        de zoom zegt); de mediaan van de laatste FOV_HIST telt, zodat één uitschieter weinig doet. De eerste
        meting mag meteen ver (zoals vroeger)."""
        lo, hi = self.FOV_K
        self.fov_hist.append(max(lo, min(hi, self.fov_k / g)))
        del self.fov_hist[:-self.FOV_HIST]
        h = sorted(self.fov_hist)
        n = len(h)
        med = h[n // 2] if n % 2 else (h[n // 2 - 1] * h[n // 2]) ** 0.5
        self.fov_k = max(lo, min(hi, self.fov_k * (med / self.fov_k) ** (0.5 if not self.fov_k_known else 0.3)))
        self.fov_k_known = True

    def _lat_to(self, seen):
        """Omlaag snel, omhoog voorzichtig: te laag geschat geeft wat achterlopen, te hoog geschat slingeren."""
        self.lat += (seen - self.lat) * (0.5 if seen < self.lat else 0.2)

    # --- sturen
    @staticmethod
    def _blend(per_frame, dt):
        """Gladstrijken per beeld bij Churchfront (~15 beelden/s) omgerekend naar de tijd tussen onze beelden,
        zodat het bij 8 detecties per seconde even snel reageert."""
        return 1.0 - (1.0 - per_frame) ** (dt / 0.07)

    def hold(self, now):
        """Stilstand (persoon kwijt, geen beeld, grens, van buitenaf). Geeft True als de camera draaide."""
        was = self.sent != 0
        self._set(now, 0)
        self.rate, self.panning = 0.0, False
        self.walk_dir = 0
        return was

    def forget(self):
        """Nieuwe persoon of een gat in het beeld: niets van de vorige beweging meenemen."""
        self.eye, self.last_x = None, None
        self.img_v = self.move = 0.0
        self.walk_dir = 0
        self.obs = []

    def _set(self, now, step):
        if step != self.sent:
            self.sent = step
            self.sent_log.append((now, step))
            del self.sent_log[:-40]

    def steer(self, now, x, x1, x2, frame, polls=None):
        """x = midden van de persoon in dit beeld, x1/x2 = linker- en rechterrand van zijn box, frame = volgkader
        {l, r, x}; alles als deel van de beeldbreedte. Geeft de snelheidsstap met teken (0 = stilstaan)."""
        l, r, tx = frame["l"], frame["r"], frame["x"]
        if self.last_x is None or now - self.last_x[1] > 0.6:
            self.eye, self.img_v, self.move = x, 0.0, 0.0
            dt_frame = 0.12
        else:
            dt = now - self.last_x[1]
            dt_frame = min(0.3, max(0.03, dt))
            self.eye += (x - self.eye) * self._blend(0.5, dt_frame)
            if dt > 0.02:
                self.img_v += ((x - self.last_x[0]) / dt - self.img_v) * self._blend(0.35, dt_frame)
        self.last_x = (x, now)
        self._measure(now, x, polls)

        # hoe snel hij echt loopt: zijn verschuiving in het beeld plus hoe snel de camera toen draaide
        cam = self._cam_rate(now, polls)
        self.move += ((self.img_v + cam) - self.move) * self._blend(0.2, dt_frame)
        d = 1 if self.move > self.walk_min else -1 if self.move < -self.walk_min else 0
        if d != self.walk_dir:
            self.walk_dir, self.walk_since = d, now
        walk = self.move if d != 0 and now - self.walk_since > 0.5 else 0.0

        # waar hij NU staat: waar het (achterlopende) beeld hem toont, min wat de camera sindsdien draaide,
        # plus wat hij zelf liep
        own = self.move * self.lat if (self.panning or walk != 0) else 0.0   # stilstaan en wiegen telt niet
        shift = max(-0.5, min(0.5, own - self._cam_shift(now, polls)))
        here = self.eye + shift
        x1, x2 = x1 + shift, x2 + shift
        ex = here - tx                     # rechts van de doelpositie: naar rechts draaien

        # randalarm: hoe dicht hij bij de beeldrand is waar hij heen gaat, 0 (ruim) tot 1 (raakt hem)
        w = x2 - x1
        gap = ((1 - x2) if ex > 0 else x1) if w < 0.5 else ((1 - here) if ex > 0 else here) - 0.1
        urgency = min(1.0, max(0.0, (0.2 - gap) / 0.2))

        # dode zone = het kader: pas bewegen als hij er (met zijn hele box) uit komt, loopt of de rand nadert
        if w >= (r - l) * 0.9:             # breder dan het kader (ver ingezoomd): op zijn midden letten
            dead = max(self.MIN_DEAD, (r - l) * 0.25)
            outside = abs(ex) > dead
        else:
            e1, e2 = here - w / 2, here + w / 2
            dead = max(self.MIN_DEAD, (tx - l - w / 2) if ex < 0 else (r - tx - w / 2))
            outside = (e1 < l or e2 > r) and abs(ex) > self.MIN_DEAD
        stop_zone = max(self.STOP_AT, dead * 0.5)
        if outside or walk != 0 or urgency > 0:
            self.panning = True
        elif abs(ex) < stop_zone and walk == 0:
            self.panning = False
        # loopt hij (volgens de schatting) de ene kant op maar staat hij al aan de andere kant van de doelpositie,
        # dan is de camera hem voorbij: zijn loopsnelheid telt dan steeds minder mee. Anders blijft de camera
        # doordraaien op een loopsnelheid die (deels) uit een verkeerd geschatte camerasnelheid komt.
        ff = walk
        if walk * ex < 0:
            ff = walk * max(0.0, 1.0 - abs(ex) / self.FADE)

        # gevraagde camerasnelheid (beeldbreedte/s): zijn eigen snelheid plus een zachte trek naar de
        # doelpositie (harder bij de rand). Optrekken begrensd, zodat een beweging rustig begint.
        k = self.k
        tab = [d / self.fov for d in self._table()]                # beeldbreedte/s per snelheidsstap
        top = self.max_speed if self.gain_known else min(self.max_speed, self.CAREFUL)
        top = min(top, len(tab) - 1)
        if self.panning:
            kp = min(2.5, min(1.6, self.CORRECTION * k) * (1 + 1.5 * urgency))
            # trek naar de doelpositie volgens de curve (standaard = recht evenredig: kp · ex)
            pull = kp * CURVE_SPAN * curve_at(self.curve, abs(ex) / CURVE_SPAN)
            want = ff + (pull if ex > 0 else -pull)
            accel = (16.0 if urgency > 0.3 else 8.0 * max(1.0, k)) * dt_frame
            decel = 16.0 * max(1.0, k) * dt_frame
            prev = self.rate
            lim = decel if abs(want) < abs(prev) or want * prev < 0 else accel
            self.rate = prev + max(-lim, min(lim, want - prev))
            self.rate = max(-tab[top], min(tab[top], self.rate))
        else:
            want = self.rate = 0.0
        # gevraagde snelheid → (gebroken) stap, via de tabel: met gelijke stappen is dit rate / snelheid per stap
        a = abs(self.rate)
        j = next((i for i in range(1, len(tab)) if tab[i] >= a), len(tab) - 1)
        frac = (j - 1) + (a - tab[j - 1]) / max(1e-9, tab[j] - tab[j - 1])
        raw = frac if self.rate >= 0 else -frac
        a = abs(raw)
        keep = self.sent != 0 and (self.sent > 0) == (raw > 0)     # loopt al die kant op: niet meteen stoppen
        # nog niet op de doelpositie en de gevraagde snelheid wijst erheen: minstens de kleinste stap, tot hij
        # in de stopzone is (anders bleef hij 'draaien' op stap 0 met een vaste afwijking, meetlog 13 dec 2026)
        toward = abs(ex) > stop_zone and raw * ex > 0
        if self.panning and (outside or toward) and a >= self.MIN_CORRECT:
            n = max(1, min(top, int(round(a))))
        elif a < (0.25 if keep else 0.5):
            n = 0
        elif keep and abs(a - abs(self.sent)) < 0.7:
            n = min(top, abs(self.sent))   # niet bij elk beeld een stapje op en neer: scheelt commando's
        else:
            n = max(1, min(top, int(round(a))))
        step = n if raw > 0 else -n
        if self.panning and n == 0 and outside and not self.uses_position():
            # wil draaien maar blijft onder de kleinste stap: de draaisnelheid is te hoog geschat
            if self._stuck is None:
                self._stuck = now
            elif now - self._stuck > 1.5:
                self.gain, self._stuck = max(0.1, self.gain * 0.8), now
        else:
            self._stuck = None
        self._set(now, step)
        self.dbg = {"x": here, "err": ex, "img_v": self.img_v, "move": self.move, "cam": cam, "want": want,
                    "fov": self.fov, "fov_k": self.fov_k, "gain": self.gain, "lat": self.lat, "step": step,
                    "pos": self.uses_position(), "urgency": urgency,
                    "panning": int(self.panning), "x1": x1, "x2": x2}
        return step


class TrackLog:
    """Meetlog van het volgen, één regel per bekeken beeld, om af te stellen: wat de tracker zag en deed.
    Zoals `TrackLog` in Churchfront Video. Puntkomma's en decimale komma's (met BOM), zodat het bestand in een
    Nederlandstalige Excel direct in kolommen opent. Gaat door na een herstart van de app; na MAX_LINES regels
    (ruim 2,5 uur volgen met twee camera's) schuift het bestand door naar `<naam>.1.csv` en begint een nieuw."""
    COLS = ("tijd;klok;camera;x;afwijking;beeld_v;persoon_v;camera_v;gewenst_v;beeldhoek;gain;vertraging;stap;rand;"
            "draait;box_links;box_rechts;positie;verstuurd;grens;detectie_ms;verwerking_ms;gebaar;"
            "x_ruw;personen;keus;beeld_leeftijd_ms;commando_ms;pan_ruw;pan_leeftijd_ms;zoom_ruw;sessie;"
            "kader_links;kader_rechts;kader_doel;uitsnede")
    HEAD = "\ufeff" + COLS + "\n"
    MAX_LINES = 150000
    RETRY = 30.0         # s wachten na een schrijffout (bestand open in Excel op Windows) voor we het opnieuw proberen

    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.f = None
        self.lines = 0
        self.failed_at = None

    @staticmethod
    def _num(v, digits):
        return ("%.*f" % (digits, v)).replace(".", ",")

    def _open(self):
        """Bestaand log van deze opzet voortzetten; een ander (ouder) formaat of een vol bestand schuift door."""
        lines, keep = 0, False
        try:
            with open(self.path, "r", encoding="utf-8-sig") as f:
                keep = f.readline().strip() == self.COLS
                lines = sum(1 for _ in f) if keep else 0
        except OSError:
            pass
        try:
            empty = os.path.getsize(self.path) == 0
        except OSError:
            empty = True
        if not empty and (not keep or lines >= self.MAX_LINES):
            old = os.path.splitext(self.path)[0] + ".1.csv"
            try:
                os.replace(self.path, old)
                keep, lines = False, 0
            except OSError:
                # vorige log staat open (Excel): niets weggooien, in het huidige bestand doorschrijven
                if not keep:
                    raise
                lines = 0         # pas na nog een vol bestand opnieuw proberen
        elif empty:
            keep, lines = False, 0
        self.f = open(self.path, "a" if keep else "w", encoding="utf-8", newline="")
        if not keep:
            self.f.write(self.HEAD)
        self.lines = lines

    def write(self, cam, d):
        if not self.path or not d:
            return
        n = self._num
        def opt(v, k):
            return "" if v is None else n(v, k)
        row = ";".join([n(time.time(), 3), time.strftime("%H:%M:%S"), str(cam).replace(";", " "), n(d["x"], 3),
                        n(d["err"], 3), n(d["img_v"], 3), n(d["move"], 3), n(d["cam"], 3), n(d["want"], 3),
                        n(d["fov"], 1), n(d["gain"], 2), n(d["lat"], 2), str(int(d["step"])), n(d["urgency"], 2),
                        str(int(d["panning"])), n(d["x1"], 3), n(d["x2"], 3), str(int(d["pos"])),
                        str(d.get("sent", "")), d.get("limit", ""), n(d.get("det_ms", 0), 0),
                        n(d.get("proc_ms", 0), 0), str(d.get("arm", 0)),
                        opt(d.get("x_raw"), 3), opt(d.get("people"), 0), d.get("pick", ""),
                        opt(d.get("frame_ms"), 0), opt(d.get("cmd_ms"), 0), opt(d.get("pan_raw"), 0),
                        opt(d.get("pan_ms"), 0), opt(d.get("zoom_raw"), 0), str(d.get("session", "")),
                        opt(d.get("frame_l"), 3), opt(d.get("frame_r"), 3), opt(d.get("frame_x"), 3),
                        opt(d.get("view"), 2)]) + "\n"
        with self.lock:
            if self.failed_at is not None and clock() - self.failed_at < self.RETRY:
                return
            try:
                if self.f is None or self.lines >= self.MAX_LINES:
                    if self.f:
                        self.f.close()
                        self.f = None
                    self._open()
                self.f.write(row)
                self.f.flush()
                self.lines += 1
                self.failed_at = None
            except OSError:
                # niet schrijfbaar (bv. open in Excel): het volgen gaat gewoon door, straks opnieuw proberen
                try:
                    if self.f:
                        self.f.close()
                except OSError:
                    pass
                self.f, self.failed_at = None, clock()


_LOGS = {}


def track_log(path):
    """Eén meetlog per bestand (alle camera's schrijven in hetzelfde)."""
    if not path:
        return None
    if path not in _LOGS:
        _LOGS[path] = TrackLog(path)
    return _LOGS[path]


# ---------------------------------------------------------------- samenvatting van één keer volgen
class SessionStats:
    """🧑 Samenvatting van één volgsessie (één keer volgen aan → uit, per camera), om te zien of het volgen per
    versie beter wordt. Dezelfde maten als `docs/tools/volg_test.py`, maar dan in de kerk gemeten:
    buiten = deel van de tijd dat het midden van de persoon buiten het volgkader staat, kwijt = (bijna) uit beeld
    (midden < 2 % of > 98 %), afw = gemiddelde afstand tot de doelpositie (beeldbreedte), omk = richtingwissels
    van de camera per minuut. Alles naar tijd gewogen (beelden komen niet precies gelijk binnen). Anoniem: geen
    beelden, namen of gezichten."""
    GAP = 1.0      # s: langer tussen twee beelden telt als 'geen beeld', niet als gemeten tijd

    def __init__(self, session):
        self.session = session
        self.t0 = clock()
        self.started = time.time()
        self.last = None
        self.n = 0
        self.secs = 0.0          # tijd met een bekeken beeld
        self.seen = 0.0          # waarvan met de persoon in beeld
        self.out = self.lost = self.err = 0.0
        self.top = 0.0           # tijd op de hoogste snelheidsstap
        self.pos = 0.0           # tijd dat de regelaar met de gemeten camerapositie rekende
        self.fov = 0.0           # beeldhoek × tijd
        self.people = 0.0        # aantal personen × tijd
        self.det = self.frame_age = 0.0
        self.cmd_sum, self.cmd_n = 0.0, 0
        self.cmds = self.rev = 0
        self.switches = self.waits = self.unsure = self.arm = 0
        self.last_dir = 0
        self.sent = None
        self.top_step = 1

    def frame(self, now, cx=None, fc=None, dbg=None, sent=None, people=0, note="", det_ms=0.0,
              frame_ms=None, cmd_ms=None, top=1):
        """Eén bekeken beeld; cx = midden van de gevolgde persoon (beeldbreedte) of None als hij niet gezien is."""
        dt = 0.0 if self.last is None else now - self.last
        self.last = now
        if dt > self.GAP:
            dt = 0.0
        self.n += 1
        self.secs += dt
        self.det += det_ms
        self.people += people * dt
        self.top_step = top
        if frame_ms is not None:
            self.frame_age += frame_ms
        if cmd_ms is not None:
            self.cmd_sum += cmd_ms
            self.cmd_n += 1
        if note == "wissel":
            self.switches += 1
        elif note == "wacht":
            self.waits += 1
        elif note == "twijfel":
            self.unsure += 1
        if cx is not None and fc:
            self.seen += dt
            self.out += dt * (cx < fc["l"] or cx > fc["r"])
            self.lost += dt * (cx < 0.02 or cx > 0.98)
            self.err += dt * abs(cx - fc["x"])
        if dbg:
            self.fov += dt * float(dbg.get("fov") or 0)
            self.pos += dt * bool(dbg.get("pos"))
            self.arm += int(dbg.get("arm") or 0)
        if sent is not None and sent != "?" and sent != self.sent:
            self.cmds += 1
            d = (sent > 0) - (sent < 0)
            if d and self.last_dir and d != self.last_dir:
                self.rev += 1
            self.last_dir = d or self.last_dir
            self.sent = sent
        if sent not in (None, "?") and abs(sent) >= top:
            self.top += dt

    def summary(self, ctrl=None, extra=None):
        """Samenvatting als dict (getallen afgerond); `extra` = instellingen (versie, afstelling, …)."""
        total = clock() - self.t0
        sec, seen = max(self.secs, 1e-6), max(self.seen, 1e-6)
        mins = max(self.secs / 60.0, 1e-6)

        def pct(v, of):
            return round(100.0 * v / of, 1)
        out = {"sessie": self.session, "start": int(self.started), "duur_s": round(total, 1),
               "gemeten_s": round(self.secs, 1), "beelden": self.n,
               "fps": round(self.n / max(total, 1e-6), 2),
               "geen_beeld_pct": pct(max(0.0, total - self.secs), max(total, 1e-6)),
               "in_beeld_pct": pct(self.seen, sec),
               "buiten_pct": pct(self.out, seen), "kwijt_pct": pct(self.lost, seen),
               "afwijking": round(self.err / seen, 3),
               "omk_min": round(self.rev / mins, 2), "cmd_min": round(self.cmds / mins, 2),
               "max_stap_pct": pct(self.top, sec), "positie_pct": pct(self.pos, sec),
               "beeldhoek": round(self.fov / sec, 1) if self.fov else None,
               "personen": round(self.people / sec, 2),
               "wissels": self.switches, "wacht": self.waits, "twijfel": self.unsure, "gebaar": self.arm,
               "detectie_ms": round(self.det / max(self.n, 1), 1),
               "beeld_leeftijd_ms": round(self.frame_age / max(self.n, 1), 1),
               "commando_ms": round(self.cmd_sum / self.cmd_n, 1) if self.cmd_n else None}
        if ctrl is not None:
            out.update({"gain": round(ctrl.gain, 3), "vertraging": round(ctrl.lat, 2),
                        "gain_gemeten": bool(ctrl.gain_known), "uit_geheugen": bool(ctrl.from_memory),
                        "graden_per_stap": {str(k): round(v, 2) for k, v in sorted(ctrl.spd.items())}})
        if extra:
            out.update(extra)
        return out


# ---------------------------------------------------------------- tracker per camera
class CameraTracker(threading.Thread):
    """Volgt één persoon met één camera: beeld → personen → de juiste vasthouden (`Identity`) → pan sturen
    (`PanFollower`). Elke handbediening, preset of home op die camera stopt het volgen (dat doet de server)."""
    STALE = 0.6          # s zonder nieuw beeld -> pan stoppen (nooit doordraaien op oude beelden)
    LOST_STOP = 0.6      # s zonder doel -> pan stoppen
    LOST_AUTO = 6.0      # s zonder (automatisch gekozen) doel -> nieuw doel mogen kiezen; een aangeklikt doel blijft
    MIN_HEIGHT = 0.10    # kleinere personen (ver weg in een totaalshot) negeren
    # 🧑 Uitsnede (14 dec 2026, meetlogs: 4–6,7 detecties/s i.p.v. 8, 140–235 ms per detectie, met twee camera's
    # trager omdat ze de detector delen): zolang hij net gezien is, 2 van de 3 beelden alleen een strook rond
    # hem op CROP_SIZE (~40 % sneller dan het hele beeld op 416, en een persoon van ~18 % van de beeldhoogte
    # wordt dan nog gevonden). Elk derde beeld, en altijd bij zoeken/kwijt/aanklikken, het hele beeld.
    CROP_EVERY = 3       # 1 op de 3 beelden het hele beeld
    CROP_HALF = 0.25     # minimale halve breedte van de strook (deel van de beeldbreedte)
    CROP_MAX = 0.8       # breder dan dit: dan gewoon het hele beeld
    PICK_NEAR = 0.55     # aangeklikt: zo verschillend mag hij er hooguit uitzien als hij nog op die plek staat
    PICK_ANY = 0.38      # … en zo verschillend als hij ergens anders in het beeld staat
    PICK_WAIT = 20.0     # s zoeken naar een aangeklikte persoon voor we het opgeven
    GALLERY = 6          # beelden van het uiterlijk van de gevolgde persoon
    FACE_EVERY = 0.4     # s tussen gezichtscontroles tijdens het volgen (gezichten zoeken kost wat rekenkracht)
    REACH_BASE, REACH_W = 0.1, 0.6   # zoekstraal per beeld: 0,1 + 0,6 × zijn breedte (+ tijd weg, + draaien)
    SWITCH_HOLD = 1.0    # s dat een ander elk beeld beter moet passen voordat we van persoon wisselen
    FACE_ALONE = 1.2     # … zolang hij de enige in beeld is en zijn kleding het bevestigt (scheelt rekenkracht)
    FACE_HOLD = 2.5      # s na de laatste herkenning: nog 'gezicht herkend', daarna 'op kleding'
    FACE_GALLERY = 4     # vingerafdrukken van het gezicht (het aangeklikte blijft, de rest zijn de nieuwste)
    # max. detecties per seconde (per camera): standaard 8, genoeg om een spreker te volgen en scheelt CPU/GPU
    # t.o.v. elk beeld (25/s); instelbaar per camera (tune.fps) of met PTZ_TRACK_FPS
    MAX_FPS = DEFAULT_TUNE["fps"]

    def __init__(self, cam, url, detector, send, on_status, settings):
        super().__init__(daemon=True)
        self.cam = cam
        self.cam_id = (cam or {}).get("id")
        self.detector = detector
        self.send = send                # send(action, args) -> camera
        self.on_status = on_status      # on_status(dict)
        self.grabber = FrameGrabber(url)
        tune = norm_tune(settings.get("tune"))
        self.invert = bool(settings.get("invert", False))
        self.zoom_max = settings.get("zoom_max") or 16384
        self.ctrl = PanFollower(max_speed=settings.get("max_speed", 6), tune=tune, learned=settings.get("learned"))
        self.core = Core()
        self.switch = None         # (x, sinds) van een ander die beter lijkt te passen (zie _steady)
        self.pick_note = ""        # meetlog: "", "twijfel", "wacht" (wissel tegengehouden), "wissel"
        self.cmd_ms = None         # meetlog: duur van het laatst verstuurde commando
        self.session = os.urandom(4).hex()     # sessie-id (meetlog-kolom `sessie`, samenvatting)
        self.stats = SessionStats(self.session)
        self.MAX_FPS = tune["fps"]
        self.frame_cfg = norm_frame(settings.get("frame") or DEFAULT_FRAME)
        self.log = track_log(settings.get("log"))
        self.lock = threading.Lock()
        self.ctrl_lock = threading.RLock()   # de regelaar wordt ook vanuit de CameraPoller-thread stilgezet (grens)
        self.running = True
        self.halt_on_exit = True
        self.retry_at = 0.0       # een mislukt commando niet vaker dan eens per seconde opnieuw sturen
        self.target = None        # x van het doel in het laatste beeld waarin hij gezien is
        self.box = None           # laatste box van het doel (cx, cy, w, h)
        self.gallery = []         # hoe hij eruitziet: de eerste `anchors` blijven, de rest zijn de nieuwste
        self.anchors = 1
        self.gallery_at = 0.0
        self.own = None           # hoeveel zijn eigen uiterlijk van beeld tot beeld verschilt
        self.others = None        # hoe verschillend de mensen om hem heen eruitzien
        self.alone_since = None   # sinds wanneer hij de enige in de buurt is (dan is leren veilig)
        self.view = (0.0, 1.0)    # welk deel van de beeldbreedte de detector dit beeld zag (uitsnede)
        self.view_n = 0
        self.view_crop = 0        # aantal beelden op een uitsnede (sessiesamenvatting)
        self.crops = getattr(detector, "crops", getattr(detector, "kind", "") in ("yolox", "yolo")) and \
            os.environ.get("PTZ_TRACK_CROP", "1") != "0"
        self.sure_seen = 0.0      # wanneer zijn uiterlijk het voor het laatst bevestigde
        self.picked = False       # doel is aangeklikt (blijft, ook als hij even weg is)
        self.pending = None       # (cx, hist, sinds, gezicht) aangeklikte persoon die we nog moeten vinden
        self.faces = settings.get("faces")   # Faces (gedeeld) of None
        self.face_refs = []       # vingerafdrukken van zijn gezicht; [0] = van het aanklikken. Alleen in het geheugen
        self.face_seen = 0.0      # wanneer zijn gezicht het voor het laatst bevestigde
        self.face_at = 0.0        # laatste gezichtscontrole
        self.face_add = 0.0
        self.face_state = None    # 'seen' / 'cloth' / None (geen gezicht aangeklikt)
        self.last_seen = 0.0
        self.status = ""
        self.problem = False      # staat de huidige status voor een fout (rood in de UI)?
        self.fps = 0.0
        self.sent = None          # laatst verzonden (richting, snelheid) of None = staat stil
        self.at_limit = None      # 'left'/'right' als we tegen een grens staan
        self.poller = None
        if settings.get("read_pan"):
            rp = settings["read_pan"]
            self.poller = CameraPoller(rp, norm_limits(settings.get("limits")), self._guard_block,
                                       read_zoom=getattr(rp, "zoom", None))
        pick = settings.get("pick")
        if pick:
            self.pick(*pick)

    # --- bediening vanuit de server
    def set_frame(self, frame):
        with self.lock:
            self.frame_cfg = norm_frame(frame)

    def set_tune(self, tune):
        tune = norm_tune(tune)
        with self.ctrl_lock:
            self.ctrl.set_tune(tune)
        with self.lock:
            self.MAX_FPS = tune["fps"]

    def forget_learned(self):
        """Draairichting en -snelheid opnieuw meten (op verzoek, bv. andere camera of anders opgehangen)."""
        with self.ctrl_lock:
            c = self.ctrl
            c.sign, c._votes, c.spd, c.from_memory = 0, 0, {}, False
            c.gain, c.gain_known = 1.0, False
            c.fov_k, c.fov_k_known, c.fov_hist = 1.0, False, []
            c.fov = c.zoom_fov
            if self.cam_id:
                LEARNED.pop(self.cam_id, None)
        self._status(self.status, force=True)

    def set_limits(self, limits):
        if self.poller:
            self.poller.set_limits(norm_limits(limits))

    def pan(self):
        """Laatst gelezen panpositie van de camera, of None."""
        return self.poller.pan if self.poller else None

    def _guard_block(self, direction):
        """Vanuit de CameraPoller: draaien we die kant op, dan nu stoppen."""
        if self.running and self.sent and self.sent != "?" and self.sent[0] == direction:
            self.at_limit = direction
            with self.ctrl_lock:
                self.ctrl.hold(clock())
                self._cmd(0)

    def pick(self, cx, hist, face=None):
        """Volg deze persoon (aangeklikt in een beeld van zojuist); face = vingerafdruk van zijn gezicht."""
        with self.lock:
            self.pending = (float(cx), hist, clock(), face)
            self.picked = True
        self._status("zoekt gekozen persoon", force=True)

    def release(self):
        """Terug naar automatisch: de grootste persoon in beeld."""
        with self.lock:
            self.pending = None
            self.picked = False
            self._drop()
        self._status("zoekt persoon", force=True)

    def _drop(self):
        self.target, self.box, self.switch = None, None, None
        self.gallery, self.own, self.others, self.alone_since = [], None, None, None
        self.face_refs, self.face_seen = [], 0.0

    def target_box(self):
        """Box van het huidige doel als het net gezien is, anders None."""
        return self.box if self.box and clock() - self.last_seen < 1.0 else None

    def _status(self, status, force=False, problem=False, detail=""):
        """problem=True → de UI toont dit als fout (rood), niet als gewone voortgang."""
        if self.sent == "?" and not problem:
            if not force:
                return            # besturing mislukt: de fout blijft staan tot een commando weer aankomt
            status, problem = self.status, self.problem
        if status != self.status or problem != self.problem or force:
            self.status, self.problem = status, problem
            c = self.ctrl
            # waarom de regelaar niet met de camerapositie rekent (dan volgt hij op schatting: minder strak)
            guess = ""
            if not self.poller:
                guess = "camerapositie lezen staat uit"
            elif self.poller.error:
                guess = "camerapositie niet te lezen via VISCA"
            elif not c.fov_known and self.poller.zoom_error:
                guess = "zoom van de camera niet te lezen via VISCA"
            self.on_status({"status": status, "problem": problem, "detail": detail,
                            "fps": round(self.fps, 1), "detector": self.detector.kind,
                            "note": getattr(self.detector, "note", ""), "picked": self.picked,
                            "frame": self.frame_cfg, "guess": guess, "face": self.face_state,
                            "meas": {"lat": round(c.lat, 2), "gain": round(c.gain, 2), "fov": round(c.fov, 1),
                                     "pos": c.uses_position() and not guess, "known": c.gain_known,
                                     "mem": c.from_memory,
                                     # afwijking van de doelpositie nu (beeldbreedte), voor de stip in de curve
                                     "err": round(float(c.dbg.get("err", 0.0)), 3),
                                     "panning": bool(c.dbg.get("panning"))}})

    def _cmd(self, step):
        """Snelheidsstap met teken (commando-ruimte: positief = rechts) naar de camera; alleen bij verandering."""
        direction = "stop" if not step else "right" if step > 0 else "left"
        new = None if direction == "stop" else (direction, abs(int(step)))
        if direction != "stop" and not self.running:
            return  # gestopt terwijl we detecteerden: geen nieuwe beweging meer sturen
        if direction != "stop" and self.poller and self.poller.blocked(direction):
            # grens: niet verder die kant op (de persoon mag dan uit het kader lopen)
            self.at_limit = direction
            with self.ctrl_lock:
                self.ctrl.hold(clock())
            new = None
        elif direction != "stop":
            self.at_limit = None
        if new == self.sent:
            return
        if self.sent == "?" and clock() < self.retry_at:
            return                # vorige commando mislukte: niet bij elk beeld opnieuw proberen
        self.sent = new
        t_cmd = clock()
        try:
            if new is None:
                self.send("stop", {})
            else:
                self.send("move", {"dir": new[0], "pan": new[1], "tilt": 1})
            self.cmd_ms = (clock() - t_cmd) * 1000      # hoe lang de camera over het antwoord deed (meetlog)
        except Exception as e:  # noqa: BLE001
            self.cmd_ms = (clock() - t_cmd) * 1000
            # niet aangekomen: we weten niet wat de camera doet, dus het volgende commando (ook een stop)
            # gaat hoe dan ook opnieuw de deur uit
            self.sent, self.retry_at = "?", clock() + 1.0
            self._status(f"camera-fout: {e}", problem=True)

    def _learn(self, look, cands, i, sure, reach, gone, now):
        """Leert hoe de gevolgde persoon eruitziet, alleen van beelden waarin zeker is wie hij is: zijn
        uiterlijk bevestigde het, of hij is al een seconde de enige in de buurt. Twee mensen die elkaar
        kruisen leren hem dus nooit de verkeerde aan."""
        last = self.box
        if last is not None and not (self.view[0] <= last[0] - reach * 1.5 and last[0] + reach * 1.5 <= self.view[1]):
            alone = self.alone_since is not None   # uitsnede ziet niet de hele buurt: niets nieuws over 'alleen'
        else:
            alone = sum(1 for c in cands if c[0] < reach * 1.5) == 1
        if not alone:
            self.alone_since = None
        elif self.alone_since is None:
            self.alone_since = now
        settled = gone < 0.7 and self.alone_since is not None and now - self.alone_since > 1
        if not (sure or settled):
            return
        self.sure_seen = now
        if look is None:
            return
        d = cands[i][1]
        if d is not None:
            self.own = d if self.own is None else self.own + (d - self.own) * 0.2
        if sure:
            for j, c in enumerate(cands):
                if j != i and c[0] < reach * 1.5 and c[1] is not None:
                    self.others = c[1] if self.others is None else self.others + (c[1] - self.others) * 0.2
        if now - self.gallery_at <= 0.7:
            return
        self.gallery_at = now
        if len(self.gallery) >= self.GALLERY and len(self.gallery) > self.anchors:
            del self.gallery[self.anchors]
        if len(self.gallery) < self.GALLERY:
            self.gallery.append(look)

    def _steady(self, choice, people, cands, reach, now, by_face=False):
        """Niet zomaar van persoon wisselen. Staat er iemand op de plek waar hij net was (de voortzetting) en
        wijst uiterlijk of gezicht een ander aan, dan wisselen we pas als dat `SWITCH_HOLD` s lang elk beeld zo
        is (een beeld zonder bewijs, bv. tussen twee gezichtscontroles, telt niet tegen). Een tweeling die af en toe beter lijkt (dezelfde spreker op een ledscherm: meetlog 9 dec 2026,
        36 sprongen in 15 min, heen en terug binnen 1 s) laat de camera zo niet meer schokken."""
        if not choice:
            self.switch = None
            return choice
        near = [k for k in range(len(people)) if cands[k][0] < reach]
        stay = min(near, key=lambda k: cands[k][0]) if near else None
        i = choice[0]
        if stay is None:
            self.switch = None
            return choice
        # 🧑 alleen vasthouden als de voortzetting hém kan zijn (14 dec 2026, volg_sim: rood liep langs de
        # stilstaande groen, de camera bleef bij groen staan en rood liep uit beeld). Bij de tweeling op het
        # ledscherm lijkt de voortzetting op hem; iemand die er duidelijk anders uitziet houden we niet vast.
        lim = Identity.limit(self.own, self.others)
        ds = cands[stay][1]
        if i != stay and lim is not None and ds is not None and ds > lim * 1.3:
            self.switch = None
            return choice
        if i == stay:
            # bevestigd dat hij het is: wisselen gaat niet door. Wees het gezicht een ander aan, dan telt alleen
            # een gezicht als tegenbewijs (kleding zegt minder)
            if choice[1] and (by_face or not (self.switch and self.switch[2])):
                self.switch = None
            return choice
        x = people[i][0]
        if self.switch and abs(self.switch[0] - x) < 0.15:
            if now - self.switch[1] >= self.SWITCH_HOLD:
                self.switch = None
                self.pick_note = "wissel"
                return choice                       # al een tijd duidelijk de ander: dan toch wisselen
            self.switch = (x, self.switch[1], self.switch[2] or by_face)
        else:
            self.switch = (x, now, by_face)
        self.pick_note = "wacht"
        return stay, False                          # intussen bij de voortzetting blijven (niet van leren)

    def _begin(self, p, look, now, anchor=None, face=None):
        """Nieuw doel: niets van het vorige meenemen."""
        self._drop()
        self.gallery = [g for g in (anchor, look) if g is not None]
        if face is not None:
            self.face_refs, self.face_seen, self.face_add = [face], now, now
        self.anchors = 1
        self.gallery_at = self.sure_seen = now
        self.ctrl.forget()
        return p

    def _face_sims(self, frame, people, idx, refs=None):
        """Gezicht van persoon idx[k] vergelijken met zijn vingerafdrukken: {index: (cosinus, vingerafdruk)}.
        Hooguit 4 personen per keer (de dichtstbijzijnde eerst)."""
        out, refs = {}, refs if refs is not None else self.face_refs
        if not (self.faces and self.faces.ok and refs):
            return out
        for i in idx[:4]:
            f = self.faces.feature(frame, self.faces.find(frame, people[i]))
            if f is not None:
                out[i] = (max(self.faces.match(f, r) for r in refs), f)
        return out

    def _face_learn(self, f, sim, now):
        """Een duidelijk herkend gezicht onthouden (andere kant, ander licht); het aangeklikte blijft."""
        self.face_seen = now
        if f is not None and sim >= FACE_SAME + 0.1 and now - self.face_add > 2.0:
            self.face_add = now
            if len(self.face_refs) >= self.FACE_GALLERY:
                del self.face_refs[1]
            self.face_refs.append(f)

    def _view(self, now):
        """Welk deel van de beeldbreedte de detector dit beeld krijgt: (links, rechts), of None = het hele beeld."""
        self.view_n += 1
        if not self.crops or self.box is None or self.target is None or self.view_n % self.CROP_EVERY == 0:
            return None
        with self.lock:
            if self.pending is not None:
                return None
        gone = now - self.last_seen
        if gone > 0.3:
            return None
        cx, w = self.box[0], self.box[2]
        half = max(self.CROP_HALF, w * 1.5 + 0.1 + abs(self.ctrl.rate) * 0.3)
        if half * 2 >= self.CROP_MAX:
            return None
        a, b = cx - half, cx + half
        if a < 0:
            a, b = 0.0, half * 2
        if b > 1:
            a, b = 1 - half * 2, 1.0
        return a, b

    def _detect(self, frame, now):
        """Personen zoeken, in het hele beeld of in een strook rond de gevolgde persoon (zie CROP_EVERY).
        Boxen altijd in coördinaten van het hele beeld."""
        v = self._view(now)
        if v is None:
            self.view = (0.0, 1.0)
            return self.detector.detect(frame)
        self.view_crop += 1
        w = frame.shape[1]
        x0, x1 = int(v[0] * w), int(round(v[1] * w))
        self.view = (x0 / w, x1 / w)
        cw = (x1 - x0) / w
        out = []
        for cx, cy, bw, bh, sc in self.detector.detect(frame[:, x0:x1], small=True):
            l, r = cx - bw / 2, cx + bw / 2
            # afgesneden door de rand van de strook (niet van het beeld): een half mens, niet meetellen
            if (l <= 0.005 and x0 > 0) or (r >= 0.995 and x1 < w):
                continue
            out.append((self.view[0] + cx * cw, cy, bw * cw, bh, sc))
        return out

    def _pick(self, people, frame, now):
        people = [p for p in people if p[3] > self.MIN_HEIGHT]
        if not people:
            if self.target is not None and not self.picked and now - self.last_seen > self.LOST_AUTO:
                self._drop()
            return None
        looks = [appearance(frame, p) for p in people]
        with self.lock:
            pending, fc = self.pending, self.frame_cfg
        if pending:
            cx, hist, since, face = pending
            if face is not None and self.faces and self.faces.ok:
                # gezicht aangeklikt: wie dat gezicht heeft, waar hij ook staat
                sims = self._face_sims(frame, people, sorted(range(len(people)), key=lambda k: abs(people[k][0] - cx)),
                                       refs=[face])
                if sims:
                    i = max(sims, key=lambda k: sims[k][0])
                    if sims[i][0] >= FACE_SAME:
                        with self.lock:
                            self.pending = None
                        return self._begin(people[i], looks[i], now, anchor=hist, face=face)
            # beeld van het aanklikken is van zojuist: plek telt mee, uiterlijk het zwaarst
            ds = [distance(hist, h) for h in looks]
            i = min(range(len(people)), key=lambda k: (0.5 if ds[k] is None else ds[k]) + abs(people[k][0] - cx) * 1.5)
            p, d = people[i], ds[i]
            ok = (d is None and abs(p[0] - cx) <= 0.2) if d is None or hist is None else \
                (abs(p[0] - cx) <= 0.35 and d <= self.PICK_NEAR) or d <= self.PICK_ANY
            if ok:
                with self.lock:
                    self.pending = None
                return self._begin(p, looks[i], now, anchor=hist, face=face)
            if now - since > self.PICK_WAIT:
                with self.lock:
                    self.pending, self.picked = None, False
            return None
        if self.target is not None and self.box is not None:
            # dezelfde persoon vasthouden: op waar hij was en op hoe hij eruitziet
            last, gone = self.box, now - self.last_seen
            # hoe ver hij sinds het vorige beeld gekomen kan zijn: naar zijn breedte (bij Churchfront de grootste
            # maat, maar ingezoomd is een box hoog en viel zo iemand op een halve beeldbreedte afstand er ook in,
            # bv. dezelfde spreker op een ledscherm: meetlog 9 dec 2026), plus wat de camera intussen draaide
            spin = abs(self.ctrl.rate) * min(gone, 0.5)
            reach = min(0.5, self.REACH_BASE + last[2] * self.REACH_W + gone * 0.15 + spin)
            reach_face = min(0.5, 0.2 + max(last[2], last[3]) * 0.6 + gone * 0.15 + spin)   # gezicht: ruimer zoeken
            cands = [(((p[0] - last[0]) ** 2 + (p[1] - last[1]) ** 2) ** 0.5,
                      distance(h, self.gallery) if self.gallery else None) for p, h in zip(people, looks)]
            choice = Identity.choose(cands, reach, gone, self.own, self.others, now - self.sure_seen)
            # gezicht: sterker bewijs dan kleding. Elke FACE_EVERY s, en meteen als het uiterlijk twijfelt
            every = self.FACE_ALONE if len(people) == 1 and choice and choice[1] else self.FACE_EVERY
            by_face = False
            if self.face_refs and (now - self.face_at > every or not choice or not choice[1]):
                self.face_at = now
                near = sorted((k for k in range(len(people)) if cands[k][0] < reach_face * 1.5), key=lambda k: cands[k][0])
                sims = self._face_sims(frame, people, near)
                if sims:
                    k = max(sims, key=lambda j: sims[j][0])
                    sim, f = sims[k]
                    if sim >= FACE_SAME:
                        self._face_learn(f, sim, now)
                        choice, by_face = (k, True), True   # zijn gezicht: dat is hem (ook als de kleding iets anders zei)
                    elif choice and choice[0] in sims and sims[choice[0]][0] <= FACE_OTHER and len(near) > 1:
                        choice = (choice[0], False)    # duidelijk een ander gezicht: niet van leren
            self.pick_note = ""
            choice = self._steady(choice, people, cands, reach, now, by_face)
            if choice:
                i, sure = choice
                if not sure and not self.pick_note:
                    self.pick_note = "twijfel"   # niet zeker wie het is (meetlog)
                self._learn(looks[i], cands, i, sure, reach, gone, now)
                return people[i]
            if not self.picked and gone > self.LOST_AUTO:
                self._drop()                 # automatisch doel opgeven: hierna nieuw kiezen
            return None
        # nieuw doel: de grootste persoon (meestal de spreker vooraan), liefst binnen het kader,
        # bij gelijkspel het dichtst bij de doelpositie
        i = max(range(len(people)), key=lambda k: (fc["l"] <= people[k][0] <= fc["r"], round(people[k][3], 1),
                                                    -abs(people[k][0] - fc["x"])))
        return self._begin(people[i], looks[i], now)

    def _steer(self, hit, now):
        """Persoon → snelheidsstap. Hangt de camera ondersteboven (`invert`), dan spiegelen we het beeld,
        zodat de regelaar altijd in commando's rekent (positief = commando rechts)."""
        with self.lock:
            fc = self.frame_cfg
        x, w = hit[0], hit[2]
        x, x1, x2 = self.core(x - w / 2, x + w / 2, now)   # zonder zijn armen
        if self.invert:
            x, x1, x2 = 1 - x, 1 - x2, 1 - x1
            fc = {"l": 1 - fc["r"], "r": 1 - fc["l"], "x": 1 - fc["x"]}
        polls = None
        with self.ctrl_lock:
            if self.poller:
                polls, zoom = self.poller.recent()
                self.ctrl.observe(polls, zoom, self.zoom_max)
            step = self.ctrl.steer(now, x, x1, x2, fc, polls)
            dbg = self.ctrl.dbg
            if dbg is not None:
                dbg["arm"] = 1 if self.core.active else 0
            lr = self.ctrl.learned()      # alleen echt gemeten (zonder positie zit de zoom in `gain`)
            if lr and self.cam_id:
                LEARNED[self.cam_id] = lr
        return step, dbg

    def _sent_signed(self):
        """Wat er nu naar de camera gaat als stap met teken in commando-ruimte (zoals `stap`), of '?' (mislukt)."""
        sent = self.sent
        v = "?" if sent == "?" else 0 if not sent else (sent[1] if sent[0] == "right" else -sent[1])
        if self.invert and isinstance(v, int):
            v = -v
        return v

    def summary(self, extra=None):
        """Samenvatting van deze volgsessie (SessionStats) met de afstelling erbij."""
        with self.ctrl_lock:
            c = self.ctrl
            tune = {"snelheid": c.k, "loopdrempel": c.walk_min, "curve": (c.curve or {}).get("mode"),
                    "max_stap": c.max_speed, "detecties_max": self.MAX_FPS}
            s = self.stats.summary(c, dict(extra or {}))
        fc = self.frame_cfg
        s.update({"afstelling": tune, "kader_breedte": round(fc["r"] - fc["l"], 3), "kader_x": round(fc["x"], 3),
                  "detector": getattr(self.detector, "kind", ""), "aangeklikt": bool(self.picked),
                  "gezicht": bool(self.face_refs), "grenzen": bool(self.poller and self.poller.limits),
                  "uitsnede_pct": round(100 * self.view_crop / self.view_n, 1) if self.view_n else 0})
        return s

    def _log(self, dbg, timing, raw=None):
        """Regel in het meetlog, ná het commando: met wat er echt verstuurd is (een grens kan het tegenhouden)
        en hoe lang detectie en verwerking duurden."""
        if not self.log or not dbg:
            return
        d = dict(dbg)
        d["sent"] = self._sent_signed()
        d["session"] = self.session
        lim = self.at_limit if self.at_limit and self.poller and self.poller.blocked(self.at_limit) else None
        d["limit"] = "" if not lim else "links" if lim == "left" else "rechts"
        d["det_ms"], d["proc_ms"] = timing
        with self.lock:
            fc = self.frame_cfg
        # 🧑 kader zoals ingesteld (14 dec 2026: nodig om sessies te vergelijken) en hoe breed de uitsnede was
        d["frame_l"], d["frame_r"], d["frame_x"] = fc["l"], fc["r"], fc["x"]
        d["view"] = None if self.view == (0.0, 1.0) else self.view[1] - self.view[0]
        d.update(raw or {})
        if self.poller:
            polls, zoom = self.poller.recent()
            if polls:
                d["pan_raw"], d["pan_ms"] = polls[-1][1], (clock() - polls[-1][0]) * 1000
            d["zoom_raw"] = zoom
        self.log.write((self.cam or {}).get("name") or self.cam_id or "?", d)

    def _hold(self):
        with self.ctrl_lock:
            self.ctrl.hold(clock())
            self._cmd(0)

    def run(self):
        """De volglus, met opruimen wat er ook gebeurt: stopt de lus door een onverwachte fout, dan staat de
        camera stil, zijn beeld- en positielezer gestopt en toont de UI de fout (niet eeuwig *volgt*)."""
        crashed = None
        try:
            self._loop()
        except Exception as e:  # noqa: BLE001
            crashed = e
        finally:
            if crashed is not None or self.halt_on_exit:
                if crashed is not None and self.sent is not None:
                    self.sent = "?"                           # hoe dan ook een stop sturen
                self.retry_at = 0.0       # de laatste stop wacht niet op de pauze na een mislukt commando
                try:
                    self._hold()
                except Exception:  # noqa: BLE001
                    pass
            self.running = False
            self.grabber.stop()
            if self.poller:
                self.poller.stop()
            if crashed is not None:
                try:
                    if ON_CRASH:
                        ON_CRASH(crashed)          # 🧑 statistiek (alleen soort + plek in de code)
                except Exception:  # noqa: BLE001
                    pass
                try:
                    self._status(f"volgen gestopt door een fout: {crashed}", force=True, problem=True,
                                 detail=f"{type(crashed).__name__}: {crashed}")
                except Exception:  # noqa: BLE001
                    pass

    def _loop(self):
        self.grabber.start()
        if self.poller:
            self.poller.start()
        self._status("verbinden…")
        last_ts, frames, t0, last_det = 0.0, 0, clock(), 0.0
        started = clock()
        while self.running:
            wait = last_det + 1.0 / self.MAX_FPS - clock()
            if wait > 0:
                time.sleep(min(wait, 0.2))
                continue
            frame, ts = self.grabber.latest()
            age = clock() - ts
            if frame is None or age > self.STALE:
                self._hold()                 # beeld valt weg: meteen stilstaan
                # fout pas tonen (en loggen) als het echt mis is: niet bij het verbinden of een hapering
                if self.grabber.error or (age > 1.5 if frame is not None else clock() - started > 4.0):
                    self._status(self.grabber.error or "geen beeld van de camera",
                                 problem=True, detail=self.grabber.error_detail)
                time.sleep(0.1)
                continue
            if ts == last_ts:
                time.sleep(0.01)
                continue
            last_ts = ts
            last_det = clock()
            try:
                people = self._detect(frame, last_det)
                det_ms = (clock() - last_det) * 1000
            except Exception as e:  # noqa: BLE001
                self._hold()
                self._status(f"detectiefout: {e}", problem=True)
                time.sleep(0.5)
                continue
            if not self.running:
                break
            frames += 1
            if clock() - t0 >= 2:
                self.fps = frames / (clock() - t0)
                frames, t0 = 0, clock()
                self._status(self.status, force=True)

            now = clock()
            hit = self._pick(people, frame, now)
            fs = None if not self.face_refs else "seen" if now - self.face_seen < self.FACE_HOLD else "cloth"
            if fs != self.face_state:
                self.face_state = fs
                self._status(self.status, force=True)
            if hit:
                if now - self.last_seen > self.LOST_STOP:
                    self.ctrl.forget()       # even weg geweest: niet doorrekenen met de oude beweging
                self.target = hit[0]
                self.last_seen = now
                self.box = tuple(float(v) for v in hit[:4])
                step, dbg = self._steer(hit, now)
                self.cmd_ms = None
                with self.ctrl_lock:
                    self._cmd(step)
                raw = {"x_raw": hit[0], "people": sum(1 for p in people if p[3] > self.MIN_HEIGHT),
                       "pick": self.pick_note, "frame_ms": (clock() - ts) * 1000, "cmd_ms": self.cmd_ms}
                self._log(dbg, (det_ms, (clock() - last_det) * 1000 - det_ms), raw)
                self.stats.frame(now, hit[0], self.frame_cfg, dbg, self._sent_signed(), raw["people"],
                                 self.pick_note, det_ms, raw["frame_ms"], self.cmd_ms, self.ctrl.max_speed)
                base = "volgt gekozen persoon" if self.picked else "volgt"
                lim = self.at_limit if self.at_limit and self.poller and self.poller.blocked(self.at_limit) else None
                self._status(base + (f" · grens {'links' if lim == 'left' else 'rechts'} bereikt" if lim else ""))
            else:
                self.stats.frame(now, None, people=sum(1 for p in people if p[3] > self.MIN_HEIGHT),
                                 note=self.pick_note, det_ms=det_ms, sent=self._sent_signed(),
                                 top=self.ctrl.max_speed)
            if not hit and now - self.last_seen > self.LOST_STOP:
                self._hold()
                with self.lock:
                    waiting = self.pending is not None
                self._status("zoekt gekozen persoon" if waiting
                             else "gekozen persoon kwijt" if self.picked and self.target is not None
                             else "zoekt persoon")

    def stop(self, halt=True):
        """halt=False als er direct een ander commando (preset/handbediening) volgt."""
        self.halt_on_exit = halt
        self.running = False
