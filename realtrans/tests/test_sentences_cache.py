import queue, time
from realtrans.core.messages import Kind, Transcript
from realtrans.ss3_translate.limiter import CallLimiter
from realtrans.ss3_translate.router import TranslationRouter
from realtrans.ss3_translate.sentences import split_sentences
from realtrans.ss3_translate.worker import TranslatorWorker
from realtrans.ss3_translate.engines import DeepLEngine

def T(uid, kind, text): return Transcript(uid, kind, text, "en", 0.0, 0.0)

# ---- 문장 분리 ----
def test_split_basic():
    assert split_sentences("For 30 years, that was the deal. And then it broke.") == \
        ["For 30 years, that was the deal.", "And then it broke."]

def test_split_keeps_incomplete_tail():
    assert split_sentences("It went up some. The amount we all used stayed") == \
        ["It went up some.", "The amount we all used stayed"]

def test_split_question_and_exclamation():
    assert split_sentences("What's a gigawatt? Well, it's a unit! Big one.") == \
        ["What's a gigawatt?", "Well, it's a unit!", "Big one."]

def test_split_does_not_cut_abbreviations_decimals_initials():
    assert split_sentences("The U.S. Congress passed it. Next, Mr. Smith spoke.") == \
        ["The U.S. Congress passed it.", "Next, Mr. Smith spoke."]
    assert split_sentences("It needs 3.4 gigawatts today. Not more.") == ["It needs 3.4 gigawatts today.", "Not more."]

def test_split_not_when_next_is_lowercase():
    assert split_sentences("well... maybe so. but not now.") == ["well... maybe so. but not now."]

def test_split_ellipsis_tail_and_empty():
    assert split_sentences("And so now we have...") == ["And so now we have..."]
    assert split_sentences("   ") == [] and split_sentences("") == []

def test_split_single_sentence_final():
    assert split_sentences("Not surprisingly.") == ["Not surprisingly."]

# ---- 엔진 일괄 번역 ----
class FakeDeepLMany:
    def __init__(self): self.calls = []
    def translate_text(self, text, target_lang):
        self.calls.append(text)
        mk = lambda t: type("R", (), {"text": "번역:" + t})()
        return [mk(t) for t in text] if isinstance(text, list) else mk(text)

def test_deepl_translate_many_is_one_request():
    f = FakeDeepLMany(); out = DeepLEngine("k", f).translate_many(["a.", "b."])
    assert out == ["번역:a.", "번역:b."] and len(f.calls) == 1

# ---- 문장 캐시 ----
class Eng:
    name = "deepl"
    def __init__(self): self.calls = []
    def translate(self, text): self.calls.append(text); return f"<{text}>"

def make(limiter=None):
    inq, outq = queue.Queue(), queue.Queue()
    e = Eng(); r = TranslationRouter([e])
    w = TranslatorWorker(inq, outq, r, limiter or CallLimiter(0.0, 0.0), warmup=False)
    return w, e, r, outq

def drain(q):
    o = []
    while not q.empty(): o.append(q.get())
    return o

def test_completed_sentences_are_translated_only_once():
    w, e, r, outq = make()
    w.process(T(1, Kind.INTERIM, "It went up some. The amount we"))
    w.process(T(1, Kind.INTERIM, "It went up some. The amount we all used"))
    w.process(T(1, Kind.INTERIM, "It went up some. The amount we all used stayed the same."))
    assert e.calls.count("It went up some.") == 1                  # 앞 문장은 한 번만 번역
    assert len(e.calls) == 4                                       # 앞 문장 1 + 미완성 뒷부분 3
    last = drain(outq)[-1]
    assert last.target == "<It went up some.> <The amount we all used stayed the same.>"

def test_chars_are_much_fewer_than_whole_text_each_time():
    text = ("For thirty years that was basically the deal. The price of energy went up some. "
            "The amount we all used stayed the same. And really none of us thought about it.")
    w, e, r, outq = make()
    words = text.split(); naive = 0
    for i in range(3, len(words) + 1, 2):
        part = " ".join(words[:i]); naive += len(part)
        w.process(T(1, Kind.INTERIM, part))
    w.process(T(1, Kind.FINAL, text)); naive += len(text)
    sent = r.chars_sent["deepl"]
    assert sent < naive * 0.6, (sent, naive)

