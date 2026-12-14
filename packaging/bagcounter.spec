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

VERSION = {} ; exec((ROOT / "app/version.py").read_text(), VERSION); VERSION = VERSION["__version__"]
nums = tuple(int(x) for x in VERSION.split(".")) + (0,)
VFILE = Path(workpath) / "version_info.txt"; VFILE.parent.mkdir(parents=True, exist_ok=True)
VFILE.write_text(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={nums}, prodvers={nums}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'MML0'), StringStruct('FileDescription', 'Bag Counter'),
      StringStruct('FileVersion', '{VERSION}'), StringStruct('InternalName', 'BagCounter'),
      StringStruct('OriginalFilename', 'BagCounter.exe'), StringStruct('ProductName', 'Bag Counter'),
      StringStruct('ProductVersion', '{VERSION}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])])
""")

a = Analysis([str(ROOT / "app/server.py")], pathex=[str(ROOT / "app")], datas=datas, binaries=binaries, hiddenimports=hidden,
             excludes=["tkinter", "matplotlib.tests", "pandas.tests", "IPython", "jupyter", "notebook"], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="BagCounter", console=True,
          icon=None, upx=False, version=str(VFILE))
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="BagCounter")
