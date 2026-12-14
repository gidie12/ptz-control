"""Test van de volgmodule zonder camera, beeld of server: opruimen na een onverwachte fout, een mislukt
stop-commando opnieuw sturen, de meldingen in de status (guess, meas), het meetlog (formaat, doorgaan,
doorschuiven), de afstelling en het volgen op een aangeklikt gezicht. Draait in ~12 s; exit 1 bij een fout. Zie ook volg_test.py (de regelaar zelf).

    python docs/tools/tracker_test.py
"""
import sys, time, os, threading
import tempfile
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
TMP = tempfile.mkdtemp()
import numpy as np, tracker as T

class Grab:
    def __init__(self, url): self.error = self.error_detail = ""; self.on = True; self.stopped = False
    def start(self): pass
    def stop(self): self.stopped = True
    def latest(self): return (np.zeros((90, 160, 3), np.uint8), T.clock()) if self.on else (None, 0.0)
T.FrameGrabber = Grab
class Det:
    kind, note = "test", ""
    def __init__(self): self.x = 0.9
    def detect(self, f): return [(self.x, 0.5, 0.09, 0.5, 0.9)]
def mk(send, read_pan=None, **kw):
    st = []
    t = T.CameraTracker({"id": "c", "name": "Cam; 1"}, "x", Det(), send, st.append, dict({"max_speed": 6, "read_pan": read_pan}, **kw))
    return t, st
ok = True
def check(name, cond):
    global ok; ok &= bool(cond); print(("OK   " if cond else "FOUT ") + name, flush=True)

# 1. onverwachte fout in de lus: camera stopt, lezers stoppen, status = fout
sent = []
class RP:
    closed = False
    def __call__(self): return 100
    def zoom(self): return 0
    def close(self): RP.closed = True
t, st = mk(lambda a, args: sent.append((a, args)), read_pan=RP())
t.start(); time.sleep(1.2)
check("draait naar rechts (persoon rechts buiten het kader)", any(a == "move" and g["dir"] == "right" for a, g in sent))
check("alleen pan: tilt-snelheid 1, alleen left/right", all(a == "stop" or (g["dir"] in ("left", "right") and g["tilt"] == 1) for a, g in sent))
t._pick = lambda *a: 1 / 0
t.join(3)
check("thread gestopt na de fout", not t.is_alive())
check("stop gestuurd na de fout", sent and sent[-1][0] == "stop")
check("grabber en poller gestopt, VISCA dicht", t.grabber.stopped and not t.poller.running and (time.sleep(0.5) or RP.closed))
check("status = fout met melding", st[-1]["problem"] and "gestopt door een fout" in st[-1]["status"])
check("status heeft meas en guess", "meas" in st[-1] and st[-1]["guess"] == "")

# 2. mislukt stop-commando wordt herhaald
sent2, fail = [], {"n": 0}
def send2(a, args):
    if a == "stop" and fail["n"] < 2:
        fail["n"] += 1; raise OSError("time-out")
    sent2.append(a)
t, st = mk(send2); t.start(); time.sleep(1.0)
t.detector.detect = lambda f: []          # persoon weg -> stop
time.sleep(3.5)
check("stop mislukte 2×, daarna toch aangekomen", fail["n"] == 2 and sent2 and sent2[-1] == "stop")
t.stop(); t.join(2)

# 2b. move mislukt (time-out), direct daarna volgen uit: de laatste stop gaat toch de deur uit
sent3 = []
def send3(a, args):
    sent3.append(a)
    if a == "move": raise OSError("time-out")
t, st3 = mk(send3); t.start(); time.sleep(0.5)
t.stop(); t.join(3)
check("volgen uit direct na een mislukt commando: toch een stop", sent3 and sent3[-1] == "stop")

