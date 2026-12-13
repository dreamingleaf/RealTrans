import queue, time
import pytest
from realtrans.core.messages import Kind, Level, Transcript
from realtrans.ss3_translate.engines import DeepLEngine, GoogleEngine, TranslationError
from realtrans.ss3_translate.limiter import CallLimiter
from realtrans.ss3_translate.router import AllEnginesFailed, TranslationRouter
from realtrans.ss3_translate.worker import TranslatorWorker, coalesce_transcripts

def T(uid, kind, text, origin=0.0): return Transcript(uid, kind, text, "en", 0.0, origin)

class FakeEngine:
    def __init__(self, name, fail=None, delay=0.0):
        self.name, self.fail, self.delay, self.calls = name, fail, delay, []
    def translate(self, text):
        self.calls.append(text); time.sleep(self.delay)
        if self.fail: raise self.fail
        return f"[{self.name}]{text}"

class Clock:
    def __init__(self): self.t = 100.0
    def __call__(self): return self.t

# ---- 엔진 래퍼 ----
class FakeDeepL:
    def __init__(self, exc=None): self.exc = exc
    def translate_text(self, text, target_lang):
        if self.exc: raise self.exc
        assert target_lang == "KO"
        return type("R", (), {"text": "번역:" + text})()
class QuotaExceededException(Exception): pass
class ConnectionException(Exception): pass

def test_deepl_engine_ok_and_error_classification():
    assert DeepLEngine("k", FakeDeepL()).translate("hi") == "번역:hi"
    with pytest.raises(TranslationError) as e: DeepLEngine("k", FakeDeepL(QuotaExceededException("x"))).translate("hi")
    assert e.value.permanent
    with pytest.raises(TranslationError) as e: DeepLEngine("k", FakeDeepL(ConnectionException("x"))).translate("hi")
    assert not e.value.permanent

def test_google_engine_empty_result_is_error():
    class G:
        def translate(self, t): return None
    with pytest.raises(TranslationError): GoogleEngine(G()).translate("hi")

# ---- 호출 제한 (FR-3.6, 3.7) ----
def test_limiter_interval_and_same_text():
    l = CallLimiter(1.0, slack=0.0)
    assert l.allow(Kind.INTERIM, "a", 10.0); l.record("a", 10.0)
    assert not l.allow(Kind.INTERIM, "ab", 10.5)         # 1초 안 지남
    assert not l.allow(Kind.INTERIM, "a", 11.5)          # 같은 원문
    assert l.allow(Kind.INTERIM, "ab", 11.0)

def test_limiter_final_always_allowed():
    l = CallLimiter(1.0); l.record("a", 10.0)
    assert l.allow(Kind.FINAL, "a", 10.0)

def test_limiter_slack_tolerates_jitter():
    l = CallLimiter(1.0, slack=0.15); l.record("a", 10.0)
    assert l.allow(Kind.INTERIM, "ab", 10.9)

# ---- 라우터 (FR-3.2, 3.3, 3.4) ----
def test_router_uses_first_engine_and_reports_name():
    r = TranslationRouter([FakeEngine("deepl"), FakeEngine("google")])
    assert r.translate("hi") == ("[deepl]hi", "deepl") and r.chars_sent == {"deepl": 2}

def test_router_falls_back_to_google_on_failure():
    ev = []
    d = FakeEngine("deepl", fail=TranslationError("net")); g = FakeEngine("google")
    r = TranslationRouter([d, g], ev.append)
    assert r.translate("hi") == ("[google]hi", "google")
    assert any(e.code == "engine_failed" for e in ev) and any(e.code == "engine_switch" for e in ev)

def test_router_breaker_skips_failed_engine_during_cooldown_then_retries():
    c = Clock(); d = FakeEngine("deepl", fail=TranslationError("net")); g = FakeEngine("google")
    r = TranslationRouter([d, g], cooldown_sec=30, clock=c)
    r.translate("a"); r.translate("b")
    assert len(d.calls) == 1                              # 쉬는 동안 DeepL 재호출 없음
    c.t += 31; r.translate("c")
    assert len(d.calls) == 2                              # 쿨다운 후 다시 시도