def test_final_translates_only_what_is_missing():
    w, e, r, outq = make()
    w.process(T(1, Kind.INTERIM, "One two three. Four five"))
    n = len(e.calls)
    w.process(T(1, Kind.FINAL, "One two three. Four five six."))
    assert e.calls[n:] == ["Four five six."]                       # 끝난 문장은 재사용, 뒷부분만 호출
    out = drain(outq)[-1]
    assert out.kind == Kind.FINAL and out.target == "<One two three.> <Four five six.>"

def test_final_with_all_sentences_cached_makes_no_call():
    w, e, r, outq = make()
    w.process(T(1, Kind.INTERIM, "Not surprisingly."))
    n = len(e.calls); w.process(T(1, Kind.FINAL, "Not surprisingly."))
    assert len(e.calls) == n and w.reused_finals == 1

def test_changed_earlier_sentence_is_retranslated():
    w, e, r, outq = make()
    w.process(T(1, Kind.INTERIM, "Bands, protests. Next"))
    w.process(T(1, Kind.INTERIM, "Bans, protests. Next thing"))   # 인식이 앞 문장을 고침
    assert "Bans, protests." in e.calls and e.calls.count("Bands, protests.") == 1

def test_cache_is_per_utterance_and_cleared_on_final():
    w, e, r, outq = make()
    w.process(T(1, Kind.FINAL, "Same sentence."))
    assert 1 not in w._cache
    w.process(T(2, Kind.FINAL, "Same sentence."))
    assert e.calls.count("Same sentence.") == 2                   # 다른 발화는 다시 번역 (캐시 공유 안 함)

def test_default_limiter_interval_is_two_seconds():
    l = CallLimiter()
    assert l.min_interval == 2.0
    l.record("a", 10.0)
    assert not l.allow(Kind.INTERIM, "ab", 11.0)                  # 1초 후에는 아직 안 됨
    assert l.allow(Kind.INTERIM, "ab", 12.0)                      # 2초 후 허용 (여유 0.15초 포함)

def test_all_cached_interim_is_emitted_without_call_and_not_stale():
    w, e, r, outq = make(CallLimiter(10.0, 0.0))                  # 간격이 매우 길어도
    w.process(T(1, Kind.INTERIM, "One two. Three"))
    n = len(e.calls)
    w.process(T(1, Kind.INTERIM, "One two. Three"))               # 같은 문장이라 호출 불필요
    a, b = drain(outq)
    assert len(e.calls) == n and not b.stale and b.target == a.target


# ---- DeepL context / 폴백 ----
class CtxDeepL:
    def __init__(self, reject=False): self.kw = []; self.reject = reject
    def translate_text(self, text, target_lang, **kw):
        if self.reject and "context" in kw:
            raise RuntimeError("context not supported")
        self.kw.append(kw)
        class R:  # noqa
            def __init__(s, t): s.text = f"<{t}>"
        return [R(t) for t in (text if isinstance(text, list) else [text])]


def test_deepl_context_passed_and_counted():
    from realtrans.ss3_translate.engines import DeepLEngine
    e = DeepLEngine("k", translator=CtxDeepL(), formality="prefer_more")
    assert e.translate_many(["Hi."], context="Before.") == ["<Hi.>"]
    assert e._tr.kw[-1] == {"context": "Before.", "formality": "prefer_more"}
    assert e.context_chars_sent == len("Before.")


def test_deepl_context_rejected_falls_back_and_turns_off():
    from realtrans.ss3_translate.engines import DeepLEngine
    e = DeepLEngine("k", translator=CtxDeepL(reject=True))
    assert e.translate_many(["Hi."], context="Before.") == ["<Hi.>"]
    assert e.context_ok is False
    e.translate_many(["Yo."], context="Again.")
    assert "context" not in e._tr.kw[-1]


def test_worker_builds_context_from_previous_final_and_earlier_sentences():
    import queue
    from realtrans.ss3_translate.worker import TranslatorWorker
    from realtrans.ss3_translate.router import TranslationRouter
    from realtrans.core.messages import Transcript, Kind
    seen = []
    class Eng:
        name = "deepl"; context_ok = True
        def translate_many(self, texts, context=""): seen.append((list(texts), context)); return [f"<{t}>" for t in texts]
    w = TranslatorWorker(queue.Queue(), queue.Queue(), TranslationRouter([Eng()]), limiter=__import__("realtrans.ss3_translate.limiter",fromlist=["x"]).CallLimiter(min_interval=0), warmup=False)
    w.process(Transcript(0, Kind.FINAL, "First one.", "en", 0.0))
    w.process(Transcript(1, Kind.INTERIM, "Hello there. Second", "en", 0.0))
    assert seen[0][1] == ""
    assert seen[1] == (["Hello there.", "Second"], "First one.")