# 2c. besturing blijft mislukken: de fout blijft staan (geen wisselen fout/goed, dus geen volle log)
t, st4 = mk(lambda a, args: (_ for _ in ()).throw(OSError("401"))); t.start(); time.sleep(3.2)
t.stop(halt=False); t.join(3)
flips = sum(1 for x, y in zip(st4, st4[1:]) if x["problem"] != y["problem"])
check("besturing mislukt steeds: status blijft fout (%d wissels)" % flips, any(x["problem"] for x in st4) and flips <= 1)

# 3. zonder poller: guess-melding
t, st = mk(lambda a, g: None); t.start(); time.sleep(0.6); t.stop(); t.join(2)
check("zonder positielezer: guess gevuld", st[-1]["guess"] == "camerapositie lezen staat uit" and st[-1]["meas"]["pos"] is False)

# 4. zoom niet te lezen: guess na een paar seconden
class RP2(RP):
    def zoom(self): raise OSError("geen antwoord")
t, st = mk(lambda a, g: None, read_pan=RP2()); t.start(); time.sleep(2.6); t.stop(); t.join(2)
check("zoom onleesbaar: guess noemt de zoom", "zoom" in st[-1]["guess"] and st[-1]["meas"]["pos"] is False)

# 5. meetlog: formaat, doorgaan na herstart, doorschuiven, oud formaat
p, p1 = os.path.join(TMP, "volgen.csv"), os.path.join(TMP, "volgen.1.csv")
d = {"x": .5, "err": .01, "img_v": .1, "move": .2, "cam": .3, "want": .4, "fov": 58.0, "gain": 1.23, "lat": .45, "step": -3, "urgency": 0, "panning": 1, "x1": .4, "x2": .6, "pos": True}
L = T.TrackLog(p); L.write("Cam; 1", d); L.write("Cam; 1", d)
lines = open(p, encoding="utf-8-sig").read().splitlines()
check("meetlog: kop + 2 regels, puntkomma en decimale komma, BOM", len(lines) == 3 and lines[0] == T.TrackLog.COLS and open(p, "rb").read(3) == b"\xef\xbb\xbf" and ";1,23;0,45;-3;" in lines[1] and len(lines[1].split(";")) == len(lines[0].split(";")))
L.f.close()            # Windows: een open bestand kan niet doorgeschoven worden (de app heeft er maar een open)
L2 = T.TrackLog(p); L2.write("c", d)
check("meetlog gaat door na een herstart", len(open(p, encoding="utf-8-sig").read().splitlines()) == 4 and L2.lines == 3)
L2.f.close()
T.TrackLog.MAX_LINES = 5
L3 = T.TrackLog(p)
for _ in range(4): L3.write("c", d)
check("meetlog schuift door als het vol is", os.path.exists(p1) and len(open(p, encoding="utf-8-sig").read().splitlines()) == 3 and len(open(p1, encoding="utf-8-sig").read().splitlines()) == 6)
L3.f.close()
with open(p, "w") as fh:
    fh.write("tijd,camera,x\n1,a,2\n")
L4 = T.TrackLog(p); L4.write("c", d)
check("oud formaat (v1.0.40) schuift door, nieuw bestand begint", open(p, encoding="utf-8-sig").readline().strip() == T.TrackLog.COLS and "tijd,camera" in open(p1).read())
L4.f.close()
pe = os.path.join(TMP, "e.csv"); open(pe, "w").close()
with open(os.path.join(TMP, "e.1.csv"), "w") as fh:
    fh.write("bewaard")
Le = T.TrackLog(pe); Le.write("c", d)
check("leeg logbestand overschrijft het vorige niet", open(os.path.join(TMP, "e.1.csv")).read() == "bewaard" and len(open(pe, encoding="utf-8-sig").read().splitlines()) == 2)
# 6. afstelling: vertraging blijft staan als alleen een andere schuif verandert
# 5. 🧑 gezicht aangeklikt: twee mensen in gelijke kleding wisselen van plek; de camera blijft bij het gekozen gezicht
class FakeFaces:
    """Nagebootste gezichtsherkenning: wie op welke plek staat bepaalt de test (scene), niet het beeld."""
    ok = True
    def __init__(self): self.scene = {0.3: "A", 0.7: "B"}
    def find(self, frame, box):
        who = min(self.scene, key=lambda x: abs(x - box[0]))
        return {"px": 60, "row": self.scene[who], "box": (box[0], 0.1, 0.05, 0.1)}
    def feature(self, frame, face): return face["row"] if face else None
    def match(self, a, b): return 0.9 if a == b else 0.05