def test_router_permanent_error_disables_for_session_even_for_final():
    c = Clock(); d = FakeEngine("deepl", fail=TranslationError("quota", permanent=True)); g = FakeEngine("google")
    r = TranslationRouter([d, g], clock=c); r.translate("a")
    c.t += 10000; r.translate("b", force=True)
    assert len(d.calls) == 1

def test_router_final_force_tries_cooling_engine():
    c = Clock(); d = FakeEngine("deepl", fail=TranslationError("net")); g = FakeEngine("google", fail=TranslationError("net2"))
    r = TranslationRouter([d, g], cooldown_sec=30, clock=c)
    with pytest.raises(AllEnginesFailed): r.translate("a")
    with pytest.raises(AllEnginesFailed): r.translate("b")            # 둘 다 쉬는 중이라 호출 없이 실패
    assert len(d.calls) == 1
    with pytest.raises(AllEnginesFailed): r.translate("c", force=True)  # 최종은 쉬는 엔진도 시도
    assert len(d.calls) == 2

def test_router_reset_reenables():
    d = FakeEngine("deepl", fail=TranslationError("quota", permanent=True)); r = TranslationRouter([d, FakeEngine("google")])
    r.translate("a"); r.reset(); r.translate("b")
    assert len(d.calls) == 2

# ---- 워커 ----
def make_worker(engines, limiter=None, clock=None):
    inq, outq, ev = queue.Queue(), queue.Queue(), []
    router = TranslationRouter(engines, ev.append)
    w = TranslatorWorker(inq, outq, router, limiter, ev.append, clock or time.monotonic)
    return w, inq, outq, ev

def drain(q):
    out = []
    while not q.empty(): out.append(q.get())
    return out

def test_process_final_translated_with_engine():                       # FR-3.1, 3.3
    w, _, outq, _ = make_worker([FakeEngine("deepl")])
    w.process(T(1, Kind.FINAL, "hello", origin=time.monotonic()))
    o = drain(outq)[0]
    assert (o.utt_id, o.kind, o.source, o.target, o.engine, o.failed, o.stale) == (1, Kind.FINAL, "hello", "[deepl]hello", "deepl", False, False)

def test_process_interim_limited_emits_stale_with_latest_source():     # FR-3.6
    c = Clock(); d = FakeEngine("deepl")
    w, _, outq, _ = make_worker([d], CallLimiter(1.0, 0.0), c)
    w.process(T(1, Kind.INTERIM, "hello")); c.t += 0.4
    w.process(T(1, Kind.INTERIM, "hello world"))
    a, b = drain(outq)
    assert not a.stale and b.stale and b.source == "hello world" and b.target == a.target
    assert len(d.calls) == 1

def test_process_all_fail_final_marks_failed_with_source_only():       # FR-3.4
    f = TranslationError("x")
    w, _, outq, ev = make_worker([FakeEngine("deepl", fail=f), FakeEngine("google", fail=f)])
    w.process(T(1, Kind.FINAL, "hello"))
    o = drain(outq)[0]
    assert o.failed and o.target == "" and o.source == "hello" and o.engine == "none"
    assert any(e.code == "all_engines_failed" for e in ev)

def test_process_all_fail_interim_is_silent_stale():
    f = TranslationError("x")
    w, _, outq, _ = make_worker([FakeEngine("deepl", fail=f)])
    w.process(T(1, Kind.INTERIM, "hello"))
    o = drain(outq)[0]
    assert o.stale and not o.failed and o.source == "hello"

def test_interim_after_final_is_dropped():                             # FR-3.7
    w, _, outq, _ = make_worker([FakeEngine("deepl")])
    w.process(T(1, Kind.FINAL, "hello.")); w.process(T(1, Kind.INTERIM, "hel"))
    assert len(drain(outq)) == 1

def test_final_not_blocked_by_limiter():                               # FR-3.7
    c = Clock(); w, _, outq, _ = make_worker([FakeEngine("deepl")], CallLimiter(1.0, 0.0), c)
    w.process(T(1, Kind.INTERIM, "hel")); w.process(T(1, Kind.FINAL, "hello."))
    o = drain(outq)
    assert o[1].kind == Kind.FINAL and not o[1].stale

