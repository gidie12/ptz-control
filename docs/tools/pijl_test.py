"""Test (Playwright): een korte klik op een pijl mag de camera niet laten doordraaien (16 dec 2026).
De move wordt in de browser 150 ms opgehouden, zodat hij anders na de stop bij de camera aankomt.
Nep-camera op 9111, testserver op 8090.

    python docs/tools/pijl_test.py
"""
import json, os, subprocess, sys, threading, time, shutil
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from playwright.sync_api import sync_playwright
root = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
LOG = []
class Cam(BaseHTTPRequestHandler):
    def do_GET(self):
        if "ptzcmd" in self.path:
            LOG.append(self.path.split("ptzcmd&")[1].split("&")[0])
        self.send_response(200); self.end_headers(); self.wfile.write(b"ok")
    def log_message(self, *a): pass
cs = ThreadingHTTPServer(("127.0.0.1", 9111), Cam); threading.Thread(target=cs.serve_forever, daemon=True).start()
import tempfile
d = tempfile.mkdtemp()
json.dump({"cameras": [{"id": "c1", "name": "A", "host": "127.0.0.1:9111", "protocol": "http", "visca_port": 9}], "preset_count": 8}, open(d + "/cameras.json", "w"))
env = dict(os.environ, PTZ_DATA=d, PTZ_UPDATE="0", PTZ_AUTOBK="0", PTZ_TELEMETRIE="0", PTZ_CAMSTATUS="0")
srv = subprocess.Popen([sys.executable, root + "/ptz_control.py", "--no-open", "--no-tray", "--port", "8090"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(3)
ok = False
try:
    with sync_playwright() as p:
        b = p.chromium.launch(); pg = b.new_page(viewport={"width": 1440, "height": 900})
        def route(r):
            if '"move"' in (r.request.post_data or ""): time.sleep(0.15)   # move vertraagd onderweg (netwerk/server)
            r.continue_()
        pg.add_init_script("""(() => { const f = window.fetch; window.fetch = async (u, o) => {
          if (String(u).includes('/api/cmd') && (o?.body || '').includes('"move"')) await new Promise(r => setTimeout(r, 150));
          return f(u, o); }; })();""")
        pg.goto("http://127.0.0.1:8090/?notour"); pg.wait_for_timeout(1500)
        btn = pg.locator('#dpad [data-dir="left"]'); box = btn.bounding_box()
        bad = 0
        for i in range(8):
            LOG.clear()
            pg.mouse.move(box["x"] + 10, box["y"] + 10); pg.mouse.down(); pg.wait_for_timeout(40); pg.mouse.up()
            pg.wait_for_timeout(800)
            if not LOG or LOG[-1] != "ptzstop": bad += 1
        print(f"blijft bewegen: {bad} van 8")
        b.close()
        ok = bad == 0
finally:
    srv.terminate(); srv.wait(5); shutil.rmtree(d, ignore_errors=True)
print('ALLES OK' if ok else 'ER ZIJN FOUTEN')
sys.exit(0 if ok else 1)