class Det2:
    kind, note = "test", ""
    def __init__(self, ff): self.ff = ff
    def detect(self, f): return [(x, 0.5, 0.09, 0.5, 0.9) for x in sorted(self.ff.scene)]
ff = FakeFaces()
st5 = []
t = T.CameraTracker({"id": "f", "name": "F"}, "x", Det2(ff), lambda a, g: None, st5.append, {"max_speed": 6, "faces": ff})
t.pick(0.7, None, "B"); t.start(); time.sleep(1.0)
check("gezicht aangeklikt: volgt B (rechts)", t.box and abs(t.box[0] - 0.7) < 0.05)
check("status: gezicht herkend", st5 and st5[-1].get("face") == "seen")
ff.scene = {0.3: "B", 0.7: "A"}         # zelfde kleding, van plek gewisseld: op kleding zou hij bij A blijven
# wisselen gaat pas na SWITCH_HOLD (1 s) elk beeld; op een trage bouwcomputer ruim wachten (hooguit 4 s)
for _ in range(40):
    time.sleep(0.1)
    if t.box and abs(t.box[0] - 0.3) < 0.05:
        break
check("na wisselen van plek: volgt nog steeds B (nu links)", t.box and abs(t.box[0] - 0.3) < 0.05)
ff.scene = {0.3: "A", 0.7: "C"}         # B weg, onbekend gezicht op zijn plek
time.sleep(3.2)
check("gezicht niet meer te zien: status op kleding", st5[-1].get("face") == "cloth")
t.stop(); t.join(2)
t, st6 = mk(lambda a, g: None); t.start(); time.sleep(0.6); t.stop(); t.join(2)
check("zonder gezicht aangeklikt: geen face-status", st6[-1].get("face") is None)
check("vingerafdruk van het gezicht staat nergens in de status", all("face_refs" not in x for x in st5))

c = T.PanFollower(); c.lat = 0.81
c.set_tune({"speed": 1.5}); check("set_tune (andere schuif) laat de gemeten vertraging staan", c.lat == 0.81)
c.set_tune({"speed": 1.5, "lead": 0.6}); check("set_tune (lead) zet de vertraging", c.lat == 0.6)

# 7. draairichting en -snelheid onthouden (meetlog uit de kerk: opnieuw leren na elke herstart kostte tot minuten)
check("norm_learned: onzin wordt None", T.norm_learned({"sign": 0, "gain": 1}) is None and T.norm_learned("x") is None)
lr = T.norm_learned({"sign": -1, "gain": 0.4, "spd": {"1": 1.7, "6": 7.6, "99": 3, "x": 1}})
check("norm_learned: alleen geldige stappen", lr == {"sign": -1, "gain": 0.4, "spd": {1: 1.7, 6: 7.6}})
c = T.PanFollower(learned=lr)
check("onthouden: telrichting en snelheid meteen bekend", c.sign == -1 and c.gain_known and c.from_memory)
c.fov_known, c.fov = True, 10.0
check("tabel: gemeten stappen, daartussen recht", abs(c.deg(1) - 1.7) < 1e-6 and abs(c.deg(6) - 7.6) < 1e-6
      and abs(c.deg(-3) + (1.7 + (7.6 - 1.7) * 2 / 5)) < 1e-6)
