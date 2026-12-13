"""LoopbackCapturer / DeviceManager (SS-1) — Windows 전용 (WASAPI 루프백).

PyAudioWPatch로 시스템에서 재생되는 소리를 캡처해 16kHz 모노로 바꾸고,
UtteranceSegmenter로 발화 단위 세그먼트를 만들어 out_queue에 넣는다.

주의: WASAPI 루프백은 재생되는 소리가 없으면 데이터를 주지 않는다.
그대로 두면 마지막 발화가 끝났다는 걸 알 수 없으므로, 데이터가 없는 동안에는
흐른 시간만큼 무음을 넣어 준다 (_run).
"""
from __future__ import annotations

import queue
import threading
import time
from typing import Callable, Dict, List, Optional

import numpy as np

from ..core.messages import SAMPLE_RATE, Level, StatusEvent
from .resample import StreamResampler, to_mono
from .segmenter import SegmenterConfig, UtteranceSegmenter

StatusCallback = Callable[[StatusEvent], None]


def _pyaudio():
    try:
        import pyaudiowpatch as pyaudio
    except ImportError as e:  # Windows가 아니거나 설치 안 됨
        raise RuntimeError("PyAudioWPatch가 필요합니다: pip install PyAudioWPatch") from e
    return pyaudio


def list_loopback_devices() -> List[Dict]:
    """캡처 가능한 출력 장치(루프백) 목록 (FR-1.2)."""
    pa = _pyaudio()
    p = pa.PyAudio()
    try:
        return [{"index": d["index"], "name": d["name"],
                 "rate": int(d["defaultSampleRate"]), "channels": int(d["maxInputChannels"])}
                for d in p.get_loopback_device_info_generator()]
    finally:
        p.terminate()


def _find_loopback(p, pa, name: str):
    """name이 비어 있으면 기본 출력 장치의 루프백. 못 찾으면 (기본 장치, 경고 문구)."""
    wasapi = p.get_host_api_info_by_type(pa.paWASAPI)
    spk = p.get_device_info_by_index(wasapi["defaultOutputDevice"])
    loopbacks = list(p.get_loopback_device_info_generator())
    if not loopbacks:
        raise RuntimeError("루프백 장치를 찾지 못했습니다")
    if name:
        for d in loopbacks:
            if d["name"] == name:
                return d, None
    default = next((d for d in loopbacks if spk["name"] in d["name"]), loopbacks[0])
    warn = f"선택한 장치 '{name}'를 찾지 못해 기본 장치를 사용합니다" if name else None
    return default, warn


class LoopbackCapturer:
    def __init__(self, out_queue: "queue.Queue", on_status: Optional[StatusCallback] = None,
                 device_name: str = "", seg_config: Optional[SegmenterConfig] = None):
        self.out_queue = out_queue
        self.on_status = on_status or (lambda ev: None)
        self.device_name = device_name
        self.segmenter = UtteranceSegmenter(seg_config)
        self.last_level_db = -120.0          # 확인·보정용: 최근 입력 레벨
        self.device_label = ""
        self._raw: "queue.Queue[np.ndarray]" = queue.Queue(maxsize=400)
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._p = None
        self._stream = None
        self._lost_reported = False

    def _emit(self, level: Level, code: str, msg: str, detail: str | None = None) -> None:
        try:
            self.on_status(StatusEvent("SS-1", level, code, msg, detail))
        except Exception:
            pass

    # ---- 시작/정지 ----
    def start(self) -> None:
        pa = _pyaudio()
        self._p = pa.PyAudio()
        try:
            dev, warn = _find_loopback(self._p, pa, self.device_name)
            if warn:
                self._emit(Level.WARNING, "device_fallback", warn)
            self.device_label = dev["name"]
            self._channels = int(dev["maxInputChannels"])
            rate = int(dev["defaultSampleRate"])
            self._resampler = StreamResampler(rate, SAMPLE_RATE)

            def cb(in_data, frame_count, time_info, status):
                try:
                    self._raw.put_nowait(np.frombuffer(in_data, dtype=np.float32).copy())
                except queue.Full:
                    pass                       # 처리가 밀리면 이 조각은 버림 (캡처 스레드는 멈추지 않음)
                return (None, pa.paContinue)

            self._stream = self._p.open(
                format=pa.paFloat32, channels=self._channels, rate=rate, input=True,
                input_device_index=dev["index"], frames_per_buffer=rate // 50,
                stream_callback=cb)
        except Exception:
            self._p.terminate()
            self._p = None
            raise
        self._stop.clear()
        self._lost_reported = False
        self._thread = threading.Thread(target=self._run, name="ss1-capture", daemon=True)
        self._thread.start()
        self._emit(Level.INFO, "capture_started", f"캡처 시작: {self.device_label}")

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)
        try:
            if self._stream:
                self._stream.stop_stream()
                self._stream.close()
        except Exception:
            pass
        finally:
            self._stream = None
            if self._p:
                self._p.terminate()
                self._p = None
        for seg in self.segmenter.flush():
            self.out_queue.put(seg)
        self._emit(Level.INFO, "capture_stopped", "캡처 정지")

    # ---- 작업 스레드 ----
    def _run(self) -> None:
        last_data = time.monotonic()
        last_check = last_data
        while not self._stop.is_set():
            now = time.monotonic()
            try:
                raw = self._raw.get(timeout=0.1)
            except queue.Empty:
                raw = None
            if raw is not None:
                mono = self._resampler.process(to_mono(raw, self._channels))
                last_data = now
            else:
                gap = now - last_data           # 소리가 없는 동안 흐른 시간만큼 무음을 넣는다
                n = int(gap * SAMPLE_RATE)
                if n < SAMPLE_RATE // 10:
                    mono = None
                else:
                    mono = np.zeros(n, dtype=np.float32)
                    last_data = now
            if mono is not None and mono.size:
                rms = float(np.sqrt(np.mean(mono * mono)))
                self.last_level_db = 20 * np.log10(rms) if rms > 0 else -120.0
                for seg in self.segmenter.feed(mono):
                    self.out_queue.put(seg)
            if now - last_check >= 1.0:         # 장치 상태 확인 (FR-1.6)
                last_check = now
                self._check_device()

    def _check_device(self) -> None:
        try:
            alive = self._stream is not None and self._stream.is_active()
        except Exception:
            alive = False
        if not alive and not self._lost_reported:
            self._lost_reported = True
            self._emit(Level.ERROR, "device_lost", "오디오 장치가 끊어졌습니다 — 장치를 확인하고 ‘시작’을 다시 누르세요",
                       self.device_label)
