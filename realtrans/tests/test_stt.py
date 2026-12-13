import queue, time, types
import numpy as np
from realtrans.core.messages import AudioSegment, Kind, Level
from realtrans.ss2_stt import result_filter as rf
from realtrans.ss2_stt.model_loader import ModelLoader
from realtrans.ss2_stt.recognizer import Recognizer
from realtrans.ss2_stt.worker import SttWorker, coalesce_pending

def seg(uid, kind, sec=1.0):
    return AudioSegment(uid, kind, np.zeros(int(16000 * sec), dtype=np.float32), 0.0)

class FakeModel:
    """faster-whisper 모델 흉내. script: 호출마다 (language, [(text, no_speech, logprob)...])"""
    def __init__(self, script=None, delay=0.0, fail_on_call=False):
        self.script = list(script or []); self.calls = []; self.delay = delay; self.fail = fail_on_call
    def transcribe(self, audio, **kw):
        self.calls.append(kw)
        if self.fail: raise RuntimeError("Library cublas64_12.dll is not found")
        time.sleep(self.delay)
        lang, items = self.script.pop(0) if self.script else ("en", [("hello world", 0.0, -0.3)])
        segs = [types.SimpleNamespace(text=t, no_speech_prob=n, avg_logprob=l) for t, n, l in items]
        return iter(segs), types.SimpleNamespace(language=lang)

# ---- 필터 (FR-2.4, 2.5) ----
def test_filter_empty_and_symbols():
    for t in ["", "   ", "♪", "♪ ♪ ♪", "...", "[Music]", "(applause)"]:
        assert rf.is_junk(t), t

def test_filter_known_hallucination_only_when_whole_sentence():
    assert rf.is_junk("Thanks for watching!")
    assert not rf.is_junk("Thanks for watching my brother, he is sick")

def test_filter_repetition():
    assert rf.is_junk("you you you you you you you you")
    assert rf.is_junk("I'm sorry. I'm sorry. I'm sorry. I'm sorry. I'm sorry.")
    assert not rf.is_junk("we will go to the store and then we will go home")

def test_filter_normal_text_kept():
    assert not rf.is_junk("Hello, how are you doing today?")

def test_korean_detected():
    assert rf.is_korean("ko") and not rf.is_korean("en")

# ---- 인식기 ----
def test_recognizer_returns_transcript_with_ids_and_kind():   # FR-2.7
    r = Recognizer(FakeModel([("en", [("Hello there", 0.0, -0.2)])]))
    t = r.transcribe(seg(7, Kind.INTERIM))
    assert (t.utt_id, t.kind, t.text, t.language) == (7, Kind.INTERIM, "Hello there", "en")

def test_recognizer_drops_korean():                            # FR-2.4
    r = Recognizer(FakeModel([("ko", [("안녕하세요", 0.0, -0.2)])]))
    assert r.transcribe(seg(1, Kind.FINAL)) is None

def test_recognizer_drops_empty_and_hallucination():           # FR-2.5
    r = Recognizer(FakeModel([("en", []), ("en", [("you you you you you you you", 0.0, -0.5)])]))
    assert r.transcribe(seg(1, Kind.FINAL)) is None
    assert r.transcribe(seg(2, Kind.FINAL)) is None

def test_recognizer_drops_low_confidence_non_speech():
    r = Recognizer(FakeModel([("en", [("Thank you", 0.9, -1.8), ("Real sentence here", 0.1, -0.3)])]))
    assert r.transcribe(seg(1, Kind.FINAL)).text == "Real sentence here"

def test_recognizer_interim_is_fast_final_is_accurate():
    m = FakeModel(); r = Recognizer(m)
    r.transcribe(seg(1, Kind.INTERIM)); r.transcribe(seg(1, Kind.FINAL))
    assert m.calls[0]["beam_size"] == 1 and m.calls[1]["beam_size"] == 5
    assert all(c["condition_on_previous_text"] is False for c in m.calls)

# ---- 모델 로더 (FR-2.3, 2.6, NFR-2) ----
def collect(): 
    ev = []; return ev, ev.append

def test_loader_uses_gpu_when_it_works():
    ev, cb = collect(); calls = []
    def factory(n, d, c): calls.append((d, c)); return FakeModel()
    l = ModelLoader("small", cb, factory, cuda_check=lambda: True).load()
    assert l.device == "cuda" and calls == [("cuda", "float16")]
    assert [e.code for e in ev] == ["model_loading", "model_ready"] and "GPU" in l.label

def test_loader_falls_back_to_cpu_when_gpu_warmup_fails():
    ev, cb = collect()
    def factory(n, d, c): return FakeModel(fail_on_call=(d == "cuda"))   # 로드는 되지만 첫 추론에서 오류
    l = ModelLoader("small", cb, factory, cuda_check=lambda: True).load()
    assert l.device == "cpu" and l.compute_type == "int8"
    assert [e.code for e in ev] == ["model_loading", "gpu_unavailable", "model_ready"]