check("learned(): terug zoals opgeslagen", c.learned() == {"sign": -1, "gain": 0.4, "spd": {"1": 1.7, "6": 7.6}})
c2 = T.PanFollower()
check("zonder geheugen: voorzichtig beginnen", not c2.gain_known and c2.learned() is None)
# per stap leren: 1 s lang stap 3, camera draait 2,8 graden/s
c3 = T.PanFollower(learned={"sign": 1, "gain": 1.0})
c3.sent_log = [(0.0, 3)]
c3.observe([(0.0, 0)], 0)
for i in range(1, 30):
    c3.observe([(i * 0.3, round(i * 0.3 * 2.8 * T.COUNTS_PER_DEG))], None)
check("per stap geleerd: stap 3 ≈ 2,8 graden/s", abs(c3.spd.get(3, 0) - 2.8) < 0.1)
# tracker: start met settings['learned'], forget_learned wist het
t, st7 = mk(lambda a, g: None, learned={"sign": 1, "gain": 0.5, "spd": {"2": 2.0}}); t.start(); time.sleep(0.4)
check("tracker: begint met onthouden waarden (meas.mem)", t.ctrl.from_memory and st7[-1]["meas"]["mem"] is True)
T.LEARNED["c"] = {"sign": 1}
t.forget_learned()
check("forget_learned: opnieuw meten", not t.ctrl.gain_known and t.ctrl.sign == 0 and "c" not in T.LEARNED
      and st7[-1]["meas"]["mem"] is False)
t.stop(); t.join(2)
check("forget_learned: ook de beeldhoek opnieuw meten", t.ctrl.fov_k == 1.0 and not t.ctrl.fov_k_known)

# 7b. beeldhoek meten (meetlog Camera 3, 13 dec 2026: het beeld was breder dan de zoom zei)
lk = T.norm_learned({"sign": 1, "gain": 0.5, "spd": {}, "fov_k": 1.8})
check("norm_learned: fov_k blijft", lk.get("fov_k") == 1.8)
check("norm_learned: onzinnige fov_k valt weg", "fov_k" not in T.norm_learned({"sign": 1, "gain": 0.5, "fov_k": 99})
      and "fov_k" not in T.norm_learned({"sign": 1, "gain": 0.5, "fov_k": "x"}))
c = T.PanFollower(learned=lk)
c.observe([], 8192)
check("onthouden fov_k: beeldhoek = zoom × fov_k", abs(c.fov - T.fov_of(8192) * 1.8) < 1e-6
      and c.learned()["fov_k"] == 1.8)
# camera draait met wisselende snelheid, persoon staat stil; het beeld is echt 2× zo breed als de zoom zegt
c = T.PanFollower(learned={"sign": 1, "gain": 1.0})
z = 8192
true_fov, lat = T.fov_of(z) * 2.0, 0.3
c.observe([], z)
def cam_deg(t):           # draaien, stilstaan, terug: knikken waaraan de schaal te meten is
    ph = t % 6.0
    return 4.0 * (min(ph, 2.0) - max(0.0, min(ph, 5.0) - 3.0))
polls, now = [], 0.0
for i in range(int(40 / 0.125)):
    now = i * 0.125
    polls.append((now, cam_deg(now) * T.COUNTS_PER_DEG))
    polls = [p for p in polls if now - p[0] < 6]
    c._measure(now, 0.5 - cam_deg(now - lat) / true_fov, polls)   # alleen het meten (de camera volgt hier niets)
