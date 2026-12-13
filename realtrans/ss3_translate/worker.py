"""TranslatorWorker (SS-3) — Transcript를 번역해 Translation으로 내보내는 작업 스레드들.

구조: 입력 스레드가 받은 텍스트를 "중간 경로"와 "최종 경로"로 나눠 각각의 스레드가 처리한다.
최종 번역이 진행 중인 중간 번역 호출 뒤에서 기다리지 않게 하기 위해서다 (NFR-1).

FR-3.5 같은 경로 안에서는 입력 순서대로 처리 (최종끼리 순서 유지)
FR-3.6 중간 텍스트는 호출 제한(CallLimiter) 적용, 건너뛰면 원문만 최신으로 갱신(stale)
FR-3.7 최종은 항상 번역(이미 번역해 둔 문장은 재사용), 최종이 나간 발화의 중간 번역은
       더 이상 내보내지 않음 (늦게 끝난 중간 호출 결과도 버림)
비용 절감: 발화를 문장으로 나눠, 이미 번역한 문장은 저장해 두고 새 문장·미완성 뒷부분만 번역한다.
FR-3.4 모든 엔진 실패 시 원문만 담아 failed=True로 전달
"""
from __future__ import annotations

import queue
import threading
import time
from collections import deque
from typing import Callable, Deque, Dict, List, Optional, Tuple

from ..core.messages import Kind, Level, StatusEvent, Transcript, Translation
from .limiter import CallLimiter
from .router import AllEnginesFailed, TranslationRouter
from .sentences import split_sentences

StatusCallback = Callable[[StatusEvent], None]


def coalesce_transcripts(items: List[Transcript]) -> List[Transcript]:
    """같은 발화의 오래된 중간 텍스트는 버리고 최신 것만 남긴다. 최종은 항상 유지."""
    last_idx = {}
    for i, t in enumerate(items):
        last_idx[t.utt_id] = i
    return [t for i, t in enumerate(items) if t.kind == Kind.FINAL or last_idx[t.utt_id] == i]


