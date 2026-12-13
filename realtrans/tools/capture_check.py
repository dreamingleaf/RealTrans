"""SS-1 동작 확인용 (Windows). 영상을 재생해 놓고 실행하면 발화 분할 결과를 출력한다.

  python -m realtrans.tools.capture_check --list
  python -m realtrans.tools.capture_check --seconds 40 --save-dir out_wav
  python -m realtrans.tools.capture_check --threshold-db -50      # 조용한 소리를 놓칠 때
"""
import argparse
import queue
import time
import wave
from pathlib import Path

import numpy as np

from ..core.messages import Kind
from ..ss1_capture.capturer import LoopbackCapturer, list_loopback_devices
from ..ss1_capture.segmenter import SegmenterConfig


def save_wav(path: Path, pcm: np.ndarray, rate: int = 16000) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes((np.clip(pcm, -1, 1) * 32767).astype("<i2").tobytes())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true", help="캡처 가능한 장치 목록")
    ap.add_argument("--device", default="", help="장치 이름 (비우면 기본 출력 장치)")
    ap.add_argument("--seconds", type=int, default=30)
    ap.add_argument("--threshold-db", type=float, default=-45.0)
    ap.add_argument("--end-silence", type=float, default=0.7)
    ap.add_argument("--save-dir", default="")
    a = ap.parse_args()

    if a.list:
        for d in list_loopback_devices():
            print(f"[{d['index']}] {d['name']}  ({d['rate']}Hz, {d['channels']}ch)")
        return

    q: "queue.Queue" = queue.Queue()
    cfg = SegmenterConfig(energy_threshold_db=a.threshold_db, end_silence_sec=a.end_silence)
    cap = LoopbackCapturer(q, on_status=lambda ev: print(f"  [상태] {ev.level.value}/{ev.code}: {ev.message}"),
                           device_name=a.device, seg_config=cfg)
    out_dir = Path(a.save_dir) if a.save_dir else None
    if out_dir:
        out_dir.mkdir(parents=True, exist_ok=True)
    cap.start()
    print(f"캡처 중: {cap.device_label} / {a.seconds}초 / 임계값 {a.threshold_db} dBFS")
    print("영상이나 음악을 재생하세요. (Ctrl+C로 중단)\n")
    t0, last_print, n_final = time.time(), 0.0, 0
    try:
        while time.time() - t0 < a.seconds:
            try:
                seg = q.get(timeout=0.25)
                tag = "최종" if seg.kind == Kind.FINAL else "중간"
                print(f"  발화 {seg.utt_id:>3} {tag}  길이 {seg.duration:5.2f}초  시작 {seg.start_time:7.2f}초")
                if seg.kind == Kind.FINAL:
                    n_final += 1
                    if out_dir:
                        save_wav(out_dir / f"utt{seg.utt_id:03d}.wav", seg.pcm)
            except queue.Empty:
                pass
            if time.time() - last_print > 1.0:
                last_print = time.time()
                print(f"  (입력 레벨 {cap.last_level_db:6.1f} dBFS)")
    except KeyboardInterrupt:
        pass
    finally:
        cap.stop()
        while not q.empty():
            seg = q.get()
            if seg.kind == Kind.FINAL:
                n_final += 1
                print(f"  발화 {seg.utt_id:>3} 최종(마무리) 길이 {seg.duration:5.2f}초")
                if out_dir:
                    save_wav(out_dir / f"utt{seg.utt_id:03d}.wav", seg.pcm)
    print(f"\n최종 세그먼트 {n_final}개" + (f", wav 저장: {out_dir}" if out_dir else ""))


if __name__ == "__main__":
    main()
