"""캡처 → 인식 → 번역을 한 줄로 이어서 확인하고, 지연 시간(NFR-1)을 측정한다 (Windows).

  python -m realtrans.tools.set_key                      # 처음 한 번: DeepL 키 저장 (화면에 안 보임)
  python -m realtrans.tools.pipeline_check --seconds 60
  python -m realtrans.tools.pipeline_check --seconds 60 --google-only   # 대체 엔진 확인
  python -m realtrans.tools.pipeline_check --seconds 60 --bad-key       # DeepL 실패 → Google 전환 확인

키는 환경 변수 DEEPL_API_KEY가 있으면 그것을, 없으면 설정 파일의 값을 쓴다.
"""
import argparse
import os
import queue
import time

from ..core.messages import Kind
from ..core.settings import SettingsManager
from ..ss1_capture.capturer import LoopbackCapturer
from ..ss1_capture.segmenter import SegmenterConfig
from ..ss2_stt.worker import SttWorker
from ..ss3_translate.engines import DeepLEngine, GoogleEngine
from ..ss3_translate.router import TranslationRouter
from ..ss3_translate.worker import TranslatorWorker


def status(ev) -> None:
    extra = f"\n         상세: {ev.detail}" if ev.detail and ev.level.value != "info" else ""
    print(f"  [상태] {ev.source} {ev.level.value}/{ev.code}: {ev.message}{extra}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=int, default=60)
    ap.add_argument("--model", default="small", choices=["base", "small", "large-v3-turbo", "large-v3"])
    ap.add_argument("--cpu", action="store_true")
    ap.add_argument("--google-only", action="store_true")
    ap.add_argument("--bad-key", action="store_true", help="일부러 잘못된 키로 DeepL 실패 상황을 시험")
    ap.add_argument("--device", default="")
    ap.add_argument("--threshold-db", type=float, default=-45.0)
    ap.add_argument("--hide-interim", action="store_true")
    ap.add_argument("--no-context", action="store_true", help="앞 문장을 문맥으로 보내지 않음(비교용)")
    ap.add_argument("--formality", default="", choices=["", "prefer_more", "prefer_less"],
                    help="DeepL 존댓말 선호(한국어 미지원이면 DeepL이 무시)")
    a = ap.parse_args()

    key = os.environ.get("DEEPL_API_KEY") or SettingsManager().load().deepl_api_key
    if a.bad_key:
        key = "00000000-0000-0000-0000-000000000000:fx"
    engines, deepl = [], None
    if key and not a.google_only:
        try:
            deepl = DeepLEngine(key, formality=a.formality)
            engines.append(deepl)
        except Exception as e:
            print(f"DeepL 준비 실패: {type(e).__name__}: {e}")
    elif not a.google_only:
        print("DeepL 키가 없습니다 → Google 번역만 사용합니다. (키 저장: python -m realtrans.tools.set_key)")
    try:
        engines.append(GoogleEngine())
    except Exception as e:
        print(f"Google 번역 준비 실패: {type(e).__name__}: {e}  (pip install deep-translator)")
    if not engines:
        print("사용할 번역 엔진이 없습니다.")
        return

    seg_q, tr_q, out_q = queue.Queue(), queue.Queue(), queue.Queue()
    stt = SttWorker(seg_q, tr_q, a.model, status, force_device="cpu" if a.cpu else None)
    router = TranslationRouter(engines, status)
    trans = TranslatorWorker(tr_q, out_q, router, on_status=status, use_context=not a.no_context)
    stt.start(); stt.ready.wait()
    if stt.failed:
        return
    trans.start()
    cap = LoopbackCapturer(seg_q, status, a.device, SegmenterConfig(energy_threshold_db=a.threshold_db))
    cap.start()
    print(f"\n실시간 확인: 인식 {stt.mode_label} / 엔진 {', '.join(e.name for e in engines)} / {a.seconds}초")
    print("영어 말소리가 나오는 영상을 재생하세요. (Ctrl+C 중단)\n")

    e2e = []
    def show(o) -> None:
        tag = "최종" if o.kind == Kind.FINAL else "중간"
        if o.kind == Kind.INTERIM and a.hide_interim:
            return
        if o.failed:
            print(f"  [{tag} #{o.utt_id}] {o.source}\n        ⚠ 번역 실패 (원문만 표시)")
            return
        mark = "·" if o.stale else o.engine
        line = f"  [{tag} #{o.utt_id}] {o.source}\n        → {o.target}  ({mark})"
        if o.kind == Kind.FINAL and o.latency is not None:
            e2e.append(o.latency)
            line += f"   ◀ 발화 종료 판정 후 {o.latency:.2f}초"
        print(line)

    t0 = time.time()
    try:
        while time.time() - t0 < a.seconds:
            try:
                show(out_q.get(timeout=0.25))
            except queue.Empty:
                pass
    except KeyboardInterrupt:
        pass
    finally:
        cap.stop()
        time.sleep(2.0)
        while not out_q.empty():
            show(out_q.get())
        stt.stop(); trans.stop()

    fin = [s for s in trans.stats if s[1] == Kind.FINAL]
    print("\n요약")
    print(f"  인식 모드: {stt.mode_label}")
    if e2e:
        print(f"  최종 번역 확정(발화 종료 판정 후): 평균 {sum(e2e)/len(e2e):.2f}초 / 최대 {max(e2e):.2f}초 ({len(e2e)}건)")
        print(f"  NFR-1(GPU 기준 1초 이내): {'충족' if max(e2e) <= 1.0 else '초과 건 있음'}")
    sf = [x for x in stt.stats if x[1] == Kind.FINAL]
    if sf:
        el = [x[3] for x in sf]
        print(f"  음성 인식 시간(최종): 평균 {sum(el)/len(el):.2f}초 / 최대 {max(el):.2f}초 ({len(el)}건)")
    if fin:
        print(f"  번역 호출 시간(최종): 평균 {sum(s[3] for s in fin)/len(fin):.2f}초")
    print(f"  번역 호출 생략: 호출 제한 {trans.skipped_by_limiter}건, 밀려서 건너뜀 {trans.skipped_pending}건")
    print(f"  최종 번역 재사용(중간과 같은 문장): {trans.reused_finals}건, 늦게 끝나 버린 중간 번역: {trans.dropped_late_interims}건")
    print(f"  이번 실행에서 번역으로 보낸 글자 수: {router.chars_sent or '없음'}")
    if deepl and hasattr(deepl, "context_ok"):
        print(f"  DeepL 문맥(context) 사용: {'예' if deepl.context_ok else '거절되어 꺼짐'}, 문맥 글자 {deepl.context_chars_sent:,}자(과금 여부는 사용량으로 확인)")
    if deepl:
        u = deepl.get_usage()
        if u:
            print(f"  DeepL 이번 달 사용량: {u[0]:,} / {u[1]:,}자 ({u[0] / u[1] * 100:.1f}%)")


if __name__ == "__main__":
    main()
