"""장치 없이 LoopbackCapturer의 작업 스레드 로직만 검증 (가짜 스트림 사용)."""
import queue, threading, time
import numpy as np
from realtrans.core.messages import Kind
from realtrans.ss1_capture.capturer import LoopbackCapturer
from realtrans.ss1_capture.resample import StreamResampler

class FakeStream:
    def __init__(self): self.active = True
    def is_active(self): return self.active

def make():
    q = queue.Queue(); events = []
    c = LoopbackCapturer(q, on_status=events.append)
    c._channels = 1; c._resampler = StreamResampler(16000, 16000); c._stream = FakeStream()
    return c, q, events

def start(c):
    th = threading.Thread(target=c._run, daemon=True); th.start(); return th

def test_final_emitted_when_playback_stops():
    """소리가 끝나 데이터가 안 와도(루프백 특성), 무음 주입으로 최종 세그먼트가 나와야 한다."""
    c, q, _ = make(); th = start(c)
    t = np.arange(16000 * 2) / 16000
    audio = (0.1 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    for i in range(0, len(audio), 320):             # 실시간 속도로 2초 재생
        c._raw.put(audio[i:i + 320]); time.sleep(0.02)
    time.sleep(1.8)                                  # 이후 데이터 없음
    c._stop.set(); th.join(2)
    kinds = []
    while not q.empty(): kinds.append(q.get().kind)
    assert Kind.FINAL in kinds

def test_device_lost_reported_once():
    c, q, events = make(); th = start(c)
    c._stream.active = False
    time.sleep(2.5)
    c._stop.set(); th.join(2)
    lost = [e for e in events if e.code == "device_lost"]
    assert len(lost) == 1
