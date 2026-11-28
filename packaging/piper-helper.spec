# PyInstaller spec for the GPL-3.0 speech helper. Built from the piper-helper environment:
#   uv run --project piper-helper --group build pyinstaller packaging/piper-helper.spec
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

ROOT = Path(SPECPATH).parent

a = Analysis(
    [str(ROOT / "piper-helper" / "piper_helper.py")],
    binaries=collect_dynamic_libs("piper"),
    datas=collect_data_files("piper"),
    excludes=["tkinter", "matplotlib"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="piper-helper", console=False)
coll = COLLECT(exe, a.binaries, a.datas, name="piper-helper")
