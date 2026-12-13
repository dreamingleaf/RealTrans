"""장치 샘플레이트 → 16kHz 모노 변환 (스트리밍, 조각 경계에서 이어짐).

음성 인식용이라 간단한 방식(이동평균으로 고주파 감쇠 후 선형 보간)을 쓴다.
정수 배(48000→16000 등)는 평균 묶기로 빠르게 처리한다.
"""
from __future__ import annotations

import numpy as np


def to_mono(data: np.ndarray, channels: int) -> np.ndarray:
    if channels <= 1:
        return data.astype(np.float32, copy=False)
    n = (len(data) // channels) * channels
    return data[:n].reshape(-1, channels).mean(axis=1).astype(np.float32)


class StreamResampler:
    def __init__(self, in_rate: int, out_rate: int):
        self.in_rate, self.out_rate = int(in_rate), int(out_rate)
        self.step = self.in_rate / self.out_rate
        self._factor = self.in_rate // self.out_rate if self.in_rate % self.out_rate == 0 else 0
        self._tail = np.zeros(0, dtype=np.float32)   # 아직 처리 못한 입력
        self._t = 0.0                                # tail 기준 다음 출력 위치(입력 샘플 단위)

    def process(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float32)
        if self.in_rate == self.out_rate:
            return x
        if self._factor:                             # 정수 배
            buf = np.concatenate([self._tail, x])
            n = (len(buf) // self._factor) * self._factor
            self._tail = buf[n:].copy()
            return buf[:n].reshape(-1, self._factor).mean(axis=1).astype(np.float32)
        buf = np.concatenate([self._tail, x])
        w = max(1, int(self.step))                   # 간단한 저역 통과
        if w > 1:
            k = np.ones(w, dtype=np.float32) / w
            filt = np.convolve(buf, k, mode="same")
        else:
            filt = buf
        n = len(filt)
        pos = np.arange(self._t, n - 1, self.step)
        out = np.interp(pos, np.arange(n), filt).astype(np.float32)
        next_t = (pos[-1] + self.step) if len(pos) else self._t
        consumed = min(int(next_t), n)
        self._tail = buf[consumed:].copy()
        self._t = next_t - consumed
        return out
