"""문장 분리 (SS-3) — 이미 끝난 문장을 한 번만 번역해 저장하기 위해 텍스트를 문장 단위로 나눈다.

보수적으로 나눈다: 마침표 뒤에 공백과 대문자/숫자가 이어질 때만 문장 끝으로 본다.
약어(U.S., Mr.), 소수(3.4), 소문자로 이어지는 경우는 나누지 않는다.
잘못 나누지 않는 쪽이 안전하다 (덜 나누면 번역 비용이 조금 늘 뿐 결과는 같다).
"""
from __future__ import annotations

import re
from typing import List

_ABBR = {"mr", "mrs", "ms", "dr", "prof", "sr", "jr", "st", "vs", "etc", "inc", "ltd", "co",
         "no", "fig", "approx", "dept", "est", "gen", "gov", "sen", "rep", "lt", "col", "capt", "sgt"}
_BOUNDARY = re.compile(r'([.!?]+["\')\]]*)\s+(?=["\'(\[]?[A-Z0-9])')
_INITIALISM = re.compile(r"^(?:[A-Za-z]\.)*[A-Za-z]$")


def _is_abbreviation(before: str) -> bool:
    word = before.split()[-1] if before.split() else ""
    word = word.strip("\"'([")
    if word.lower() in _ABBR:
        return True
    return bool(_INITIALISM.match(word)) and len(word) <= 3     # U.S / J / a.m 같은 약어·머리글자


def split_sentences(text: str) -> List[str]:
    text = text.strip()
    if not text:
        return []
    out: List[str] = []
    start = 0
    for m in _BOUNDARY.finditer(text):
        punct = m.group(1)
        if punct.startswith(".") and not punct.startswith("..") and _is_abbreviation(text[start:m.start()]):
            continue
        out.append(text[start:m.end()].strip())
        start = m.end()
    tail = text[start:].strip()
    if tail:
        out.append(tail)
    return out
