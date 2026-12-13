"""SttWorker (SS-2) — 입력 큐의 세그먼트를 인식해 출력 큐로 보내는 작업 스레드.

FR-2.8 인식이 밀려 있을 때는 같은 발화의 오래된 중간 세그먼트를 건너뛰고
        가장 최신 것을 처리하며, 최종 세그먼트는 건너뛰지 않는다.
"""
from __future__ import annotations

import queue
import threading
import time
from collections import deque
from typing import Callable, Deque, List, Optional, Tuple

from ..core.messages import AudioSegment, Kind, Level, StatusEvent
from .model_loader import LoadedModel, ModelFactory, ModelLoader
from .recognizer import Recognizer, RecognizerConfig

StatusCallback = Callable[[StatusEvent], None]


def coalesce_pending(items: List[AudioSegment]) -> List[AudioSegment]:
    """같은 발화(utt_id)의 중간 세그먼트는 뒤에 같은 발화 항목이 있으면 버린다. 최종은 항상 유지."""
    last_idx = {}
    for i, s in enumerate(items):
        last_idx[s.utt_id] = i
    return [s for i, s in enumerate(items) if s.kind == Kind.FINAL or last_idx[s.utt_id] == i]


class SttWorker:
    def __init__(self, in_queue: "queue.Queue", out_queue: "queue.Queue", model_name: str = "small",
                 on_status: Optional[StatusCallback] = None, model_factory: Optional[ModelFactory] = None,
                 rec_config: Optional[RecognizerConfig] = None, force_device: Optional[str] = None):
        self.in_q, self.out_q = in_queue, out_queue
        self.on_status = on_status or (lambda ev: None)
        self.loader = ModelLoader(model_name, self.on_status, model_factory, force_device)
        self.rec_config = rec_config
        self.loaded: Optional[LoadedModel] = None
        self.ready = threading.Event()
        self.failed = False
        self.skipped_interims = 0
        # (발화 ID, 종류, 오디오 길이, 걸린 시간) — 최근 기록, 지연 시간 확인용
        self.stats: Deque[Tuple[int, Kind, float, float]] = deque(maxlen=200)
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    @property
    def mode_label(self) -> str:
        return self.loaded.label if self.loaded else ""

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="ss2-stt", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=10)

    def _emit(self, level: Level, code: str, msg: str, detail: str | None = None) -> None:
        try:
            self.on_status(StatusEvent("SS-2", level, code, msg, detail))
        except Exception:
            pass

    def _run(self) -> None:
        try:
            self.loaded = self.loader.load()
        except Exception:
            self.failed = True
            self.ready.set()
            return
        recognizer = Recognizer(self.loaded.model, self.rec_config)
        self.ready.set()
        while not self._stop.is_set():
            try:
                first = self.in_q.get(timeout=0.2)
            except queue.Empty:
                continue
            pending = [first]
            while True:                                  # 밀려 있던 항목을 모두 꺼낸다
                try:
                    pending.append(self.in_q.get_nowait())
                except queue.Empty:
                    break
            kept = coalesce_pending(pending)
            self.skipped_interims += len(pending) - len(kept)
            for seg in kept:
                t0 = time.monotonic()
                try:
                    tr = recognizer.transcribe(seg)
                except Exception as e:                   # 한 세그먼트가 실패해도 계속 동작
                    self._emit(Level.WARNING, "stt_error", "음성 인식 중 오류", f"{type(e).__name__}: {e}")
                    continue
                self.stats.append((seg.utt_id, seg.kind, seg.duration, time.monotonic() - t0))
                if tr is not None:
                    self.out_q.put(tr)
