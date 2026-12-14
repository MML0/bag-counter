# PyInstaller recipe for the Bag Counter dashboard (one folder app: BagCounter/BagCounter[.exe]).
#   pyinstaller --noconfirm packaging/bagcounter.spec
# The app keeps its data (settings, databases, evidence, videos) next to the .exe on Windows,
# and in ~/BagCounter on macOS (see app/paths.py).
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

ROOT = Path(SPECPATH).parent
datas = [
    (str(ROOT / "app/web"), "app/web"),
    (str(ROOT / "config/camera.yaml"), "config"),
    (str(ROOT / "config/bytetrack_long.yaml"), "config"),
    (str(ROOT / "models/kise_crop_v2.pt"), "models"),
]
datas += collect_data_files("ultralytics")          # model / tracker yaml files ultralytics reads at runtime
datas += collect_data_files("imageio_ffmpeg")       # bundled ffmpeg for the evidence clips
hidden = collect_submodules("ultralytics.trackers") + ["lap", "imageio_ffmpeg", "yaml", "PIL"]
binaries = []
tv_datas, tv_bins, tv_hidden = collect_all("torchvision")   # torchvision's compiled ops (nms) must be bundled
datas += tv_datas; binaries += tv_bins; hidden += tv_hidden

a = Analysis([str(ROOT / "app/server.py")], pathex=[str(ROOT / "app")], datas=datas, binaries=binaries, hiddenimports=hidden,
             excludes=["tkinter", "matplotlib.tests", "pandas.tests", "IPython", "jupyter", "notebook"], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="BagCounter", console=True,
          icon=None, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="BagCounter")
