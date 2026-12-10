# PyInstaller spec for Client Assistant (onedir).   uv run pyinstaller packaging/assistant.spec
# Models are NOT bundled: they are downloaded on first run, or copied by the installer.
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

ROOT = Path(SPECPATH).parent

a = Analysis(
    [str(ROOT / "packaging" / "launcher.py")],
    pathex=[str(ROOT / "src")],
    binaries=collect_dynamic_libs("ctranslate2"),
    # config/ is copied next to the exe by build.ps1, so the owner can edit the allowlist there.
    datas=collect_data_files("faster_whisper"),
    hiddenimports=["pystray._win32", "llama_cpp", "assistant.ui.window"],
    excludes=["scipy", "sklearn", "tflite_runtime", "matplotlib", "tkinter", "IPython",
              "pytest", "hypothesis", "pandas", "torch", "mypy", "mypyc", "ruff", "PyInstaller", "setuptools", "_pytest"],
    noarchive=False,
)

# Exclude llama-cpp-python's own DLLs: they crash on older CPUs. The verified llama.cpp runtime
# in the models folder is used instead (assistant.brain.llm.use_runtime).
a.binaries = [b for b in a.binaries if not b[0].replace("\\", "/").startswith("llama_cpp/")]
a.datas = [d for d in a.datas if not (d[0].replace("\\", "/").startswith("llama_cpp/lib")
                                      or d[0].lower().endswith((".dll", ".lib")) and "llama_cpp" in d[0])]

pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="ClientAssistant",
    console=False,
    version=str(ROOT / "packaging" / "version_info.txt"),
    icon=str(ROOT / "packaging" / "ClientAssistant.ico"),  # packaging/make_icon.py
)
coll = COLLECT(exe, a.binaries, a.datas, name="ClientAssistant")