class TranslatorWorker:
    def __init__(self, in_queue: "queue.Queue", out_queue: "queue.Queue", router: TranslationRouter,
                 limiter: Optional[CallLimiter] = None, on_status: Optional[StatusCallback] = None,
                 clock: Callable[[], float] = time.monotonic, warmup: bool = True,
                 use_context: bool = True, context_chars: int = 300):
        self.in_q, self.out_q, self.router = in_queue, out_queue, router
        self.limiter = limiter or CallLimiter()
        self.on_status = on_status or (lambda ev: None)
        self.clock = clock
        self.do_warmup = warmup
        self.use_context = use_context
        self.context_chars = context_chars
        self._recent_final = ""          # 직전 확정 발화의 원문 (다음 발화 번역의 문맥)
        self.skipped_pending = 0
        self.skipped_by_limiter = 0
        self.reused_finals = 0
        self.dropped_late_interims = 0
        # (발화 ID, 종류, 엔진, 번역 호출 시간, 끝에서 끝까지 지연 or None)
        self.stats: Deque[Tuple[int, Kind, str, float, Optional[float]]] = deque(maxlen=500)
        self._lock = threading.RLock()
        self._finalized: set = set()
        self._last: Dict[int, Tuple[str, str, str]] = {}   # 발화 ID → (직전 번역문, 엔진, 그 원문)
        self._cache: Dict[int, Dict[str, Tuple[str, str]]] = {}   # 발화 ID → {문장 원문: (번역문, 엔진)}
        self._interim_q: "queue.Queue" = queue.Queue()
        self._final_q: "queue.Queue" = queue.Queue()
        self._stop = threading.Event()
        self._threads: List[threading.Thread] = []

    # ---- 시작/정지 ----
    def start(self) -> None:
        self._stop.clear()
        specs = [("intake", self._intake), ("interim", lambda: self._lane(self._interim_q, True)),
                 ("final", lambda: self._lane(self._final_q, False))]
        self._threads = [threading.Thread(target=fn, name=f"ss3-{n}", daemon=True) for n, fn in specs]
        for t in self._threads:
            t.start()

    def stop(self) -> None:
        self._stop.set()
        for t in self._threads:
            t.join(timeout=10)

    def _emit(self, level: Level, code: str, msg: str, detail: Optional[str] = None) -> None:
        try:
            self.on_status(StatusEvent("SS-3", level, code, msg, detail))
        except Exception:
            pass

    # ---- 스레드 ----
    def _intake(self) -> None:
        if self.do_warmup:
            self.router.warmup()
        while not self._stop.is_set():
            try:
                pending = [self.in_q.get(timeout=0.2)]
            except queue.Empty:
                continue
            while True:
                try:
                    pending.append(self.in_q.get_nowait())
                except queue.Empty:
                    break
            kept = coalesce_transcripts(pending)
            self.skipped_pending += len(pending) - len(kept)
            for tr in kept:
                (self._final_q if tr.kind == Kind.FINAL else self._interim_q).put(tr)

    def _lane(self, q: "queue.Queue", interim: bool) -> None:
        while not self._stop.is_set():
            try:
                pending = [q.get(timeout=0.2)]
            except queue.Empty:
                continue
            if interim:                                   # 중간 경로가 밀리면 최신 것만 처리
                while True:
                    try:
                        pending.append(q.get_nowait())
                    except queue.Empty:
                        break
                kept = coalesce_transcripts(pending)
                self.skipped_pending += len(pending) - len(kept)
            else:
                kept = pending
            for tr in kept:
                try:
                    self.process(tr)
                except Exception as e:                    # 어떤 경우에도 스레드가 죽지 않게
                    self._emit(Level.ERROR, "translate_error", "번역 처리 중 오류", f"{type(e).__name__}: {e}")

    # ---- 한 건 처리 (두 경로가 공유, 상태는 잠금으로 보호) ----
    def _emit_result(self, out: Translation, engine: str, t0: float) -> None:
        elapsed = self.clock() - t0
        self.stats.append((out.utt_id, out.kind, engine, elapsed, out.latency))
        self.out_q.put(out)

    def _finalize(self, utt_id: int) -> None:
        self._finalized.add(utt_id)
        self._last.pop(utt_id, None)
        self._cache.pop(utt_id, None)
        if len(self._finalized) > 1000:
            self._finalized = set(sorted(self._finalized)[-200:])
        if len(self._cache) > 50:                            # 끝나지 않고 버려진 발화의 저장분 정리
            for k in sorted(self._cache)[:-20]:
                self._cache.pop(k, None)

    def _compose(self, tr: Transcript, pieces: List[str], cache: Dict[str, Tuple[str, str]]) -> Translation:
        target = " ".join(cache[p][0] for p in pieces)
        engine = cache[pieces[-1]][1]
        lat = (time.monotonic() - tr.origin_time) if tr.origin_time else None
        out = Translation(tr.utt_id, tr.kind, tr.text, target, engine, time.time(),
                          origin_time=tr.origin_time, latency=lat)
        self._last[tr.utt_id] = (target, engine, tr.text)
        return out

    def _build_context(self, pieces: List[str], missing: List[str], cache: Dict) -> str:
        """번역할 문장 앞에 있는 문장들(이미 번역한 같은 발화의 앞 문장 + 직전 발화)을 문맥으로 쓴다."""
        first = pieces.index(missing[0])
        before = " ".join(pieces[:first])
        ctx = (self._recent_final + " " + before).strip()
        return ctx[-self.context_chars:]

    def process(self, tr: Transcript) -> None:
        final = tr.kind == Kind.FINAL
        t0 = self.clock()
        pieces = split_sentences(tr.text) or [tr.text.strip()]
        with self._lock:
            if tr.kind == Kind.INTERIM and tr.utt_id in self._finalized:
                return                                      # FR-3.7
            cache = self._cache.setdefault(tr.utt_id, {})
            missing = list(dict.fromkeys(p for p in pieces if p not in cache))
            prev = self._last.get(tr.utt_id)
            if not missing:                                 # 전부 번역해 둔 문장 → 호출 없이 조합
                if final:
                    self.reused_finals += 1
                out = self._compose(tr, pieces, cache)
                if final:
                    self._recent_final = tr.text
                    self._finalize(tr.utt_id)
                self._emit_result(out, out.engine, t0)
                return
            if not self.limiter.allow(tr.kind, tr.text, t0):          # FR-3.6
                self.skipped_by_limiter += 1
                self.out_q.put(Translation(tr.utt_id, tr.kind, tr.text, prev[0] if prev else "",
                                           prev[1] if prev else "none", time.time(),
                                           stale=True, origin_time=tr.origin_time))
                return
            self.limiter.record(tr.text, t0)
            context = self._build_context(pieces, missing, cache) if self.use_context else ""

        try:                                                # 번역 호출은 잠금 밖에서 (다른 경로를 막지 않음)
            targets, engine = self.router.translate_many(missing, force=final, context=context)
            failed = False
        except AllEnginesFailed:
            targets, engine, failed = [], "none", True

        with self._lock:
            if tr.kind == Kind.INTERIM and tr.utt_id in self._finalized:
                self.dropped_late_interims += 1             # 호출하는 사이 최종이 먼저 나감 → 버림 (FR-3.7)
                return
            lat = (time.monotonic() - tr.origin_time) if tr.origin_time else None
            prev = self._last.get(tr.utt_id)
            if not failed:
                cache = self._cache.setdefault(tr.utt_id, {})
                for src, tgt in zip(missing, targets):
                    cache[src] = (tgt, engine)
                out = self._compose(tr, pieces, cache)
            elif final:                                     # FR-3.4: 원문만 전달하고 실패를 알림
                out = Translation(tr.utt_id, tr.kind, tr.text, "", "none", time.time(),
                                  failed=True, origin_time=tr.origin_time, latency=lat)
            else:                                           # 중간 실패는 조용히: 원문만 갱신
                out = Translation(tr.utt_id, tr.kind, tr.text, prev[0] if prev else "",
                                  prev[1] if prev else "none", time.time(),
                                  stale=True, origin_time=tr.origin_time)
            if final:
                self._recent_final = tr.text
                self._finalize(tr.utt_id)
            self._emit_result(out, out.engine, t0)
