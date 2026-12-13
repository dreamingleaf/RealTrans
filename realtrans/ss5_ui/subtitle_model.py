"""SubtitleModel (SS-5) — 화면에 보일 자막 줄을 관리하는 순수 로직 (화면 라이브러리 없이 테스트 가능).

규칙
- 같은 발화(utt_id)의 중간 결과는 같은 줄을 덮어쓴다. 최종이 오면 확정 줄이 된다.
- 번역이 아직 없는 중간 결과(stale + 빈 번역)는 원문만 보여준다.
- 이미 확정된 발화의 늦은 중간 결과는 무시한다.
- 확정 줄은 최대 max_finals개(기본 60)만 남기고, ttl초(기본 3분)가 지나면 사라진다. 몇 줄이 보일지는 창 크기가 정한다.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable, Dict, List

from ..core.messages import Kind, Translation


@dataclass
class Line:
    utt_id: int
    source: str
    target: str
    final: bool
    failed: bool = False
    updated: float = 0.0


class SubtitleModel:
    def __init__(self, max_finals: int = 60, ttl: float = 180.0, clock: Callable[[], float] = time.monotonic):
        self.max_finals, self.ttl, self.clock = max_finals, ttl, clock
        self._finals: List[Line] = []
        self._interims: Dict[int, Line] = {}
        self._done: set = set()

    def update(self, tr: Translation) -> None:
        now = self.clock()
        if tr.kind == Kind.INTERIM:
            if tr.utt_id in self._done or not tr.source.strip():
                return
            prev = self._interims.get(tr.utt_id)
            target = tr.target or (prev.target if prev else "")   # 번역이 비어 있으면 직전 번역 유지
            self._interims[tr.utt_id] = Line(tr.utt_id, tr.source, target, False, False, now)
            return
        self._interims.pop(tr.utt_id, None)
        self._done.add(tr.utt_id)
        if len(self._done) > 500:
            self._done = set(sorted(self._done)[-100:])
        if not tr.source.strip():
            return
        self._finals.append(Line(tr.utt_id, tr.source, tr.target, True, tr.failed, now))
        self._finals = self._finals[-self.max_finals:]

    def expire(self) -> bool:
        """오래된 줄을 지운다. 바뀌었으면 True."""
        now = self.clock()
        before = (len(self._finals), len(self._interims))
        self._finals = [l for l in self._finals if now - l.updated < self.ttl]
        self._interims = {k: l for k, l in self._interims.items() if now - l.updated < self.ttl}
        return before != (len(self._finals), len(self._interims))

    def lines(self) -> List[Line]:
        """확정 줄(오래된 순) 뒤에 진행 중인 줄(최신 하나)."""
        out = list(self._finals)
        if self._interims:
            out.append(self._interims[max(self._interims)])
        return out

    def clear(self) -> None:
        self._finals.clear()
        self._interims.clear()
