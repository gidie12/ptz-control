import os, sys, urllib.request
from playwright.sync_api import sync_playwright
OUT = sys.argv[1]; URL = os.environ.get("PTZ_URL", "http://127.0.0.1:8080") + "/?notour"
YT = "ytUpdate({type:'youtube', channel:'@kerkzwolle', live:true, upcoming:false, video_id:null, title:'Kerkdienst zondag 10:00', checked:'09:58:12', error:null});"
LIVE = ("lastPreset={links:1, midden:2, rechts:4}; "
        "camst={links:{ok:true,checked:'09:58:00'},midden:{ok:true,checked:'09:58:00'},rechts:{ok:true,checked:'09:58:00'}}; "
        "moving={rechts:{n:4}}; renderTabs(); renderPresets(); renderSide();")
# nagemaakt activiteitenlog (demodata, geen echte dienst)
LOG = """(() => { const d = new Date(); d.setHours(9, 41, 0, 0); const t0 = d.getTime() / 1000; const r = [
 [0, 'systeem', 'systeem', '', 'PTZ Control gestart (versie v1.0.6, workspace Standaard)'],
 [12, 'systeem', 'systeem', '', 'Videomixer verbonden (V-1HD)'],
 [300, 'actie', 'Mac regie (deze computer)', 'Links', 'Preset 1 (Totaal) opgeroepen'],
 [420, 'actie', 'iPad Jan (192.168.100.23)', 'Midden', 'Preset 2 (Spreker close) opgeroepen'],
 [455, 'systeem', 'systeem', '', 'Mixer: Midden in beeld'],
 [610, 'actie', 'Mac regie (deze computer)', 'Rechts', 'Handbediening', 4],
 [640, 'actie', 'Mac regie (deze computer)', 'Rechts', 'Preset 4 (Band breed) opgeslagen'],
 [700, 'fout', 'systeem', 'Rechts', 'Camera niet bereikbaar: geen verbinding'],
 [735, 'systeem', 'systeem', 'Rechts', 'Camera weer bereikbaar'],
 [900, 'systeem', 'systeem', '', 'YouTube-stream live: Kerkdienst zondag 10:00'],
 [1130, 'actie', 'iPad Jan (192.168.100.23)', 'Links', 'Preset 2 (Preekstoel) opgeroepen'],
 [1160, 'systeem', 'systeem', '', 'Mixer: Links in beeld'],
 [1300, 'fout', 'Telefoon (192.168.100.40)', '', 'Bediening geweigerd: geen pincode ingevoerd', 2],
 [950, 'lied', 'Voordienst app', '', 'Liederen geladen: Zondag 10 november (4 liederen): Opwekking 733; Psalm 42:1 en 3; 10.000 redenen; Opwekking 710'],
 [960, 'lied', 'ProPresenter', '', 'Playlist: Zondag 10:00 (7 items): Welkom en mededelingen; Opwekking 733; Psalm 42:1 en 3; 10.000 redenen; Preek: Ruth 1; Opwekking 710; Zegen'],
 [1020, 'lied', 'ProPresenter', '', '▶ Opwekking 733 - Heer, U bent mijn leven (2 van 7 in Zondag 10:00, voordienst nr. 1)'],
 [1380, 'lied', 'ProPresenter', '', '▶ Psalm 42:1 en 3 (3 van 7 in Zondag 10:00, voordienst nr. 2)'],
 [1500, 'actie', 'Mac regie (deze computer)', 'Midden', 'Persoon volgen aan'],
]; logEntries = new Map(r.map((x, i) => [i + 1, { id: i + 1, t: t0 + x[0], kind: x[1], who: x[2], cam: x[3], msg: x[4], n: x[5] || 1, last: t0 + x[0] + 40 }]));
$('#logDevName').value = 'Mac regie'; logCams(); logRender(); })()"""
def volg_jpeg():    # getekend podium met drie personen (verzonnen) voor het venster Volgen instellen
    import base64, io
    from PIL import Image, ImageDraw
    W, H = 960, 540
    im = Image.new("RGB", (W, H)); d = ImageDraw.Draw(im)
    for yy in range(H):
        t = yy / H; d.line([(0, yy), (W, yy)], fill=(int(70 + 60*t), int(52 + 38*t), int(44 + 22*t)))
    d.rectangle([0, int(H * .74), W, H], fill=(96, 64, 40))
    d.rectangle([W//2 - 9, 50, W//2 + 9, 210], fill=(230, 205, 150)); d.rectangle([W//2 - 55, 98, W//2 + 55, 116], fill=(230, 205, 150))
    for x, shirt, s in ((300, (40, 60, 90), 1.0), (560, (150, 50, 40), 0.95), (800, (60, 110, 70), 0.8)):
        top = int(H * .2 + (1 - s) * 120)
        d.ellipse([x - 26*s, top, x + 26*s, top + 56*s], fill=(222, 186, 160))
        d.chord([x - 27*s, top - 3*s, x + 27*s, top + 30*s], 180, 360, fill=(58, 42, 30))           # haar
        for ex in (-9, 9):                                                                          # ogen
            d.ellipse([x + (ex - 2.5)*s, top + 24*s, x + (ex + 2.5)*s, top + 29*s], fill=(40, 30, 25))
        d.arc([x - 8*s, top + 33*s, x + 8*s, top + 44*s], 20, 160, fill=(140, 70, 60), width=max(1, int(2*s)))   # mond
        d.rounded_rectangle([x - 46*s, top + 60*s, x + 46*s, H * .74 + 10], radius=int(18*s), fill=shirt)
        d.rectangle([x - 34*s, H * .74 + 10, x + 34*s, H - 8], fill=(45, 40, 40))
    b = io.BytesIO(); im.save(b, "JPEG", quality=85)
    return "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode()
# 🧑 Wie volgen?: gezichten boven de knop (nagebootst beeld: getekende personen, geen echte mensen)
def wie_volgen_js(img):
    W, H = 960, 540
    people, i = [], 0
    for x, s in ((300, 1.0), (560, 0.95), (800, 0.8)):
        top = H * .2 + (1 - s) * 120
        people.append({"i": i, "cx": x / W, "cy": (top + (H * .74 + 10 - top) / 2 + 30) / H, "w": 96 * s / W, "h": (H * .74 + 10 - top + 60) / H,
                       "target": False, "face": {"x": (x - 27 * s) / W, "y": (top - 2) / H, "w": 54 * s / W, "h": 60 * s / H,
                                                 "px": int(54 * s * (i == 2 and 0.3 or 1)), "ok": i != 2}})
        i += 1
    import json
    r = {"ok": True, "img": img, "aspect": W / H, "faces": True, "people": people}
    return ("(() => { faceLooks.midden = {at: Date.now(), r: %s}; faceOpen('midden'); faceHov = 1; faceFrame();"
            " document.querySelector('#faceFloat .fc[data-i=\"1\"]').classList.add('hov'); })()" % json.dumps(r))
VOLG = """(() => { trkCamId = 'midden'; $('#dlgTrack').showModal();
  track.midden = {type:'track', cam:'midden', on:true, status:'volgt gekozen persoon', picked:true, fps:8, detector:'yolox', guess:'',
    meas:{lat:0.52, gain:1.18, fov:23.4, pos:true, known:true, err:0.21, panning:true}};
  cfg.cameras.find(c => c.id === 'midden').track_frame = {l: 0.22, r: 0.62, x: 0.36};
  trkLookData = {source:'volgbeeld', aspect:16/9, people:[
    {i:0, cx:0.3125, cy:0.505, w:0.1, h:0.59, target:true}, {i:1, cx:0.583, cy:0.515, w:0.095, h:0.57, target:false},
    {i:2, cx:0.833, cy:0.54, w:0.08, h:0.52, target:false}]};
  trkLim = {limits: {left: -1200, right: 900}, pan: 150, pan_error: ''};
  const i = $('#trkImg'); i.src = '%s'; i.hidden = false; $('#trkEmpty').hidden = true; trkRender(); renderSide(); })()"""
def practice(on):   # oefenstand aan/uit (alle schermen herladen)
    import json, urllib.request
    urllib.request.urlopen(urllib.request.Request(URL.split("/?")[0] + "/api/practice", json.dumps({"on": on}).encode(),
                                                  {"Content-Type": "application/json"})).read()
def page(b, theme="light", w=1440, h=900):   # 🧑 screenshots altijd in de lichte modus
    ctx = b.new_context(viewport={"width": w, "height": h}, device_scale_factor=1)
    ctx.add_init_script(f"localStorage.setItem('theme','{theme}'); localStorage.setItem('tourDone','1'); localStorage.setItem('ytAuto','0');")
    pg = ctx.new_page(); pg.goto(URL); pg.wait_for_timeout(1500); pg.evaluate(YT + LIVE); pg.wait_for_timeout(300)
    return pg
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = page(b); pg.screenshot(path=f"{OUT}/hoofdscherm.png")
    # presetstatus: Links in beeld (LIVE), Midden geselecteerd (rand), Rechts aangepast (stippelrand, na de preset bewogen)
    pg.evaluate("moving = {}; adjusted = {rechts: true}; renderTabs(); renderPresets();"); pg.wait_for_timeout(300)
    pg.screenshot(path=f"{OUT}/presetstatus.png", clip={"x": 0, "y": 0, "width": 1440, "height": 400})
    # zelfde met Menu → Weergave → Labels aan (tekst GESELECTEERD/AANGEPAST)
    pg.evaluate("store.set('tileLabels','1'); labelsApply(); renderPresets();"); pg.wait_for_timeout(300)
    pg.screenshot(path=f"{OUT}/presetstatus-labels.png", clip={"x": 0, "y": 0, "width": 1440, "height": 400})
    pg.evaluate("store.set('tileLabels','0'); labelsApply(); renderPresets();"); pg.wait_for_timeout(200)
    pg.evaluate("adjusted = {}; " + LIVE); pg.wait_for_timeout(200)
    # Snelheden open: acceleratie, afremmen en de zoomregel (percentage nagebootst: demo-camera's bestaan niet)
    pg.evaluate("$('#ctrlCard details').open = true; const a = $('#spAccel'); a.value = 40; a.dispatchEvent(new Event('input')); zsShow(67)"); pg.wait_for_timeout(300)
    pg.locator("#ctrlCard").screenshot(path=f"{OUT}/snelheden.png")
    pg.evaluate("const a = $('#spAccel'); a.value = 0; a.dispatchEvent(new Event('input')); $('#ctrlCard details').open = false"); pg.wait_for_timeout(200)
    # Xbox-kaart met Gescheiden sticks aan (Pan only dan n.v.t.) en vaste controllercamera (Bestuurt: Vast: Midden)
    pg.evaluate("setPadCam('midden')"); pg.click("#padSplit"); pg.wait_for_timeout(300); pg.locator("#padCard").screenshot(path=f"{OUT}/xbox-kaart.png"); pg.click("#padSplit")
    pg.evaluate("store.set('padPin','1'); padPinApply(); renderPresets();"); pg.wait_for_timeout(200)
    b2 = pg.locator("#presetArea .cols").bounding_box(); pg.screenshot(path=f"{OUT}/xbox-knop-kolomkop.png", clip={"x": b2["x"], "y": b2["y"], "width": b2["width"], "height": 90})
    pg.evaluate("store.set('padPin','0'); padPinApply(); renderPresets();"); pg.evaluate("setPadCam('')"); pg.wait_for_timeout(200)
    z = pg.locator('[data-tipk="zoom_in"]').bounding_box(); pg.mouse.move(z["x"] + z["width"] / 2, z["y"] + z["height"] / 2); pg.wait_for_timeout(2400)   # 🧑 tooltip na 2 s stilstaan
    sb = pg.locator("aside").bounding_box(); tb = pg.locator("#tip").bounding_box() or sb; x0 = min(sb["x"], tb["x"]) - 12   # uitsnede zijbalk + ballon
    pg.screenshot(path=f"{OUT}/tooltip.png", clip={"x": x0, "y": sb["y"], "width": sb["x"] + sb["width"] + 8 - x0, "height": min(560, 900 - sb["y"])}); pg.mouse.move(5, 5); pg.wait_for_timeout(200)
    pg.click("#btnYt"); pg.wait_for_timeout(300); pg.screenshot(path=f"{OUT}/youtube-menu.png", clip={"x": 640, "y": 0, "width": 800, "height": 520}); pg.keyboard.press("Escape")
    pg.evaluate("openPrefs()"); pg.wait_for_timeout(300); pg.locator("#dlgPrefs").screenshot(path=f"{OUT}/youtube-kanaal.png"); pg.click("#prefsCancel")   # kanaal + knop Kanaal-ID opzoeken
    pg.click("#btnPad"); pg.hover("#miSet"); pg.wait_for_timeout(500); pg.screenshot(path=f"{OUT}/menu.png", clip={"x": 640, "y": 0, "width": 800, "height": 640}); pg.keyboard.press("Escape"); pg.keyboard.press("Escape")   # menu met Instellingen ▸ open
    pg.click("#presetArea .tile .edit"); pg.wait_for_timeout(500); pg.screenshot(path=f"{OUT}/preset-bewerken.png"); pg.click("#pCancel")
    pg.click("#btnPad"); pg.click("#miSet"); pg.click("#btnSettings"); pg.wait_for_timeout(400); pg.screenshot(path=f"{OUT}/cameras.png"); pg.click("#btnCancel")
    pg.click("#btnPad"); pg.click("#miSet"); pg.click("#btnSettings"); pg.wait_for_timeout(300); pg.click("#btnWizard"); pg.wait_for_timeout(500)
    pg.evaluate("$$('#wzList .wzres')[0].className='wzres ok'; $$('#wzList .wzres')[0].innerHTML=ic('check')+' beeld ontvangen'; $('#wzScanInfo').textContent='3 gevonden in 192.168.100.0/24'")
    pg.screenshot(path=f"{OUT}/wizard.png"); pg.click("#wzSkip")
    pg.evaluate("undoOffer('Midden · Preset 3 opgeslagen', 'midden', 3)"); pg.wait_for_timeout(300)
    pg.screenshot(path=f"{OUT}/ongedaan-maken.png", clip={"x": 420, "y": 760, "width": 600, "height": 140}); pg.evaluate("$('#undoNote').hidden = true")
    pg.click("#btnPad"); pg.click("#miSet"); pg.click("#btnMidi"); pg.wait_for_timeout(1500); pg.screenshot(path=f"{OUT}/videomixer.png"); pg.click("#midiClose")
    pg.evaluate("toggleLock('links')"); pg.wait_for_timeout(700)   # 🧑 slot: camera in beeld + op slot
    pg.screenshot(path=f"{OUT}/slot.png", clip={"x": 0, "y": 0, "width": 1440, "height": 560}); pg.evaluate("toggleLock('links')"); pg.wait_for_timeout(500)
    urllib.request.urlopen("http://127.0.0.1:50001/test/trigger?i=4").read(); pg.wait_for_timeout(2500)
    pg.keyboard.press("l"); pg.wait_for_timeout(600); pg.screenshot(path=f"{OUT}/liederenvenster.png"); pg.keyboard.press("l"); pg.wait_for_timeout(200)
    pg.click("#btnPad"); pg.click("#miSet"); pg.click("#btnSongs"); pg.wait_for_timeout(800); pg.screenshot(path=f"{OUT}/liederen.png")
    pg.locator("#dlgSongs").evaluate("d => d.scrollTop = 99999"); pg.wait_for_timeout(200); pg.screenshot(path=f"{OUT}/voordienst-app.png"); pg.click("#songsClose")
    pg.click("#btnPad"); pg.click("#miSet"); pg.click("#btnAccess"); pg.wait_for_timeout(400); pg.screenshot(path=f"{OUT}/toegang.png"); pg.click("#acClose")
    pg.click("#btnPad"); pg.click("#miSet"); pg.click("#btnStats"); pg.wait_for_timeout(400)   # 🧑 statistiek (status nagebootst: geen Worker)
    pg.evaluate("stats = {...stats, enabled: true, available: true, active: true, off_env: false}; statsRender()")
    pg.wait_for_timeout(200); pg.locator("#dlgStats").screenshot(path=f"{OUT}/statistiek.png"); pg.click("#stClose")
    pg.evaluate("rpOpen('probleem')"); pg.wait_for_timeout(600)   # 🧑 Hulp ▸ Probleem melden / Idee voorstellen
    pg.locator("#dlgReport").screenshot(path=f"{OUT}/probleem-melden.png")
    pg.evaluate("$('#rpNr').textContent = 'PTZ-7K3QX2'; $('#rpDoneT').textContent = 'Melding verstuurd'; $('#rpDoneNote').textContent = 'Bedankt. Je melding is ter analyse naar de makers verstuurd.'; $('#rpForm').hidden = true; $('#rpDone').hidden = false")
    pg.wait_for_timeout(200); pg.locator("#dlgReport").screenshot(path=f"{OUT}/melding-verstuurd.png"); pg.click("#rpDoneClose")
    pg.evaluate("rpOpen('idee')"); pg.wait_for_timeout(600)
    pg.check("#rpTopics input[value=volgen]"); pg.fill("#rpText", "Na het oproepen van een preset vanzelf de spreker gaan volgen.")
    pg.locator("#dlgReport").screenshot(path=f"{OUT}/idee-voorstellen.png"); pg.click("#rpCancel")
    pg.evaluate("""() => { const t = Math.floor(Date.now() / 1000), d = 86400;   // 🧑 Mijn meldingen (status nagebootst: geen Worker)
      window.__mine = { meldingen: [
        { nummer: "PTZ-7K3QX2", soort: "probleem", tekst: "Camera 2 draait door na loslaten van de stick", t: t - 7 * d, status: "opgelost", opgelost_in: "v1.0.60", reactie: "Dank je! Lag aan Zachte beweging bij loslaten.", nieuw: true, na_update: false },
        { nummer: "PTZ-M2RT8A", soort: "idee", tekst: "Presets groeperen per dienst", t: t - 2 * d, status: "gepland", reactie: "Goed idee, komt in een van de volgende versies.", nieuw: true },
        { nummer: "PTZ-H9WNB4", soort: "probleem", tekst: "Liederenvenster valt soms achter YouTube", t: t - d, status: "bekeken" },
        { nummer: "PTZ-Q5ZKC7", soort: "idee", tekst: "Sneltoets om alle camera's naar home te sturen", t: t - 3600, status: "nieuw" } ], nieuw: 2, checked: t - 1800 };
      mineUpdate(window.__mine); mineRender(); $("#dlgMine").showModal(); }""")
    pg.wait_for_timeout(300); pg.locator("#dlgMine").screenshot(path=f"{OUT}/mijn-meldingen.png"); pg.click("#mineClose")
    pg.evaluate("upd = { mode: 'release', available: true, can_install: true, current: 'v1.0.58', latest: 'v1.0.60', notes: ['Camera stopt direct bij loslaten van de stick', 'Liederenvenster blijft boven'] }; lsSet('updDismiss', ''); updRender()")
    pg.wait_for_timeout(300); pg.locator("#updNote").screenshot(path=f"{OUT}/update-opgelost.png")
    pg.evaluate("upd = { mode: 'release', available: false, current: 'v1.0.60' }; updRender()")
    pg.wait_for_timeout(300); pg.locator("#mineFixed").screenshot(path=f"{OUT}/melding-opgelost.png")
    pg.evaluate("mineUpdate({ meldingen: [], nieuw: 0 }); upd = { mode: 'off' }; updRender()")
    pg.click("#btnPad"); pg.click("#btnOsd"); pg.wait_for_timeout(300)   # 🖥 OSD-menu (status nagebootst: demo-camera's bestaan niet)
    pg.evaluate("osdOpen = {[osdCamId]: true}; osdRender(); renderTabs(); renderPresets()")
    pg.wait_for_timeout(400); pg.screenshot(path=f"{OUT}/osd-menu.png")
    pg.evaluate("osdOpen = {}; osdRender(); renderTabs(); renderPresets()"); pg.click("#osdDone")
    pg.set_viewport_size({"width": 1440, "height": 1000})   # venster: foto links, stappen rechts
    pg.evaluate(VOLG % volg_jpeg()); pg.wait_for_timeout(500)   # 🎯 Volgen instellen (beeld en personen nagebootst)
    pg.locator("#dlgTrack").screenshot(path=f"{OUT}/volgen-instellen.png")
    # 🧑 curve van het terughalen met extra ankerpunten (alleen lokaal getekend, niet opgeslagen)
    pg.evaluate("tcLocal = {mode:'eigen', pts:[[0.125,0.125],[0.25,0.25],[0.375,0.375],[0.5,0.5],[0.75,0.75],[0.8,1]]}; tcDirty = Date.now() + 1e9; tcRender()")
    pg.evaluate("$('#trkAdv').open = true"); pg.wait_for_timeout(200)   # 🧑 Geavanceerd staat standaard dicht
    pg.locator("#trkTune").screenshot(path=f"{OUT}/volgen-curve.png")
    pg.locator("#trkCopy").screenshot(path=f"{OUT}/volgen-kopieren.png")   # kopiëren naar andere camera's
    pg.evaluate("tcLocal = null; tcDirty = 0; track = {}; $('#trkAdv').open = false; $('#dlgTrack').close(); renderSide()")
    pg.set_viewport_size({"width": 1440, "height": 900})
    pg.evaluate(wie_volgen_js(volg_jpeg())); pg.wait_for_timeout(500)
    pg.screenshot(path=f"{OUT}/wie-volgen.png", clip={"x": 0, "y": 0, "width": 1440, "height": 480}); pg.evaluate("faceClose()")
    pg.click("#btnPad"); pg.click("#btnLog"); pg.wait_for_timeout(400); pg.evaluate(LOG); pg.wait_for_timeout(200)
    pg.screenshot(path=f"{OUT}/activiteitenlog.png"); pg.click("#logClose")
    pg.evaluate("camst.rechts = {ok:false, error:'geen verbinding'}; renderTabs(); renderPresets(); alertCheck()"); pg.wait_for_timeout(300)
    pg.screenshot(path=f"{OUT}/foutmelding.png", clip={"x": 0, "y": 0, "width": 1440, "height": 420})
    pg.evaluate("camst.rechts = {ok:true}; renderTabs(); renderPresets(); alertCheck(); $('#alertBar').classList.remove('show')")
    practice(True); pg.wait_for_timeout(2500)
    po = page(b); po.screenshot(path=f"{OUT}/oefenstand.png", clip={"x": 0, "y": 0, "width": 1440, "height": 420}); po.close()
    practice(False); pg.wait_for_timeout(2500)
    pg.goto(URL); pg.wait_for_timeout(1500); pg.evaluate(YT + LIVE); pg.wait_for_timeout(300)
    pg.click("#btnPad"); pg.click("#miSet"); pg.click("#btnBackup"); pg.wait_for_timeout(600); pg.locator("#dlgBackup").evaluate("d => d.scrollTop = 99999"); pg.wait_for_timeout(200)
    pg.screenshot(path=f"{OUT}/automatische-back-up.png"); pg.click("#bkClose")
    pg.click("#btnPad"); pg.click("#miSet"); pg.click("#btnKeys"); pg.wait_for_timeout(400); pg.screenshot(path=f"{OUT}/sneltoetsen.png"); pg.click("#keysCancel")
    # 🧑 gebruikersprofielen: keuzescherm bij het opstarten, menu in de kop, nieuw profiel
    pg.evaluate("profPickOpen()"); pg.wait_for_timeout(400); pg.locator("#dlgProfPick").screenshot(path=f"{OUT}/profiel-kiezen.png"); pg.click("#ppGo")
    pg.click("#btnProf"); pg.wait_for_timeout(300); pg.screenshot(path=f"{OUT}/profiel-menu.png", clip={"x": 840, "y": 0, "width": 600, "height": 420}); pg.keyboard.press("Escape")
    pg.evaluate("profEditOpen(null)"); pg.fill("#peName", "Pieter"); pg.wait_for_timeout(300); pg.locator("#dlgProfEdit").screenshot(path=f"{OUT}/profiel-nieuw.png"); pg.click("#peCancel")
    pg.click("#btnMap2"); pg.wait_for_timeout(400); pg.screenshot(path=f"{OUT}/knoppenindeling.png"); pg.click("#btnMapClose")
    pg.click("#btnCal"); pg.wait_for_timeout(400); pg.locator("#dlgCal").screenshot(path=f"{OUT}/sticks-afstellen.png"); pg.click("#calClose")
    pg.click("#btnPad"); pg.click("#miSet"); pg.click("#btnBackup"); pg.wait_for_timeout(400); pg.screenshot(path=f"{OUT}/back-up.png"); pg.keyboard.press("Escape")
    pg.evaluate("setWall(true)"); pg.wait_for_timeout(600); pg.screenshot(path=f"{OUT}/volledig-scherm.png")
    pg.keyboard.press("Shift+Slash"); pg.wait_for_timeout(400); pg.screenshot(path=f"{OUT}/hulp.png"); pg.click("#helpClose")
    pg.evaluate("ytShow(true); setCardShown('ctrlCard', true); setCardShown('padCard', true)"); pg.wait_for_timeout(800); pg.screenshot(path=f"{OUT}/volledig-scherm-bediening.png")
    g = pg.locator("#wallSplit .grip").bounding_box(); pg.mouse.move(g["x"] + g["width"] / 2, g["y"] + 4); pg.wait_for_timeout(300)
    pg.screenshot(path=f"{OUT}/volledig-scherm-schuifbalk.png"); pg.mouse.move(5, 5)   # 🧑 sleepbare scheiding vensters ↔ presets
    pg.evaluate("songWinShow(true); dockLayout()"); pg.wait_for_timeout(800); pg.screenshot(path=f"{OUT}/volledig-scherm-bediening-boven.png")
    pg.evaluate("store.set('dockOrder', JSON.stringify(['yt', 'song', 'ctrl', 'pad'])); dockLayout()")
    pg.wait_for_timeout(800); pg.screenshot(path=f"{OUT}/volledig-scherm-wisselen.png")
    pg.evaluate("store.set('dockOrder', ''); setCardShown('ctrlCard', false); setCardShown('padCard', false); songWinShow(false); ytShow(false); setWall(false)")
    pg.evaluate("tourStart()"); pg.wait_for_timeout(300)
    for _ in range(2): pg.click("#tourNext")
    pg.wait_for_timeout(500); pg.screenshot(path=f"{OUT}/rondleiding.png")
    pg.evaluate("tourEnd(); updPreview = true; updRender()"); pg.wait_for_timeout(300)
    pg.screenshot(path=f"{OUT}/update-melding.png", clip={"x": 1040, "y": 600, "width": 400, "height": 300}); pg.evaluate("updPreview = false; updRender()")
    ctx = b.new_context(viewport={"width": 1024, "height": 768}, device_scale_factor=1, has_touch=True, is_mobile=True, screen={"width": 1024, "height": 768})
    ctx.add_init_script("localStorage.setItem('theme','light'); localStorage.setItem('tourDone','1'); localStorage.setItem('ytAuto','0');")
    pt = ctx.new_page(); pt.goto(URL); pt.wait_for_timeout(1500); pt.evaluate(YT + LIVE); pt.wait_for_timeout(300)
    pt.screenshot(path=f"{OUT}/tablet.png")
    pm = page(b, "light", 390, 844); pm.screenshot(path=f"{OUT}/telefoon.png", full_page=False)
    b.close()
print("klaar")
