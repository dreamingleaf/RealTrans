"""Recognizer (SS-2) — 오디오 세그먼트를 원문 텍스트로 변환한다.

FR-2.1 faster-whisper로 변환 / FR-2.7 중간 세그먼트도 변환, 발화 ID·중간/최종 구분 유지
FR-2.4, 2.5는 ResultFilter와 함께 적용한다.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from ..core.messages import AudioSegment, Kind, Transcript
from . import result_filter


@dataclass
class RecognizerConfig:
    language: Optional[str] = None      # None = 자동 감지
    interim_beam_size: int = 1          # 중간 결과는 속도 우선
    final_beam_size: int = 5            # 최종 결과는 정확도 우선
    vad_filter: bool = True             # 말소리가 없는 구간·음악만 있는 구간을 걸러냄
    vad_min_silence_ms: int = 500
    no_speech_threshold: float = 0.6    # 이보다 "말이 아닐 확률"이 높고
    logprob_threshold: float = -1.0     # 확신도가 낮으면 그 구간은 버림


class Recognizer:
    def __init__(self, model: Any, config: Optional[RecognizerConfig] = None):
        self.model = model
        self.cfg = config or RecognizerConfig()

    def transcribe(self, seg: AudioSegment) -> Optional[Transcript]:
        c = self.cfg
        interim = seg.kind == Kind.INTERIM
        segments, info = self.model.transcribe(
            seg.pcm,
            language=c.language,
            beam_size=c.interim_beam_size if interim else c.final_beam_size,
            temperature=0.0 if interim else (0.0, 0.2, 0.4),
            vad_filter=c.vad_filter,
            vad_parameters={"min_silence_duration_ms": c.vad_min_silence_ms},
            condition_on_previous_text=False,    # 앞 문장에 끌려 같은 말을 반복하는 환각 방지
            without_timestamps=True,
        )
        language = getattr(info, "language", "") or ""
        parts = []
        for s in segments:
            if (getattr(s, "no_speech_prob", 0.0) > c.no_speech_threshold
                    and getattr(s, "avg_logprob", 0.0) < c.logprob_threshold):
                continue
            parts.append(s.text.strip())
        text = " ".join(p for p in parts if p).strip()
        if result_filter.is_korean(language):          # FR-2.4
            return None
        if result_filter.is_junk(text):                # FR-2.5
            return None
        return Transcript(seg.utt_id, seg.kind, text, language, seg.start_time, seg.created_at)
