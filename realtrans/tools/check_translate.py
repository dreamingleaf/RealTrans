"""번역 연결만 빠르게 점검한다 (오디오 없이, 몇 초).  키 값은 화면에 출력하지 않는다.

  python -m realtrans.tools.check_translate
"""
import os

from ..core.settings import SettingsManager
from ..ss3_translate.engines import AzureEngine, DeepLEngine, GoogleEngine, TranslationError

SAMPLE = "Hello, this is a quick connection test."


def main() -> None:
    key = os.environ.get("DEEPL_API_KEY") or SettingsManager().load().deepl_api_key
    print("== DeepL ==")
    if not key:
        print("  키가 없습니다. python -m realtrans.tools.set_key 로 저장하세요.")
    else:
        notes = []
        if key != key.strip() or any(ch in key for ch in " \t\r\n\"'"):
            notes.append("공백이나 따옴표가 섞여 있음")
        kind = "무료(:fx로 끝남)" if key.endswith(":fx") else "유료 형식(:fx로 안 끝남)"
        print(f"  저장된 키: 길이 {len(key)}자, {kind}" + (f", 주의: {', '.join(notes)}" if notes else ""))
        print("  (무료 키는 보통 39자이고 끝이 :fx, 유료 키는 보통 36자입니다)")
        if not key.endswith(":fx") and len(key) == 36:
            print("  → 무료 키를 받으셨다면 끝의 ':fx'가 빠진 채 저장된 것일 수 있습니다. 키를 다시 복사하세요.")
        try:
            eng = DeepLEngine(key)
            print(f"  번역 시험: {eng.translate(SAMPLE)}")
            u = eng.get_usage()
            if u:
                print(f"  이번 달 사용량: {u[0]:,} / {u[1]:,}자")
            print("  결과: DeepL 정상")
        except TranslationError as e:
            print(f"  결과: 실패 — {e}")
        except Exception as e:
            print(f"  결과: 준비 실패 — {type(e).__name__}: {e}")
    print("\n== Azure Translator ==")
    cfg = SettingsManager().load()
    akey = os.environ.get("AZURE_TRANSLATOR_KEY") or cfg.azure_api_key
    if not akey:
        print("  키가 없습니다 (앱의 설정 창에서 입력하거나 환경 변수 AZURE_TRANSLATOR_KEY).")
    else:
        try:
            print(f"  번역 시험: {AzureEngine(akey, cfg.azure_region).translate(SAMPLE)}")
            print("  결과: Azure 정상")
        except TranslationError as e:
            print(f"  결과: 실패 — {e}  (401/403이면 키·지역 확인)")
    print("\n== Google 번역 (deep-translator) ==")
    try:
        print(f"  번역 시험: {GoogleEngine().translate(SAMPLE)}")
        print("  결과: Google 정상")
    except TranslationError as e:
        print(f"  결과: 실패 — {e}")
    except Exception as e:
        print(f"  결과: 준비 실패 — {type(e).__name__}: {e}")


if __name__ == "__main__":
    main()
