"""서브시스템 사이에서 주고받는 메시지 정의.

SS-1 → SS-2: AudioSegment
SS-2 → SS-3: Transcript
SS-3 → SS-5/7: Translation
SS-1~3 → SS-4 → SS-5: StatusEvent

시각(start_time 등)은 캡처를 시작한 순간을 0으로 하는 스트림 시간(초)이다.
"""
from __future__ import annotations

import enum
import time
from dataclasses import dataclass, field
from typing import Optional

import numpy as np

SAMPLE_RATE = 16000  # 후속 단계(Whisper)가 요구하는 샘플레이트


class Kind(str, enum.Enum):
    INTERIM = "interim"  # 발화 진행 중 (FR-1.7)
    FINAL = "final"      # 발화 종료 (FR-1.8)


@dataclass(frozen=True)
class AudioSegment:
    utt_id: int          # 같은 발화의 중간·최종은 같은 ID (FR-1.8)
    kind: Kind
    pcm: np.ndarray      # float32, 모노, SAMPLE_RATE, -1.0~1.0
    start_time: float    # 이 구간 시작의 스트림 시간(초)
    sample_rate: int = SAMPLE_RATE
    created_at: float = field(default_factory=time.monotonic)  # 세그먼트가 만들어진 시각(지연 측정용)

    @property
    def duration(self) -> float:
        return len(self.pcm) / self.sample_rate


@dataclass(frozen=True)
class Transcript:
    utt_id: int
    kind: Kind
    text: str
    language: str        # 감지된 언어 코드 (예: "en")
    start_time: float
    origin_time: float = 0.0     # 원본 AudioSegment.created_at (끝에서 끝까지 지연 측정용)


@dataclass(frozen=True)
class Translation:
    utt_id: int
    kind: Kind
    source: str                  # 원문
    target: str                  # 번역문 (번역 실패 시 빈 문자열)
    engine: str                  # "deepl" / "google" / "none"
    timestamp: float             # 번역 완료 시각 (time.time())
    failed: bool = False         # 모든 엔진 실패 (FR-3.4)
    stale: bool = False          # 이번 중간 결과는 번역을 새로 하지 않음 (target은 직전 번역, source만 최신)
    origin_time: float = 0.0
    latency: Optional[float] = None   # 발화 종료 판정(세그먼트 생성)부터 번역 완료까지(초)


class Level(str, enum.Enum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


@dataclass(frozen=True)
class StatusEvent:
    source: str                  # "SS-1" / "SS-2" / "SS-3" / "SS-4"
    level: Level
    code: str                    # 예: "device_lost", "model_loading", "model_ready"
    message: str
    detail: Optional[str] = field(default=None)