check("beeldhoek gemeten: fov_k ≈ 2 (%.2f)" % c.fov_k, c.fov_k_known and 1.6 < c.fov_k < 2.4)
# draait (panning), staat binnen het kader maar naast de doelpositie, gevraagde snelheid < een halve stap:
# toch de kleinste stap tot hij in de stopzone is (anders bleef hij hangen op stap 0)
c = T.PanFollower(learned={"sign": 1, "gain": 1.0})
c.observe([], 16384)                       # helemaal ingezoomd: één stap is veel beeld
c.panning = True
st_ = [c.steer(0.125 * i, 0.58, 0.52, 0.64, {"l": 0.3, "r": 0.7, "x": 0.5}) for i in range(3)]
check("naast de doelpositie: kleinste stap i.p.v. stilstaan (%s)" % st_, st_[0] == 1)
# loopt (volgens de schatting) naar rechts maar staat al links van de doelpositie: niet doordraaien naar rechts
c = T.PanFollower(learned={"sign": 1, "gain": 1.0})
c.observe([], 0)
c.panning, c.walk_dir, c.walk_since = True, 1, -5.0
c.move = 0.3
c.last_x, c.eye, c.img_v = (0.2, -0.125), 0.2, 0.3
s_ = c.steer(0.0, 0.2, 0.17, 0.23, {"l": 0.3, "r": 0.7, "x": 0.5})
check("camera de persoon voorbij: loopsnelheid telt niet meer (%s)" % s_, s_ <= 0)
# meetlog: nieuwe kolommen (verstuurd, grens, tijden)
pn = os.path.join(TMP, "volgen-nieuw.csv")
Ln = T.TrackLog(pn); Ln.write("c", dict(d, sent=-2, limit="links", det_ms=152.4, proc_ms=21.6))
Ln.write("c", dict(d, x_raw=0.4123, people=2, pick="wacht", frame_ms=41.2, cmd_ms=12.7, pan_raw=-1234,
                   pan_ms=80.4, zoom_raw=5000))
rows = [r.split(";") for r in open(pn, encoding="utf-8-sig").read().splitlines()]
cols = rows[0]
row = dict(zip(cols, rows[1]))
check("meetlog: verstuurd, grens, detectie_ms, verwerking_ms, gebaar",
      [row[k] for k in ("verstuurd", "grens", "detectie_ms", "verwerking_ms", "gebaar")] == ["-2", "links", "152", "22", "0"])
check("meetlog: nieuwe kolommen leeg als ze niet bekend zijn", row["pan_ruw"] == "" and row["keus"] == "" and len(rows[1]) == len(cols))
row = dict(zip(cols, rows[2]))
check("meetlog: ruwe metingen (x, personen, keus, leeftijd beeld, commando, pan, zoom)",
      [row[k] for k in ("x_ruw", "personen", "keus", "beeld_leeftijd_ms", "commando_ms", "pan_ruw", "pan_leeftijd_ms", "zoom_ruw")]
      == ["0,412", "2", "wacht", "41", "13", "-1234", "80", "5000"])
Ln.f.close()

# 8. romp i.p.v. armen (naar Churchfront, 22 nov 2026): een gestrekte arm laat de camera niet meedraaien
c = T.Core(); tt = 0.0
for _ in range(20):
    c(0.40, 0.60, tt); tt += 0.12
x, a1, a2 = c(0.40, 0.80, tt)
check("arm rechts uitgestoken: midden blijft op zijn romp", abs(x - 0.5) < 0.01 and c.active)
tt += 0.12; x, _, _ = c(0.22, 0.60, tt)
check("arm links: idem", abs(x - 0.5) < 0.01 and c.active)
tt += 0.12; x, _, _ = c(0.40, 0.60, tt)
check("arm weer omlaag: gewone box", abs(x - 0.5) < 0.01 and not c.active)
tt += 0.12; x, _, _ = c(0.30, 0.70, tt)
check("aan beide kanten breder (inzoomen, dichterbij): geen gebaar", not c.active)
for _ in range(40):
    tt += 0.12; x, _, _ = c(0.30, 0.95, tt)
check("langer dan 3 s breder: dat is zijn breedte nu", not c.active and abs(x - 0.625) < 0.01)
for i in range(10):
    tt += 0.12; x, _, _ = c(0.30 + 0.02 * i, 0.95 + 0.02 * i, tt)
