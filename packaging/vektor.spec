# PyInstaller build of Vektor: one folder (dist/Vektor) with two programs sharing the same files:
#   Vektor.exe      the app (no console window)
#   vektor-cli.exe  the same program with a console, used internally to run helper modules through a pipe
# Build:  pyinstaller packaging/vektor.spec --noconfirm   (from the repository root)
import os
import sys
from PyInstaller.utils.hooks import collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
sys.path.insert(0, ROOT)
from vektor import __version__  # noqa: E402

ICON = os.path.join(ROOT, "vektor", "ui", "assets", "vektor.ico")
WIN = sys.platform == "win32"
hidden = collect_submodules("vektor")
if WIN:   # Vektor's own windows (WebView2 through pywebview); its PyInstaller hook brings the WebView2 DLLs
    hidden += ["webview", "webview.platforms.edgechromium", "webview.platforms.winforms", "clr", "clr_loader"]
datas = [(os.path.join(ROOT, "vektor", "ui"), os.path.join("vektor", "ui"))]
excludes = ["tkinter", "unittest", "pydoc", "test", "lib2to3", "PyQt5", "PyQt6", "PySide2", "PySide6", "gi", "qtpy"]

version_file = None
if WIN:
    parts = (__version__.split(".") + ["0", "0", "0"])[:4]
    nums = ", ".join(str(int("".join(c for c in p if c.isdigit()) or 0)) for p in parts)
    version_file = os.path.join(SPECPATH, "build", "version_info.txt")
    os.makedirs(os.path.dirname(version_file), exist_ok=True)
    with open(version_file, "w", encoding="utf-8") as f:
        f.write(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers=({nums}), prodvers=({nums}), mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[StringFileInfo([StringTable('040904B0', [
    StringStruct('CompanyName', 'Anwar Khan'),
    StringStruct('FileDescription', 'Vektor motion engine'),
    StringStruct('FileVersion', '{__version__}'),
    StringStruct('InternalName', 'Vektor'),
    StringStruct('LegalCopyright', 'Copyright (c) 2026 Anwar Khan'),
    StringStruct('OriginalFilename', 'Vektor.exe'),
    StringStruct('ProductName', 'Vektor'),
    StringStruct('ProductVersion', '{__version__}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])])
""")

a = Analysis([os.path.join(SPECPATH, "vektor_app.py")], pathex=[ROOT], datas=datas, hiddenimports=hidden,
             excludes=excludes, noarchive=False)
pyz = PYZ(a.pure)
app = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Vektor", console=False, icon=ICON if WIN else None,
          version=version_file, upx=False)
cli = EXE(pyz, a.scripts, [], exclude_binaries=True, name="vektor-cli", console=True, icon=ICON if WIN else None,
          version=version_file, upx=False)
coll = COLLECT(app, cli, a.binaries, a.datas, name="Vektor", upx=False)
