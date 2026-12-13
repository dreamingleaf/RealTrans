"""TranslationRouter (SS-3) — 엔진 선택과 자동 전환.

FR-3.2 DeepL 키가 없거나 호출이 실패하면 Google로 자동 전환
FR-3.3 사용한 엔진 이름을 결과에 포함
FR-3.4 모든 엔진이 실패하면 AllEnginesFailed (호출한 쪽이 원문만 전달)

실패한 엔진은 잠시 쉬게 한다 (서킷 브레이커): 네트워크 오류는 cooldown 동안,
키 오류·한도 초과는 이번 실행 동안. 단, 최종 번역(force=True)은 쉬는 엔진도 시도한다.
"""
from __future__ import annotations

import time
from typing import Callable, Dict, List, Optional, Tuple

from ..core.messages import Level, StatusEvent
from .engines import Engine, TranslationError

StatusCallback = Callable[[StatusEvent], None]


class AllEnginesFailed(Exception):
    pass


def friendly_failure(engine: str, err: Exception, permanent: bool) -> str:
    """엔진 실패를 화면에 띄울 알기 쉬운 문장으로."""
    label = {"deepl": "DeepL", "azure": "Azure", "google": "Google 번역"}.get(engine, engine)
    t = str(err).lower()
    if "quota" in t:
        return f"{label} 사용 한도를 모두 썼습니다 (다른 엔진으로 전환)"
    if permanent and ("authorization" in t or "http 401" in t or "http 403" in t or "forbidden" in t):
        return f"{label} 키가 올바르지 않습니다 — ⚙ 설정에서 확인하세요"
    if permanent:
        return f"{label}를 이번 실행에서는 쓸 수 없습니다"
    return f"{label} 연결이 불안정합니다 — 잠시 후 다시 시도합니다"


class TranslationRouter:
    def __init__(self, engines: List[Engine], on_status: Optional[StatusCallback] = None,
                 cooldown_sec: float = 30.0, clock: Callable[[], float] = time.monotonic):
        self.engines = list(engines)
        self.on_status = on_status or (lambda ev: None)
        self.cooldown = cooldown_sec
        self.clock = clock
        self._disabled_until: Dict[str, float] = {}
        self._last_used: Optional[str] = None
        self._reported: set = set()                   # 이미 알린 엔진 실패 (복구 전까지 반복 알림 안 함)
        self._all_failed_reported = False
        self.chars_sent: Dict[str, int] = {}          # 엔진별 이번 실행에서 보낸 글자 수

    def _emit(self, level: Level, code: str, msg: str, detail: Optional[str] = None) -> None:
        try:
            self.on_status(StatusEvent("SS-3", level, code, msg, detail))
        except Exception:
            pass

    def warmup(self) -> None:
        """서버와 연결을 미리 맺어 첫 번역의 지연을 줄인다 (아주 짧은 문장 1건). 실패해도 무시."""
        if self.engines:
            try:
                self.translate("Hello", force=True)
            except Exception:
                pass

    def reset(self) -> None:
        """설정(API 키)이 바뀌었을 때 등: 쉬고 있던 엔진을 다시 쓸 수 있게 한다."""
        self._disabled_until.clear()
        self._reported.clear()
        self._all_failed_reported = False

    def translate(self, text: str, force: bool = False) -> Tuple[str, str]:
        """(번역문, 사용한 엔진 이름)을 돌려준다. 모두 실패하면 AllEnginesFailed."""
        outs, name = self.translate_many([text], force)
        return outs[0], name

    def translate_many(self, texts: List[str], force: bool = False, context: str = "") -> Tuple[List[str], str]:
        """여러 문장을 한 엔진으로 번역한다. (번역문 목록, 사용한 엔진 이름). 모두 실패하면 AllEnginesFailed."""
        now = self.clock()
        for eng in self.engines:
            until = self._disabled_until.get(eng.name, 0.0)
            if until > now and not (force and until != float("inf")):
                continue
            try:
                many = getattr(eng, "translate_many", None)
                if many and context and getattr(eng, "context_ok", None) is not None:
                    outs = many(texts, context=context)
                else:
                    outs = many(texts) if many else [eng.translate(t) for t in texts]
            except TranslationError as e:
                self._disabled_until[eng.name] = float("inf") if e.permanent else now + self.cooldown
                if eng.name not in self._reported:
                    self._reported.add(eng.name)
                    self._emit(Level.WARNING, "engine_failed",
                               friendly_failure(eng.name, e, e.permanent), str(e))
                continue
            recovered = eng.name in self._reported or self._all_failed_reported
            self._reported.discard(eng.name)
            self._all_failed_reported = False
            if recovered:
                self._emit(Level.INFO, "engine_recovered", "번역 연결이 복구되었습니다")
            self.chars_sent[eng.name] = self.chars_sent.get(eng.name, 0) + sum(len(t) for t in texts)
            previous = self._last_used or self.engines[0].name   # 첫 번역은 기본(첫 번째) 엔진이 기준
            if previous != eng.name:
                self._emit(Level.INFO, "engine_switch", f"번역 엔진 전환: {previous} → {eng.name}")
            self._last_used = eng.name
            return list(outs), eng.name
        if not self._all_failed_reported:
            self._all_failed_reported = True
            self._emit(Level.ERROR, "all_engines_failed", "모든 번역 엔진이 실패했습니다 — 인터넷 연결과 키를 확인하세요")
        raise AllEnginesFailed()