check("lopen met gelijke breedte: gewoon volgen", not c.active and abs(x - (0.30 + 0.18 + 0.95 + 0.18) / 2) < 0.01)
# kleinste stap als hij buiten het kader staat (ook als de berekende stap onder een halve zit)
f = T.PanFollower(learned={"sign": 1, "gain": 1.0}); f.fov_known, f.fov = True, 3.0
st = f.steer(10.0, 0.53, 0.48, 0.58, {"l": 0.3, "r": 0.55, "x": 0.45}, None)
check("net buiten het kader, ver ingezoomd: toch de kleinste stap (was: stilstaan)", st == 1)

# 8b. meetlog vanuit een echte volgronde: ruwe pan/zoom, aantal personen, commando-duur
pl = os.path.join(TMP, "volgen-ronde.csv")
T.TrackLog.MAX_LINES = 150000
class RP3:
    def __call__(self): return 4321
    def zoom(self): return 1234
    def close(self): pass
def slow_send(a, g): time.sleep(0.02)
t = T.CameraTracker({"id": "m", "name": "M"}, "x", Det(), slow_send, lambda s: None,
                    {"max_speed": 6, "read_pan": RP3(), "log": pl})
t.start(); time.sleep(1.2); t.stop(); t.join(2)
T._LOGS.pop(pl, None) if hasattr(T, "_LOGS") else None
lines = [r.split(";") for r in open(pl, encoding="utf-8-sig").read().splitlines()]
rs = [dict(zip(lines[0], r)) for r in lines[1:]]
check("volgronde: pan_ruw en zoom_ruw ingevuld", rs and all(r["pan_ruw"] == "4321" and r["zoom_ruw"] == "1234" for r in rs[-3:]))
check("volgronde: x_ruw, personen en leeftijd van het beeld", rs[-1]["x_ruw"] == "0,900" and rs[-1]["personen"] == "1" and rs[-1]["beeld_leeftijd_ms"] != "")
check("volgronde: commando_ms alleen als er een commando ging (~20 ms)",
      any(r["commando_ms"] not in ("", "0", "1") and 15 <= int(r["commando_ms"]) <= 200 for r in rs)
      and any(r["commando_ms"] == "" for r in rs))

# 8c. 🧑 samenvatting van de volgronde (statistiek) en de sessie-kolom in het meetlog
sm = t.summary({"camera": "Camera 1"})
check("samenvatting: sessie-id ook in het meetlog", sm["sessie"] == t.session and rs[-1]["sessie"] == t.session)
check("samenvatting: persoon op 0,9 = buiten het kader, in beeld, niet bijna uit beeld",
      sm["buiten_pct"] == 100 and sm["kwijt_pct"] == 0 and sm["in_beeld_pct"] == 100 and abs(sm["afwijking"] - 0.4) < 0.01)
check("samenvatting: afstelling, kader en camera erbij",
      sm["camera"] == "Camera 1" and sm["afstelling"]["max_stap"] == 6 and sm["kader_breedte"] == 0.4 and sm["beelden"] > 2)
st = T.SessionStats("x")
fc = {"l": 0.3, "r": 0.7, "x": 0.5}
for i, (cx, sent) in enumerate([(0.5, 0), (0.5, 2), (0.8, -2), (0.99, 3), (None, 3)]):
    st.frame(100 + i, cx, fc, {"fov": 30, "pos": 1}, sent, 1, "wissel" if i == 2 else "", 50, 100, None, 6)
sm2 = st.summary()
check("SessionStats: naar tijd gewogen, richtingwissels, wissels",
      sm2["gemeten_s"] == 4 and sm2["in_beeld_pct"] == 75 and abs(sm2["buiten_pct"] - 200 / 3) < 0.1
      and abs(sm2["kwijt_pct"] - 100 / 3) < 0.1 and sm2["wissels"] == 1 and abs(sm2["omk_min"] - 30) < 0.1
      and sm2["beeldhoek"] == 30)

