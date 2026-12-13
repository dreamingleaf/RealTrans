"""PipelineController (SS-4) — 캡처·인식·번역을 하나로 묶어 시작/정지한다.

- 음성 인식/번역 작업자는 처음 시작할 때 한 번 만들고 계속 살려 둔다
  (정지 → 시작을 다시 눌러도 모델을 다시 올리지 않아 빠르다). 설정(모델·키)이 바뀌면 다시 만든다.
- 시작/정지는 별도 스레드에서 하므로 화면이 멈추지 않는다.
- 결과·상태 콜백은 작업 스레드에서 불린다 (화면 쪽에서 스레드를 넘겨 받아야 함).
"""
from __future__ import annotations

import enum
import queue
import threading
from typing import Any, Callable, List, Optional

from ..core.messages import Level, StatusEvent
from ..core.settings import Settings


class State(str, enum.Enum):
    STOPPED = "stopped"
    STARTING = "starting"
    RUNNING = "running"
    STOPPING = "stopping"


class RealParts:
    """실제 부품 생성 (Windows 전용 부품은 여기서 불러옴)."""

    def make_stt(self, model, on_status, in_q, out_q):
        from ..ss2_stt.worker import SttWorker
        return SttWorker(in_q, out_q, model, on_status)

    def make_translator(self, cfg, on_status, in_q, out_q):
        from ..ss3_translate.engines import AzureEngine, DeepLEngine, GoogleEngine
        key = cfg.deepl_api_key
        from ..ss3_translate.router import TranslationRouter
        from ..ss3_translate.worker import TranslatorWorker
        engines: List[Any] = []
        if key:
            try:
                engines.append(DeepLEngine(key))
            except Exception as e:
                on_status(StatusEvent("SS-3", Level.WARNING, "engine_init", "DeepL 준비 실패", f"{type(e).__name__}: {e}"))
        elif not cfg.azure_api_key:
            on_status(StatusEvent("SS-3", Level.WARNING, "no_key", "번역 키가 없습니다 (설정에서 입력)"))
        if cfg.azure_api_key:
            engines.append(AzureEngine(cfg.azure_api_key, cfg.azure_region))
        try:
            engines.append(GoogleEngine())
        except Exception:
            pass
        return TranslatorWorker(in_q, out_q, TranslationRouter(engines, on_status), on_status=on_status)

    def make_capturer(self, out_q, on_status, device):
        from ..ss1_capture.capturer import LoopbackCapturer
        return LoopbackCapturer(out_q, on_status, device)


class PipelineController:
    def __init__(self, get_settings: Callable[[], Settings], on_translation: Callable[[Any], None],
                 on_status: Callable[[StatusEvent], None], on_state: Optional[Callable[[State], None]] = None,
                 parts: Any = None):
        self.get_settings = get_settings
        self.on_translation = on_translation
        self.on_status = on_status
        self.on_state = on_state or (lambda s: None)
        self.parts = parts or RealParts()
        self.state = State.STOPPED
        self._lock = threading.RLock()
        self._seg_q: "queue.Queue" = queue.Queue()
        self._tr_q: "queue.Queue" = queue.Queue()
        self._out_q: "queue.Queue" = queue.Queue()
        self._stt = None
        self._trans = None
        self._signature = None
        self._cap = None
        self._pump: Optional[threading.Thread] = None
        self._pump_stop = threading.Event()

    # ---- 공개 API ----
    def start(self) -> None:
        with self._lock:
            if self.state != State.STOPPED:
                return
            self._set(State.STARTING)
        threading.Thread(target=self._do_start, name="ss4-start", daemon=True).start()

    def stop(self) -> None:
        with self._lock:
            if self.state not in (State.RUNNING, State.STARTING):
                return
            starting = self.state == State.STARTING
            self._set(State.STOPPING)
        threading.Thread(target=self._do_stop, args=(starting,), name="ss4-stop", daemon=True).start()

    def shutdown(self) -> None:
        """프로그램 종료 시: 모든 작업자 정리."""
        self._stop_capture()
        self._teardown_workers()
        self._pump_stop.set()
        with self._lock:
            self._set(State.STOPPED)

    # ---- 내부 ----
    def _set(self, s: State) -> None:
        self.state = s
        try:
            self.on_state(s)
        except Exception:
            pass

    def _capture_status(self, ev: StatusEvent) -> None:
        """캡처에서 온 상태 전달. 장치가 끊기면 정지 상태로 돌려 사용자가 다시 시작할 수 있게 한다."""
        try:
            self.on_status(ev)
        except Exception:
            pass
        if ev.code == "device_lost":
            self.stop()

    def _status(self, level: Level, code: str, msg: str, detail: Optional[str] = None) -> None:
        try:
            self.on_status(StatusEvent("SS-4", level, code, msg, detail))
        except Exception:
            pass

    def _ensure_workers(self, s: Settings) -> bool:
        sig = (s.stt_model, s.deepl_api_key, s.azure_api_key, s.azure_region)
        if self._signature != sig:
            self._teardown_workers()
        if self._stt is None:
            self._stt = self.parts.make_stt(s.stt_model, self.on_status, self._seg_q, self._tr_q)
            self._stt.start()
            self._trans = self.parts.make_translator(s, self.on_status, self._tr_q, self._out_q)
            self._trans.start()
            self._signature = sig
            if self._pump is None or not self._pump.is_alive():
                self._pump_stop.clear()
                self._pump = threading.Thread(target=self._pump_loop, name="ss4-pump", daemon=True)
                self._pump.start()
        self._stt.ready.wait()
        if getattr(self._stt, "failed", False):
            self._teardown_workers()
            return False
        return True

    def _teardown_workers(self) -> None:
        for w in (self._stt, self._trans):
            if w is not None:
                try:
                    w.stop()
                except Exception:
                    pass
        self._stt = self._trans = None
        self._signature = None

    def _do_start(self) -> None:
        try:
            s = self.get_settings()
            if not self._ensure_workers(s):
                self._status(Level.ERROR, "start_failed", "음성 인식을 준비하지 못해 시작하지 못했습니다")
                with self._lock:
                    self._set(State.STOPPED)
                return
            with self._lock:
                if self.state != State.STARTING:      # 준비 중에 정지가 눌림
                    return
            self._cap = self.parts.make_capturer(self._seg_q, self._capture_status, s.capture_device)
            self._cap.start()
            with self._lock:
                if self.state == State.STARTING:
                    self._set(State.RUNNING)
        except Exception as e:
            self._status(Level.ERROR, "start_failed", "시작 중 오류", f"{type(e).__name__}: {e}")
            self._stop_capture()
            with self._lock:
                self._set(State.STOPPED)

    def _stop_capture(self) -> None:
        cap, self._cap = self._cap, None
        if cap is not None:
            try:
                cap.stop()
            except Exception as e:
                self._status(Level.WARNING, "stop_error", "캡처 정지 중 오류", f"{type(e).__name__}: {e}")

    def _do_stop(self, was_starting: bool) -> None:
        self._stop_capture()
        with self._lock:
            self._set(State.STOPPED)

    def _pump_loop(self) -> None:
        while not self._pump_stop.is_set():
            try:
                item = self._out_q.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                self.on_translation(item)
            except Exception:
                pass