def test_loader_falls_back_when_gpu_load_raises():
    def factory(n, d, c):
        if d == "cuda": raise RuntimeError("CUDA out of memory")
        return FakeModel()
    assert ModelLoader("small", None, factory, cuda_check=lambda: True).load().device == "cpu"

def test_loader_cpu_only_when_no_cuda():
    calls = []
    def factory(n, d, c): calls.append(d); return FakeModel()
    ModelLoader("small", None, factory, cuda_check=lambda: False).load()
    assert calls == ["cpu"]

def test_loader_all_fail_raises_and_reports():
    ev, cb = collect()
    def factory(n, d, c): raise RuntimeError("boom")
    try:
        ModelLoader("small", cb, factory, cuda_check=lambda: False).load(); assert False
    except RuntimeError: pass
    assert ev[-1].code == "model_failed" and ev[-1].level == Level.ERROR

# ---- 밀린 중간 결과 건너뛰기 (FR-2.8) ----
def test_coalesce_keeps_latest_interim_and_all_finals():
    items = [seg(1, Kind.INTERIM), seg(1, Kind.INTERIM), seg(1, Kind.FINAL),
             seg(2, Kind.INTERIM), seg(2, Kind.INTERIM)]
    out = coalesce_pending(items)
    assert [(s.utt_id, s.kind) for s in out] == [(1, Kind.FINAL), (2, Kind.INTERIM)]
    assert out[1] is items[4]                      # 가장 최신 중간

def test_coalesce_never_drops_final():
    items = [seg(i, Kind.FINAL) for i in range(5)]
    assert coalesce_pending(items) == items

# ---- 워커 ----
def run_worker(model, feed, wait=1.5):
    inq, outq = queue.Queue(), queue.Queue(); ev, cb = collect()
    w = SttWorker(inq, outq, "small", cb, model_factory=lambda n, d, c: model, force_device="cpu")
    w.start(); assert w.ready.wait(3)
    for s in feed: inq.put(s)
    time.sleep(wait); w.stop()
    res = []
    while not outq.empty(): res.append(outq.get())
    return w, res, ev

def test_worker_end_to_end_and_status():                       # FR-2.6
    w, res, ev = run_worker(FakeModel(), [seg(1, Kind.INTERIM), seg(1, Kind.FINAL)], 1.0)
    assert [r.kind for r in res] == [Kind.INTERIM, Kind.FINAL] or Kind.FINAL in [r.kind for r in res]
    assert Kind.FINAL in [r.kind for r in res]
    assert "model_ready" in [e.code for e in ev] and w.mode_label == "CPU"

def test_worker_skips_stale_interims_when_busy():              # FR-2.8
    slow = FakeModel(delay=0.3)
    # 처리 중에 같은 발화의 중간이 쌓이고 최종이 들어옴
    inq, outq = queue.Queue(), queue.Queue()
    w = SttWorker(inq, outq, "small", None, model_factory=lambda n, d, c: slow, force_device="cpu")
    w.start(); assert w.ready.wait(3)
    inq.put(seg(1, Kind.INTERIM)); time.sleep(0.1)            # 이게 처리되는 동안
    for _ in range(4): inq.put(seg(1, Kind.INTERIM))         # 중간 4개가 쌓임
    inq.put(seg(1, Kind.FINAL))
    time.sleep(2.0); w.stop()
    kinds = []
    while not outq.empty(): kinds.append(outq.get().kind)
    assert kinds.count(Kind.FINAL) == 1                       # 최종은 유지
    assert w.skipped_interims >= 4 and len(slow.calls) <= 3    # 쌓인 중간은 건너뜀

def test_worker_survives_recognition_error():
    class Flaky(FakeModel):
        n = 0
        def transcribe(self, audio, **kw):
            Flaky.n += 1
            if Flaky.n == 2: raise RuntimeError("one-off")      # 1회는 시험 추론, 2회째 실패
            return super().transcribe(audio, **kw)
    w, res, ev = run_worker(Flaky(), [seg(1, Kind.FINAL), seg(2, Kind.FINAL)], 1.5)
    assert any(e.code == "stt_error" for e in ev) and len(res) == 1

def test_worker_reports_model_failure():
    inq, outq = queue.Queue(), queue.Queue(); ev, cb = collect()
    def bad(n, d, c): raise RuntimeError("x")
    w = SttWorker(inq, outq, "small", cb, model_factory=bad, force_device="cpu")
    w.start(); w.ready.wait(3); w.stop()
    assert w.failed and any(e.code == "model_failed" for e in ev)
