r"""실행 환경 준비 (exe로 묶였을 때도 동작하도록).

- 콘솔 없는 실행(exe)에서는 sys.stdout/stderr가 None이라, 이를 쓰는 라이브러리(모델 내려받기 진행 표시 등)가 죽는다 → 대체 출력으로 교체
- 로그 파일: %APPDATA%\RealTrans\realtrans.log (처리되지 않은 오류도 기록). API 키는 기록하지 않음
- selftest: 묶인 exe에서 필요한 부품이 제대로 들어갔는지 점검 (RealTrans.exe --selftest)
"""
from __future__ import annotations

import logging
import logging.handlers
import os
import sys
import threading
from pathlib import Path
from typing import List

LOG_NAME = "realtrans"


def app_dir() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home() / ".config")
    return Path(base) / "RealTrans"


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def setup_runtime() -> logging.Logger:
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    log_path = app_dir() / "realtrans.log"
    logger = logging.getLogger(LOG_NAME)
    if not logger.handlers:
        logger.setLevel(logging.INFO)
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            h = logging.handlers.RotatingFileHandler(log_path, maxBytes=1_000_000, backupCount=2, encoding="utf-8")
            h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
            logger.addHandler(h)
        except OSError:
            logger.addHandler(logging.NullHandler())
    for name in ("stdout", "stderr"):                       # 콘솔이 없으면 None
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))

    def hook(exc_type, exc, tb):
        logger.critical("처리되지 않은 오류", exc_info=(exc_type, exc, tb))
    sys.excepthook = hook
    threading.excepthook = lambda a: logger.error("스레드 오류 (%s)", a.thread.name if a.thread else "?",
                                                   exc_info=(a.exc_type, a.exc_value, a.exc_traceback))
    logger.info("시작 (frozen=%s, python=%s)", is_frozen(), sys.version.split()[0])
    return logger


def show_message(title: str, text: str) -> None:
    """콘솔 없는 실행에서도 보이는 알림 상자."""
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, text, title, 0x10)
            return
        except Exception:
            pass
    print(f"[{title}] {text}")


def selftest() -> List[str]:
    """필요한 부품이 있는지 점검한 결과 줄 목록. 예외를 내지 않는다."""
    lines = [f"Python {sys.version.split()[0]} / frozen={is_frozen()} / platform={sys.platform}"]

    def check(label: str, fn) -> None:
        try:
            lines.append(f"OK    {label}: {fn() or ''}".rstrip(": "))
        except BaseException as e:
            lines.append(f"FAIL  {label}: {type(e).__name__}: {e}")

    def imp(name):
        return lambda: (__import__(name), "")[1]
    for mod in ("PySide6.QtWidgets", "faster_whisper", "onnxruntime", "av", "deepl", "numpy"):
        check(f"import {mod}", imp(mod))
    if sys.platform == "win32":
        check("import pyaudiowpatch", imp("pyaudiowpatch"))
    def cuda():
        from ..ss2_stt.model_loader import add_nvidia_dll_dirs
        dirs = add_nvidia_dll_dirs()
        import ctranslate2
        return f"GPU {ctranslate2.get_cuda_device_count()}개, CUDA DLL 폴더 {len(dirs)}개"
    check("GPU(CUDA)", cuda)
    def dev():
        from ..ss1_capture.capturer import list_loopback_devices
        return f"루프백 장치 {len(list_loopback_devices())}개"
    check("오디오 장치", dev)
    def vad():
        import faster_whisper, glob
        d = Path(faster_whisper.__file__).parent / "assets"
        return f"VAD 파일 {len(list(d.glob('*.onnx')))}개"
    check("faster_whisper 자산", vad)
    lines.append(f"설정/로그 폴더: {app_dir()}")
    return lines