# 9. niet zomaar wisselen: dezelfde spreker op een ledscherm (meetlog 9 dec 2026: heen en weer binnen 1 s)
class DetLed:
    kind, note = "test", ""
    def __init__(self): self.n = 0
    def detect(self, f):
        self.n += 1
        # spreker op 0,55, zijn beeld op het ledscherm op 0,29; de volgorde wisselt per beeld
        a, b = (0.55, 0.5, 0.2, 0.8, 0.9), (0.29, 0.45, 0.17, 0.7, 0.9)
        return [a, b] if self.n % 2 else [b, a]
xs = []
t = T.CameraTracker({"id": "l", "name": "L"}, "x", DetLed(), lambda a, g: None, lambda s: None, {"max_speed": 6})
orig = t._pick
def spy(people, frame, now, _o=orig):
    r = _o(people, frame, now)
    if r: xs.append(r[0])
    return r
t._pick = spy
_d = T.distance
T.distance = lambda h, g: 0.1 if h is not None else None   # tweeling: ziet er precies hetzelfde uit
t.start(); time.sleep(2.0); t.stop(); t.join(2)
T.distance = _d
check("tweeling op het ledscherm: blijft bij de spreker", xs and all(abs(x - 0.55) < 0.01 for x in xs[1:]))
# en als het ledbeeld om de andere keer duidelijk beter lijkt (licht, kleur van het scherm)
xs.clear()
det = DetLed()
t = T.CameraTracker({"id": "l2", "name": "L2"}, "x", det, lambda a, g: None, lambda s: None, {"max_speed": 6})
orig = t._pick
t._pick = lambda people, frame, now, _o=orig: (lambda r: (xs.append(r[0]) if r else None, r)[1])(_o(people, frame, now))
_a = T.appearance
T.appearance = lambda frame, p: (p[0], det.n)
def dist_flip(h, g):
    if h is None or not isinstance(h, tuple):
        return None
    led_better = h[1] % 3 == 0                    # elk derde beeld lijkt het ledbeeld duidelijk beter
    return (0.05 if led_better else 0.3) if abs(h[0] - 0.29) < 0.01 else (0.3 if led_better else 0.05)
T.distance = dist_flip
t.start(); time.sleep(2.5); t.stop(); t.join(2)
T.distance, T.appearance = _d, _a
check("ledbeeld af en toe beter: geen heen-en-weer", len(xs) > 5 and sum(abs(x - 0.29) < 0.01 for x in xs[1:]) == 0)
st = T.CameraTracker({"id": "s", "name": "S"}, "x", DetLed(), lambda a, g: None, lambda s: None, {"max_speed": 6})
check("zoekstraal hangt af van de breedte", st.REACH_BASE + 0.2 * st.REACH_W < 0.26)

# 🧑 uitsnede rond de gevolgde persoon (14 dec 2026)
class CropDet:
    kind, note, crops = "test", "", True
    def __init__(self): self.calls = []
    def detect(self, f, small=False):
        self.calls.append((f.shape[1], small))
        w = f.shape[1]
        out = []
        for px, pw in ((400, 40), (60, 40)):            # personen in pixels van het hele beeld (640 breed)
            off = self.off
            l, r = px - pw / 2 - off, px + pw / 2 - off
            if r <= 0 or l >= w:
                continue
            l, r = max(0, l), min(w, r)
            out.append(((l + r) / 2 / w, 0.5, (r - l) / w, 0.6, 0.9))
        return out
cd = CropDet()
ct = T.CameraTracker({"id": "c"}, "x", cd, lambda a, g: None, lambda s: None, {"max_speed": 6})
frame = np.zeros((360, 640, 3), np.uint8)
cd.off = 0
ct.box, ct.target, ct.last_seen = None, None, 0
full = ct._detect(frame, 1.0)
check("uitsnede: zonder doel het hele beeld", cd.calls[-1] == (640, False) and len(full) == 2)
ct.box, ct.target, ct.last_seen = (400 / 640, 0.5, 40 / 640, 0.6), 400 / 640, 10.0
ct.view_n = 0
got = []
for k in range(6):
    v = ct._view(10.1); ct.view_n -= 1             # _view telt zelf; hieronder via _detect
    cd.off = 0 if v is None else int(v[0] * 640)
    got.append((ct._detect(frame, 10.1), cd.calls[-1]))