def test_coalesce_transcripts_keeps_finals_and_latest_interim():
    items = [T(1, Kind.INTERIM, "a"), T(1, Kind.INTERIM, "ab"), T(1, Kind.FINAL, "abc"), T(2, Kind.INTERIM, "x")]
    out = coalesce_transcripts(items)
    assert [(t.utt_id, t.kind) for t in out] == [(1, Kind.FINAL), (2, Kind.INTERIM)]

def test_worker_thread_keeps_order_and_survives_exceptions():          # FR-3.5
    class Boom(FakeEngine):
        def translate(self, text):
            if text == "boom": raise ValueError("unexpected")          # TranslationError가 아닌 예상 밖 예외
            return super().translate(text)
    w, inq, outq, ev = make_worker([Boom("deepl")])
    w.start()
    for i, s in enumerate(["one", "boom", "three"]): inq.put(T(i, Kind.FINAL, s))
    time.sleep(1.0); w.stop()
    got = drain(outq)
    assert [g.source for g in got] == ["one", "three"]
    assert any(e.code == "translate_error" for e in ev)

def test_worker_skips_stale_interims_when_backed_up():
    """중간 경로가 밀리면 같은 발화의 오래된 중간은 건너뛰고 최신만 처리한다 (최종은 별도 경로로 유지)."""
    slow = FakeEngine("deepl", delay=0.3)
    w, inq, outq, _ = make_worker([slow], CallLimiter(0.0, 0.0))
    w.do_warmup = False
    w.start()
    inq.put(T(1, Kind.INTERIM, "x")); time.sleep(0.1)       # 이 호출이 진행되는 동안
    for s in ["a", "ab", "abc"]: w._interim_q.put(T(2, Kind.INTERIM, s))   # 중간 경로 대기열에 쌓임
    time.sleep(1.5); w.stop()
    srcs = [g.source for g in drain(outq)]
    assert "x" in srcs and "abc" in srcs and "a" not in srcs and "ab" not in srcs
    assert w.skipped_pending == 2

def test_final_not_blocked_by_slow_inflight_interim():                 # NFR-1: 최종 전용 경로
    class E(FakeEngine):
        def translate(self, text):
            if text == "slow interim": time.sleep(0.8)
            return super().translate(text)
    w, inq, outq, _ = make_worker([E("deepl")], CallLimiter(0.0, 0.0)); w.do_warmup = False
    w.start()
    inq.put(T(1, Kind.INTERIM, "slow interim")); time.sleep(0.1)      # 중간 호출이 0.8초 동안 진행 중
    t0 = time.monotonic(); inq.put(T(1, Kind.FINAL, "done."))
    first = outq.get(timeout=2)
    assert first.kind == Kind.FINAL and time.monotonic() - t0 < 0.5   # 중간 호출이 끝나길 기다리지 않음
    time.sleep(1.0); w.stop()
    rest = drain(outq)
    assert rest == [] and w.dropped_late_interims == 1                 # 늦게 끝난 중간은 버려짐 (FR-3.7)

def test_final_reuses_translation_of_identical_last_interim():
    d = FakeEngine("deepl")
    w, _, outq, _ = make_worker([d], CallLimiter(0.0, 0.0))
    w.process(T(1, Kind.INTERIM, "Not surprisingly."))
    w.process(T(1, Kind.FINAL, "Not surprisingly."))
    a, b = drain(outq)
    assert len(d.calls) == 1 and w.reused_finals == 1
    assert b.kind == Kind.FINAL and b.target == a.target and b.engine == "deepl" and not b.stale

def test_final_with_different_text_is_translated_again():
    d = FakeEngine("deepl")
    w, _, outq, _ = make_worker([d], CallLimiter(0.0, 0.0))
    w.process(T(1, Kind.INTERIM, "Not surprisingly")); w.process(T(1, Kind.FINAL, "Not surprisingly."))
    assert len(d.calls) == 2 and w.reused_finals == 0

