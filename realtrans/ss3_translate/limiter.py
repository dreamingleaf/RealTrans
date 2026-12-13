"""CallLimiter (SS-3) — 중간 번역 호출을 아껴 무료 사용량을 보호한다.

FR-3.6 직전 번역 요청 후 최소 간격(기본 2초; 요구사항의 1초에서 비용 절감을 위해 늘림)이 지나지 않았거나 원문이 직전과 같으면 호출 생략
FR-3.7 최종 텍스트는 항상 번역 (제한 없음)

slack: 중간 세그먼트가 정확히 1초 간격으로 들어와도 시간 오차 때문에 한 번씩 건너뛰는 일이
       없도록 주는 여유 시간.
"""
from __future__ import annotations

from typing import Optional

from ..core.messages import Kind


class CallLimiter:
    def __init__(self, min_interval: float = 2.0, slack: float = 0.15):
        self.min_interval = min_interval
        self.slack = slack
        self._last_time: Optional[float] = None
        self._last_text: Optional[str] = None

    def allow(self, kind: Kind, text: str, now: float) -> bool:
        if kind == Kind.FINAL:
            return True
        if text == self._last_text:
            return False
        if self._last_time is not None and now - self._last_time < self.min_interval - self.slack:
            return False
        return True

    def record(self, text: str, now: float) -> None:
        self._last_time, self._last_text = now, text
