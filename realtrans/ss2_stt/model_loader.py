"""ModelLoader (SS-2) — 모델 크기 선택, GPU/CPU 자동 전환, 준비 상태 알림.

FR-2.2 모델 크기 선택 / FR-2.3 GPU 가능하면 GPU, 아니면 CPU / FR-2.6 준비 중·준비 완료 알림
NFR-2 환경 설정 없이 GPU 유무와 상관없이 동작

GPU 사용 가능 여부는 "모델 로드 + 1초 무음 시험 추론"이 실제로 성공하는지로 판단한다.
(CUDA 라이브러리가 없으면 로드는 되고 첫 추론에서 오류가 나는 경우가 있기 때문)
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, List, Optional, Tuple

import numpy as np

from ..core.messages import SAMPLE_RATE, Level, StatusEvent

StatusCallback = Callable[[StatusEvent], None]
ModelFactory = Callable[[str, str, str], Any]   # (모델 이름, device, compute_type) -> 모델


@dataclass
class LoadedModel:
    model: Any
    device: str            # "cuda" / "cpu"
    compute_type: str
    model_name: str

    @property
    def label(self) -> str:
        return "GPU (CUDA)" if self.device == "cuda" else "CPU"


def add_nvidia_dll_dirs() -> List[str]:
    """pip로 설치한 nvidia-cublas-cu12 / nvidia-cudnn-cu12의 DLL 폴더를 검색 경로에 추가 (Windows)."""
    if sys.platform != "win32":
        return []
    added: List[str] = []
    bases = list(sys.path)
    meipass = getattr(sys, "_MEIPASS", None)       # exe(폴더형)로 묶인 경우 동봉된 DLL 위치
    if meipass:
        bases.insert(0, meipass)
    for base in bases:
        nv = Path(base) / "nvidia"
        if not nv.is_dir():
            continue
        for bindir in nv.glob("*/bin"):
            try:
                os.add_dll_directory(str(bindir))
                os.environ["PATH"] = str(bindir) + os.pathsep + os.environ.get("PATH", "")
                added.append(str(bindir))
            except OSError:
                pass
    return added


def _default_factory(name: str, device: str, compute_type: str) -> Any:
    from faster_whisper import WhisperModel
    return WhisperModel(name, device=device, compute_type=compute_type)


def _cuda_visible() -> bool:
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


class ModelLoader:
    def __init__(self, model_name: str = "small", on_status: Optional[StatusCallback] = None,
                 model_factory: Optional[ModelFactory] = None, force_device: Optional[str] = None,
                 cuda_check: Optional[Callable[[], bool]] = None):
        self.model_name = model_name
        self.on_status = on_status or (lambda ev: None)
        self.factory = model_factory or _default_factory
        self.force_device = force_device           # 시험용: "cpu" 또는 "cuda"
        self._cuda_check = cuda_check or _cuda_visible

    def _emit(self, level: Level, code: str, msg: str, detail: str | None = None) -> None:
        try:
            self.on_status(StatusEvent("SS-2", level, code, msg, detail))
        except Exception:
            pass

    def _attempts(self) -> List[Tuple[str, str]]:
        if self.force_device == "cpu":
            return [("cpu", "int8")]
        if self.force_device == "cuda":
            return [("cuda", "float16")]
        if self._cuda_check():
            return [("cuda", "float16"), ("cpu", "int8")]
        return [("cpu", "int8")]

    @staticmethod
    def _warmup(model: Any) -> None:
        segs, _ = model.transcribe(np.zeros(SAMPLE_RATE, dtype=np.float32),
                                   beam_size=1, vad_filter=False)
        list(segs)                                 # 제너레이터를 끝까지 돌려야 실제 추론이 실행됨

    def load(self) -> LoadedModel:
        self._emit(Level.INFO, "model_loading",
                   f"음성 인식 모델 준비 중: {self.model_name} (처음 한 번은 내려받느라 오래 걸릴 수 있음)")
        add_nvidia_dll_dirs()
        last_err: Optional[BaseException] = None
        for device, compute in self._attempts():
            try:
                model = self.factory(self.model_name, device, compute)
                self._warmup(model)
            except Exception as e:                 # 로드 실패, CUDA 라이브러리 누락, 메모리 부족 등
                last_err = e
                if device == "cuda":
                    self._emit(Level.WARNING, "gpu_unavailable",
                               "GPU를 사용할 수 없어 CPU로 전환합니다", f"{type(e).__name__}: {e}")
                continue
            loaded = LoadedModel(model, device, compute, self.model_name)
            self._emit(Level.INFO, "model_ready",
                       f"음성 인식 준비 완료: {self.model_name} / {loaded.label}", loaded.label)
            return loaded
        self._emit(Level.ERROR, "model_failed", "음성 인식 모델을 불러오지 못했습니다 — 처음 실행이면 인터넷 연결을 확인하세요", str(last_err))
        raise RuntimeError(f"모델 로드 실패: {last_err}")
