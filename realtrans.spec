# -*- mode: python ; coding: utf-8 -*-
# 폴더형 배포: dist\RealTrans\RealTrans.exe  (CUDA 라이브러리 포함)
from PyInstaller.utils.hooks import collect_all, collect_dynamic_libs

datas, binaries, hiddenimports = [], [], []


def grab(pkg):
    try:
        d, b, h = collect_all(pkg)
        datas.extend(d); binaries.extend(b); hiddenimports.extend(h)
        print(f"[spec] 포함: {pkg}")
    except Exception as e:
        print(f"[spec] 건너뜀: {pkg} ({type(e).__name__}: {e})")


for pkg in ("faster_whisper", "ctranslate2", "onnxruntime", "av", "tokenizers", "pyaudiowpatch",
            "deepl", "deep_translator"):
    grab(pkg)

for pkg in ("nvidia.cublas", "nvidia.cudnn"):          # GPU 가속용 DLL (없으면 CPU로 동작)
    try:
        binaries.extend(collect_dynamic_libs(pkg))
        print(f"[spec] CUDA DLL 포함: {pkg}")
    except Exception as e:
        print(f"[spec] CUDA DLL 건너뜀: {pkg} ({type(e).__name__})")

a = Analysis(
    ["run_realtrans.py"],
    pathex=["."],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports + ["realtrans.app"],
    excludes=["tkinter", "matplotlib", "torch", "torchaudio", "tensorflow", "IPython", "pytest",
              "PyQt5", "PyQt6", "PySide2", "scipy", "pandas"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="RealTrans", console=False, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="RealTrans")