crops = [g for g in got if g[1][1]]
check("uitsnede: 2 van de 3 beelden een strook op de kleine maat", len(crops) == 4 and all(c[1][0] < 640 for c in crops))
check("uitsnede: box terug in coördinaten van het hele beeld",
      all(any(abs(p[0] - 400 / 640) < 0.005 and abs(p[2] - 40 / 640) < 0.005 for p in g[0]) for g in got))
check("uitsnede: persoon ver weg valt erbuiten, hele beeld ziet hem wel",
      all(len(g[0]) == 1 for g in crops) and all(len(g[0]) == 2 for g in got if not g[1][1]))
ct.last_seen = 9.0
check("uitsnede: even kwijt = hele beeld", ct._view(10.1) is None)
ct.last_seen = 10.0
with ct.lock: ct.pending = (0.5, None, 10.0, None)
check("uitsnede: persoon aanklikken = hele beeld", ct._view(10.1) is None and ct._view(10.1) is None)
with ct.lock: ct.pending = None
ct.box = (400 / 640, 0.5, 0.3, 0.6)
check("uitsnede: brede persoon (ingezoomd) = hele beeld", ct._view(10.1) is None and ct._view(10.1) is None)
class OldDet:
    kind, note = "test", ""
    def detect(self, f): return []
check("uitsnede: andere detector (zonder crops) nooit", T.CameraTracker({"id": "c"}, "x", OldDet(), None, None, {}).crops is False)

# 🧑 beeldhoek rustiger meten: mediaan van de laatste schattingen (14 dec 2026)
pf = T.PanFollower(max_speed=6)
for _ in range(6):
    pf._fov_update(pf.fov_k / 1.8)            # metingen zeggen steeds 1,8
k0 = pf.fov_k
pf._fov_update(pf.fov_k / 3.5)                # één uitschieter
check("beeldhoek: één uitschieter verschuift fov_k nauwelijks (%.2f → %.2f)" % (k0, pf.fov_k), abs(pf.fov_k - k0) / k0 < 0.03)
check("beeldhoek: komt bij de mediaan uit", 1.6 < k0 < 1.9)
pm = T.PanFollower(max_speed=6, learned={"sign": 1, "gain": 0.5, "fov_k": 1.5})
pm._fov_update(pm.fov_k / 2.5)
check("beeldhoek: onthouden waarde telt mee in de mediaan", abs(pm.fov_k - 1.5) < 0.05)

# 🧑 langs iemand die stilstaat en er anders uitziet: niet bij hem blijven hangen (14 dec 2026, volg_sim)
sw = T.CameraTracker({"id": "w"}, "x", DetLed(), lambda a, g: None, lambda s: None, {"max_speed": 6})
sw.own, sw.others = 0.05, 0.6
walker, stander = (0.6, 0.5, 0.09, 0.8, 0.9), (0.52, 0.5, 0.09, 0.8, 0.9)
r = sw._steady((0, True), [walker, stander], [(0.08, 0.05), (0.02, 0.7)], 0.15, 10.0)
check("langs een ander die stilstaat: blijft bij de gevolgde persoon", r == (0, True))
sw.switch = None
r = sw._steady((0, True), [walker, stander], [(0.08, 0.05), (0.02, 0.12)], 0.15, 10.0)
check("lijkt de voortzetting wel op hem (tweeling): eerst vasthouden", r == (1, False))

import shutil
shutil.rmtree(TMP, ignore_errors=True)
print("ALLES OK" if ok else "ER ZIJN FOUTEN")
sys.stdout.flush()      # os._exit schrijft de buffer niet weg (in de workflow was er dan geen uitvoer)
os._exit(0 if ok else 1)
