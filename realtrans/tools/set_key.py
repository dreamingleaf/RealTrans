"""DeepL API 키를 설정 파일에 저장한다. 키는 입력할 때 화면에 보이지 않는다.

  python -m realtrans.tools.set_key
저장 위치: %APPDATA%\\RealTrans\\config.json
"""
import getpass

from ..core.settings import SettingsManager


def main() -> None:
    m = SettingsManager()
    m.load()
    key = getpass.getpass("DeepL API 키 (붙여넣기 후 Enter, 화면에는 안 보임): ").strip()
    if not key:
        print("입력이 없어 저장하지 않았습니다.")
        return
    rejected = m.update(deepl_api_key=key)
    if rejected:
        print("저장 실패:", rejected)
        return
    m.save()
    kind = "무료(Free)" if key.endswith(":fx") else "유료(Pro)"
    print(f"저장했습니다 ({kind} 키로 보임): {m.path}")


if __name__ == "__main__":
    main()