def test_latency_recorded_at_completion_not_at_print_time():
    w, _, outq, _ = make_worker([FakeEngine("deepl", delay=0.1)])
    w.process(T(1, Kind.FINAL, "hello", origin=time.monotonic()))
    o = drain(outq)[0]; time.sleep(0.5)
    assert 0.08 <= o.latency < 0.4                     # 0.5초 뒤에 꺼내 봐도 값이 변하지 않음 (Windows 타이머 오차 허용)

def test_warmup_sends_one_short_request_and_ignores_failure():
    d = FakeEngine("deepl"); TranslationRouter([d]).warmup()
    assert d.calls == ["Hello"]
    TranslationRouter([FakeEngine("deepl", fail=TranslationError("x"))]).warmup()   # 예외가 밖으로 나오지 않음

def test_worker_start_runs_warmup():
    d = FakeEngine("deepl")
    w, inq, outq, _ = make_worker([d]); w.start(); time.sleep(0.4); w.stop()
    assert d.calls == ["Hello"] and drain(outq) == []

def test_router_reports_failure_once_until_recovered():
    ev = []; c = Clock()
    f = TranslationError("x")
    d = FakeEngine("deepl", fail=f); r = TranslationRouter([d], ev.append, cooldown_sec=1, clock=c)
    for _ in range(5):
        c.t += 2
        with pytest.raises(AllEnginesFailed): r.translate("a")
    assert [e.code for e in ev].count("engine_failed") == 1
    assert [e.code for e in ev].count("all_engines_failed") == 1
    d.fail = None; c.t += 2; r.translate("ok")                 # 복구
    d.fail = f; c.t += 2
    with pytest.raises(AllEnginesFailed): r.translate("b")
    assert [e.code for e in ev].count("engine_failed") == 2    # 복구 뒤 다시 실패하면 다시 알림


# ---- Azure ----
def test_azure_translate_many_request_and_parse():
    import json
    from realtrans.ss3_translate.engines import AzureEngine
    seen = {}
    def post(url, headers, body, timeout):
        seen.update(url=url, headers=headers, body=json.loads(body))
        return 200, json.dumps([{"translations": [{"text": "안녕"}]}, {"translations": [{"text": "세상"}]}]).encode()
    e = AzureEngine(" k ", " koreacentral ", post=post)
    assert e.translate_many(["Hi", "World"]) == ["안녕", "세상"]
    assert seen["body"] == [{"Text": "Hi"}, {"Text": "World"}]
    assert seen["headers"]["Ocp-Apim-Subscription-Key"] == "k" and seen["headers"]["Ocp-Apim-Subscription-Region"] == "koreacentral"
    assert "to=ko" in seen["url"]


def test_azure_errors_classified():
    import json, pytest
    from realtrans.ss3_translate.engines import AzureEngine, TranslationError
    def mk(status, msg=""):
        return AzureEngine("k", post=lambda *a: (status, json.dumps({"error": {"message": msg}}).encode()))
    for st, perm in ((401, True), (403, True), (429, False), (500, False)):
        with pytest.raises(TranslationError) as ei:
            mk(st).translate_many(["x"])
        assert ei.value.permanent is perm
    with pytest.raises(TranslationError) as ei:
        mk(429, "Out of call volume quota").translate_many(["x"])
    assert ei.value.permanent is True
    def boom(*a): raise OSError("net down")
    with pytest.raises(TranslationError) as ei:
        AzureEngine("k", post=boom).translate_many(["x"])
    assert ei.value.permanent is False


def test_router_falls_back_deepl_to_azure():
    import json
    from realtrans.ss3_translate.engines import AzureEngine, TranslationError
    from realtrans.ss3_translate.router import TranslationRouter
    class Bad:
        name = "deepl"
        def translate_many(self, texts, context=""): raise TranslationError("x", permanent=True)
        context_ok = True
    az = AzureEngine("k", post=lambda *a: (200, json.dumps([{"translations": [{"text": "번역"}]}]).encode()))
    r = TranslationRouter([Bad(), az])
    assert r.translate_many(["Hi"], context="prev") == (["번역"], "azure")
