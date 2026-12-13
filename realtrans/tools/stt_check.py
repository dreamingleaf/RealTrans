"""SS-2 동작 확인용 (Windows).

  # 1) 앞에서 저장한 wav 파일을 인식 (캡처 없이)
  python -m realtrans.tools.stt_check --wav out_wav\\utt001.wav --model small

  # 2) 실시간: 영상을 재생해 두고 캡처 → 인식을 한 줄로 확인
  python -m realtrans.tools.stt_check --live --seconds 60 --model small

  --cpu 로 CPU를 강제할 수 있다 (GPU와 속도 비교용).
"""
import argparse
import queue
import time
import wave
from pathlib import Path

import numpy as np

from ..core.messages import AudioSegment, Kind
from ..ss2_stt.worker import SttWorker


def read_wav(path: str) -> np.ndarray:
    with wave.open(path, "rb") as w:
        assert w.getframerate() == 16000 and w.getnchannels() == 1, "16kHz 모노 wav만 지원합니다"
        return np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768


def show_status(ev) -> None:
    extra = f"\n         상세: {ev.detail}" if ev.detail and ev.level.value != "info" else ""
    print(f"  [상태] {ev.level.value}/{ev.code}: {ev.message}{extra}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--wav", nargs="*", default=[])
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--seconds", type=int, default=60)
    ap.add_argument("--model", default="small", choices=["base", "small", "large-v3-turbo", "large-v3"])
    ap.add_argument("--cpu", action="store_true")
    ap.add_argument("--device", default="", help="(live) 캡처 장치 이름")
    ap.add_argument("--threshold-db", type=float, default=-45.0)
    a = ap.parse_args()

    in_q, out_q = queue.Queue(), queue.Queue()
    worker = SttWorker(in_q, out_q, a.model, show_status, force_device="cpu" if a.cpu else None)
    t_load = time.time()
    worker.start()
    worker.ready.wait()
    if worker.failed:
        print("모델 로드 실패 — 위 상태 메시지를 알려 주세요.")
        return
    print(f"\n모델 로드 {time.time() - t_load:.1f}초 / 모드: {worker.mode_label} / 모델: {a.model}\n")

    if a.wav:
        for i, p in enumerate(a.wav):
            pcm = read_wav(p)
            in_q.put(AudioSegment(i, Kind.FINAL, pcm, 0.0))
        done = 0
        deadline = time.time() + 180
        while len(worker.stats) < len(a.wav) and time.time() < deadline:
            time.sleep(0.2)                       # 모든 파일 처리가 끝날 때까지 대기
        while not out_q.empty():
            tr = out_q.get()
            done += 1
            st = [s for s in worker.stats if s[0] == tr.utt_id][-1]
            print(f"[{Path(a.wav[tr.utt_id]).name}] 언어={tr.language} 오디오 {st[2]:.1f}초 → 인식 {st[3]:.2f}초")
            print(f"   {tr.text}\n")
        print(f"완료 (결과가 나온 파일 {done}/{len(a.wav)}, 나머지는 한국어·무음·환각으로 걸러짐)")
        worker.stop()
        return

    if a.live:
        from ..ss1_capture.capturer import LoopbackCapturer
        from ..ss1_capture.segmenter import SegmenterConfig
        cap = LoopbackCapturer(in_q, show_status, a.device, SegmenterConfig(energy_threshold_db=a.threshold_db))
        cap.start()
        print(f"실시간 확인: {cap.device_label} / {a.seconds}초. 영상을 재생하세요. (Ctrl+C 중단)\n")
        t0 = time.time()
        try:
            while time.time() - t0 < a.seconds:
                try:
                    tr = out_q.get(timeout=0.25)
                except queue.Empty:
                    continue
                tag = "최종" if tr.kind == Kind.FINAL else "중간"
                st = next((s for s in reversed(worker.stats) if s[0] == tr.utt_id and s[1] == tr.kind), None)
                lat = f"  (오디오 {st[2]:.1f}초 → 인식 {st[3]:.2f}초)" if st else ""
                print(f"  [{tag} #{tr.utt_id}] {tr.text}{lat}")
        except KeyboardInterrupt:
            pass
        finally:
            cap.stop()
            time.sleep(1.5)
            while not out_q.empty():
                tr = out_q.get()
                print(f"  [{'최종' if tr.kind == Kind.FINAL else '중간'} #{tr.utt_id}] {tr.text}")
            worker.stop()
        fin = [s for s in worker.stats if s[1] == Kind.FINAL]
        itm = [s for s in worker.stats if s[1] == Kind.INTERIM]
        def avg(L): return sum(x[3] for x in L) / len(L) if L else 0
        print(f"\n요약: 모드 {worker.mode_label} | 중간 {len(itm)}건 평균 {avg(itm):.2f}초 | "
              f"최종 {len(fin)}건 평균 {avg(fin):.2f}초 | 건너뛴 중간 {worker.skipped_interims}건")


if __name__ == "__main__":
    main()
