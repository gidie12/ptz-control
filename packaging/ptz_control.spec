# -*- mode: python ; coding: utf-8 -*-
# PyInstaller-recept voor de losse app. Bouwen (vanuit de hoofdmap van de repo):
#   pip install -r packaging/requirements-build.txt
#   pyinstaller --noconfirm packaging/ptz_control.spec
# Resultaat in dist/: Windows "PTZ Control.exe" (één bestand), macOS "PTZ Control.app".
# Een Windows-exe moet op Windows gebouwd worden en een Mac-app op een Mac (geen kruis-bouwen);
# dat doet .github/workflows/build.yml automatisch.
import os
import sys

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))  # noqa: F821 (SPECPATH komt van PyInstaller)
VERSION = os.environ.get("PTZ_VERSION", "0.0.0").lstrip("v")
# versie meebakken voor de updatecontrole (updater.py leest version.txt uit de app)
_VFILE = os.path.join(ROOT, "build", "version.txt")
os.makedirs(os.path.dirname(_VFILE), exist_ok=True)
with open(_VFILE, "w", encoding="utf-8") as _f:
    _f.write(VERSION)
# 🧑 Statistiek: ingebouwd adres + token (GitHub-secrets PTZ_STAT_URL / PTZ_STAT_TOKEN in de bouw-workflow). Dan staat
# de statistiek in de losse app standaard aan (telemetrie.py). Het token staat licht versleuteld in statistiek.json;
# zonder secrets geen bestand en blijft de statistiek uit tot iemand zelf een adres en token invult.
sys.path.insert(0, ROOT)
import telemetrie as _tm  # noqa: E402
_SFILE = os.path.join(ROOT, "build", "statistiek.json")
_STAT_URL, _STAT_TOKEN = os.environ.get("PTZ_STAT_URL", "").strip(), os.environ.get("PTZ_STAT_TOKEN", "").strip()
if _STAT_URL and _STAT_TOKEN:
    import json as _json  # noqa: E402
    with open(_SFILE, "w", encoding="utf-8") as _f:
        _json.dump({"url": _tm.norm_url(_STAT_URL), "token": _tm.mask(_STAT_TOKEN)}, _f)
    _STAT_DATA = [(_SFILE, ".")]
    print("Statistiek: ingebouwd adres", _tm.norm_url(_STAT_URL))
else:
    if os.path.exists(_SFILE):
        os.remove(_SFILE)
    _STAT_DATA = []
    print("Statistiek: geen ingebouwd adres (secrets PTZ_STAT_URL/PTZ_STAT_TOKEN niet gezet)")
# Persoonsdetector voor 'persoon volgen' (YOLOX-tiny, Apache 2.0): eerst packaging/haal_model.py draaien.
# Zonder dit bestand herkent de app alleen hele personen (HOG), dus geen half silhouet bij inzoomen.
# 🧑 Plus de gezichtsmodellen (YuNet, MIT; SFace int8, Apache 2.0) voor 'gezicht aanklikken om te volgen'.
MODELS = [os.path.join(ROOT, "models", n) for n in
          ("yolox_tiny.onnx", "face_detection_yunet_2023mar.onnx", "face_recognition_sface_2021dec_int8.onnx")]
for _m in MODELS:
    if not os.path.isfile(_m):
        raise SystemExit(f"models/{os.path.basename(_m)} ontbreekt: draai eerst  python packaging/haal_model.py")
ICO = os.path.join(ROOT, "app", "ptz.ico")
ICNS = os.path.join(ROOT, "PTZ Control.app", "Contents", "Resources", "AppIcon.icns")

a = Analysis(  # noqa: F821
    [os.path.join(ROOT, "ptz_control.py")],
    pathex=[ROOT],
    datas=[(os.path.join(ROOT, "index.html"), "."), (os.path.join(ROOT, "app", "icon.png"), "."), (_VFILE, ".")] + [(m, "models") for m in MODELS] + [
           # herkomst en licentie van overgenomen werk (Churchfront Video, YOLOX, SFace: Apache 2.0; YuNet: MIT)
           (os.path.join(ROOT, "NOTICE"), "."), (os.path.join(ROOT, "LICENSE-Apache-2.0.txt"), ".")] + _STAT_DATA,
    hiddenimports=["backup", "youtube", "updater", "wininstall", "tracker", "midi", "roland_v1hd", "actlog", "oefen", "liederen", "telemetrie", "mido", "mido.backends.rtmidi", "rtmidi", "certifi", "pystray", "PIL.Image"]
    + (["pystray._win32"] if sys.platform == "win32" else ["pystray._darwin", "AppKit", "Foundation"] if sys.platform == "darwin" else []),
    # YOLO/torch is te groot voor de losse app: volgen gebruikt daar YOLOX (ONNX) via OpenCV (cv2.dnn)
    excludes=["ultralytics", "torch", "torchvision", "matplotlib", "tkinter", "pandas", "scipy", "IPython", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)  # noqa: F821

if sys.platform == "darwin":
    exe = EXE(  # noqa: F821
        pyz, a.scripts, [], exclude_binaries=True, name="PTZ Control",
        console=False, argv_emulation=False, icon=ICNS, upx=False,
    )
    coll = COLLECT(exe, a.binaries, a.datas, name="PTZ Control", upx=False)  # noqa: F821
    app = BUNDLE(  # noqa: F821
        coll, name="PTZ Control.app", icon=ICNS, bundle_identifier="nl.hesselsit.ptzcontrol", version=VERSION,
        info_plist={
            "CFBundleName": "PTZ Control",
            "CFBundleDisplayName": "PTZ Control",
            "CFBundleShortVersionString": VERSION,
            "LSUIElement": True,              # geen Dock-icoon: de app zit in de menubalk
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "11.0",
            # macOS 15+: zonder deze tekst kan de app de camera's in het lokale netwerk niet bereiken
            "NSLocalNetworkUsageDescription": "PTZ Control bedient de PTZ-camera's in het lokale netwerk.",
        },
    )
else:
    exe = EXE(  # noqa: F821
        pyz, a.scripts, a.binaries, a.datas, [], name="PTZ Control",
        console=False,                       # geen zwart venster; icoon in het systeemvak
        icon=ICO, upx=False, runtime_tmpdir=None,
    )
