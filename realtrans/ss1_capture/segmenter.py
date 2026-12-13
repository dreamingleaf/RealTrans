"""UtteranceSegmenter (SS-1) — 오디오를 발화 단위로 분할한다.

FR-1.3 무음 길이로 발화 끝을 판단 / FR-1.4 최대 길이 강제 분할 + 겹침
FR-1.5 에너지 기준 무음은 전달하지 않음 / FR-1.7 1초마다 중간 세그먼트
FR-1.8 최종 세그먼트, 같은 발화는 같은 ID

플랫폼과 무관한 순수 로직이다 (오디오 장치 없이 테스트 가능).
입력은 16kHz 모노 float32. feed()에 임의 길이로 넣으면 완성된 세그먼트 목록을 돌려준다.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import List

import numpy as np

from ..core.messages import SAMPLE_RATE, AudioSegment, Kind


@dataclass
class SegmenterConfig:
    sample_rate: int = SAMPLE_RATE
    frame_ms: int = 20
    energy_threshold_db: float = -45.0   # 이 값 이상이면 소리 있음 (dBFS)
    start_voiced_ms: int = 60            # 이만큼 연속으로 소리가 나야 발화 시작
    end_silence_sec: float = 0.7         # 이만큼 무음이면 발화 종료 (FR-1.3)
    max_utterance_sec: float = 15.0      # 강제 분할 길이 (FR-1.4)
    overlap_sec: float = 1.0             # 강제 분할 때 다음 구간에 겹쳐 넣을 길이
    interim_interval_sec: float = 1.0    # 중간 세그먼트 간격 (FR-1.7)
    min_utterance_sec: float = 0.3       # 이보다 짧은 소리 조각은 버림
    preroll_sec: float = 0.2             # 발화 앞부분이 잘리지 않게 붙이는 길이
    tail_keep_sec: float = 0.2           # 최종 세그먼트 끝에 남길 무음 길이
    split_search_sec: float = 3.0        # 강제 분할 때 가장 조용한 지점을 찾을 구간(끝에서부터)
    split_quiet_db: float = -30.0        # 이보다 조용한 지점이 있으면 거기서 자름 (문장 중간 절단 방지)
    split_overlap_sec: float = 0.2       # 조용한 지점에서 자를 때 겹침


class UtteranceSegmenter:
    def __init__(self, config: SegmenterConfig | None = None):
        self.cfg = config or SegmenterConfig()
        c = self.cfg
        self._frame_len = c.sample_rate * c.frame_ms // 1000
        self._frame_dur = self._frame_len / c.sample_rate
        self._start_frames = max(1, round(c.start_voiced_ms / c.frame_ms))
        self._preroll_frames = round(c.preroll_sec / self._frame_dur)
        self._pending = np.zeros(0, dtype=np.float32)
        self._frame_idx = 0              # 처리한 프레임 수 (= 스트림 시간)
        self._next_id = 0
        self._reset_idle()

    # ---- 상태 ----
    def _reset_idle(self) -> None:
        self._in_speech = False
        self._preroll: deque = deque(maxlen=self._preroll_frames + self._start_frames)
        self._voiced_run = 0
        self._buf: List[np.ndarray] = []
        self._silence_run = 0
        self._utt_id = -1
        self._utt_start = 0.0
        self._next_interim = 0.0
        self._interim_sent = False

    # ---- 공개 API ----
    def feed(self, samples: np.ndarray) -> List[AudioSegment]:
        out: List[AudioSegment] = []
        samples = np.asarray(samples, dtype=np.float32)
        if self._pending.size:
            samples = np.concatenate([self._pending, samples])
        n_frames = len(samples) // self._frame_len
        for i in range(n_frames):
            frame = samples[i * self._frame_len:(i + 1) * self._frame_len]
            self._process_frame(frame, out)
        self._pending = samples[n_frames * self._frame_len:].copy()
        return out

    def flush(self) -> List[AudioSegment]:
        """캡처를 멈출 때 호출. 진행 중인 발화를 최종으로 마무리한다."""
        out: List[AudioSegment] = []
        if self._in_speech:
            self._finish(out, trim=True)
        self._pending = np.zeros(0, dtype=np.float32)
        return out

    # ---- 내부 ----
    def _is_voiced(self, frame: np.ndarray) -> bool:
        rms = float(np.sqrt(np.mean(frame * frame))) if frame.size else 0.0
        db = 20.0 * np.log10(rms) if rms > 0 else -120.0
        return db >= self.cfg.energy_threshold_db

    def _process_frame(self, frame: np.ndarray, out: List[AudioSegment]) -> None:
        c = self.cfg
        voiced = self._is_voiced(frame)
        self._frame_idx += 1
        now = self._frame_idx * self._frame_dur   # 이 프레임이 끝나는 시각

        if not self._in_speech:
            self._preroll.append(frame)
            self._voiced_run = self._voiced_run + 1 if voiced else 0
            if self._voiced_run >= self._start_frames:
                self._begin(list(self._preroll), now)
            return

        self._buf.append(frame)
        self._silence_run = 0 if voiced else self._silence_run + 1
        length = len(self._buf) * self._frame_dur

        if self._silence_run * self._frame_dur >= c.end_silence_sec:
            self._finish(out, trim=True)
        elif length >= c.max_utterance_sec:
            self._force_split(out, now)
        elif length >= self._next_interim:
            if self._silence_run == 0:      # 새 소리가 있을 때만 중간 결과를 보냄
                out.append(self._make(Kind.INTERIM, self._buf))
                self._interim_sent = True
            self._next_interim += c.interim_interval_sec

    def _begin(self, frames: List[np.ndarray], now: float) -> None:
        self._in_speech = True
        self._buf = frames
        self._utt_id = self._next_id
        self._next_id += 1
        self._utt_start = now - len(frames) * self._frame_dur
        self._silence_run = 0
        self._interim_sent = False
        self._next_interim = self.cfg.interim_interval_sec
        self._preroll.clear()
        self._voiced_run = 0

    def _make(self, kind: Kind, frames: List[np.ndarray]) -> AudioSegment:
        return AudioSegment(self._utt_id, kind, np.concatenate(frames), self._utt_start)

    def _finish(self, out: List[AudioSegment], trim: bool) -> None:
        c = self.cfg
        frames = self._buf
        if trim:
            keep_tail = round(c.tail_keep_sec / self._frame_dur)
            cut = max(0, self._silence_run - keep_tail)
            if cut:
                frames = frames[:len(frames) - cut]
        speech_len = (len(frames) - min(self._silence_run, len(frames))) * self._frame_dur
        # 너무 짧은 소리 조각은 버리되, 이미 중간 결과를 보냈다면 최종도 반드시 보낸다
        if self._interim_sent or speech_len >= c.min_utterance_sec:
            out.append(self._make(Kind.FINAL, frames))
        self._reset_idle()

    def _quiet_cut(self):
        """버퍼 끝쪽 구간에서 가장 조용한 100ms 지점의 프레임 위치. 충분히 조용하지 않으면 None."""
        c = self.cfg
        win = max(1, round(0.1 / self._frame_dur))
        n = len(self._buf)
        lo = max(win, n - round(c.split_search_sec / self._frame_dur))
        if n - lo < win:
            return None
        e = np.array([float(np.mean(f * f)) for f in self._buf[lo:]])
        if len(e) < win:
            return None
        sums = np.convolve(e, np.ones(win) / win, mode="valid")
        i = int(len(sums) - 1 - np.argmin(sums[::-1]))      # 같은 값이면 더 뒤쪽(긴 구간)
        level = sums[i]
        db = 10.0 * np.log10(level) if level > 0 else -120.0
        if db > c.split_quiet_db:
            return None
        cut = lo + i + win // 2
        return cut if cut > win else None

    def _force_split(self, out: List[AudioSegment], now: float) -> None:
        """최대 길이 도달: 지금까지를 최종으로 내보내고, 끝부분을 겹쳐 새 발화를 이어간다 (FR-1.4)."""
        cut = self._quiet_cut()
        if cut is not None:                  # 말 사이의 잠깐 쉬는 곳에서 자른다
            head = self._buf[:cut]
            out.append(self._make(Kind.FINAL, head))
            overlap_n = min(cut, round(self.cfg.split_overlap_sec / self._frame_dur))
            overlap = self._buf[cut - overlap_n:]
        else:
            out.append(self._make(Kind.FINAL, self._buf))
            overlap_n = min(len(self._buf), round(self.cfg.overlap_sec / self._frame_dur))
            overlap = self._buf[len(self._buf) - overlap_n:]
        self._utt_id = self._next_id
        self._next_id += 1
        self._buf = list(overlap)
        self._utt_start = now - len(overlap) * self._frame_dur
        self._silence_run = 0
        self._interim_sent = False
        self._next_interim = len(overlap) * self._frame_dur + self.cfg.interim_interval_sec
