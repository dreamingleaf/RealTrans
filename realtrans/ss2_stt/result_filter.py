"""ResultFilter (SS-2) — 후속 단계로 보내지 않을 인식 결과를 걸러낸다.

FR-2.4 한국어(사용자 본인 발화) 폐기 / FR-2.5 빈 결과·의미 없는 반복(환각) 폐기
"""
from __future__ import annotations

import re
from collections import Counter

# Whisper가 무음·음악 구간에서 자주 지어내는 문구 (정규화한 전체 문장과 일치할 때만 버림)
KNOWN_HALLUCINATIONS = {
    "thanks for watching", "thank you for watching", "please subscribe",
    "subtitles by the amaraorg community", "like and subscribe",
    "see you in the next video", "bye",
}
_PUNCT = re.compile(r"[^\w\s]", re.UNICODE)
_TAG = re.compile(r"^[\[\(（【♪♫\s]*(music|applause|laughter|silence|noise|bgm|음악)[\]\)）】♪♫\s]*$", re.I)


def normalize(text: str) -> str:
    return " ".join(_PUNCT.sub("", text.lower()).split())


def is_repetition(words: list[str]) -> bool:
    """같은 단어/구절이 대부분을 차지하면 환각으로 본다."""
    if len(words) < 6:
        return False
    for n in (1, 2, 3, 4):
        grams = [tuple(words[i:i + n]) for i in range(0, len(words) - n + 1, n)]
        if len(grams) >= 4:
            top = Counter(grams).most_common(1)[0][1]
            if top / len(grams) >= 0.7:
                return True
    return False


def is_junk(text: str) -> bool:
    t = text.strip()
    if not t or _TAG.match(t):
        return True
    norm = normalize(t)
    if not norm:                      # 기호만 있음 (♪ ... 등)
        return True
    if norm in KNOWN_HALLUCINATIONS:
        return True
    return is_repetition(norm.split())


def is_korean(language: str) -> bool:
    return (language or "").lower().startswith("ko")
