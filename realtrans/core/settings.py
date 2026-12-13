"""SettingsManager (SS-6) — 설정 검증·저장·불러오기.

FR-6.2 설정 파일 저장, 재시작 시 자동 불러오기
FR-6.3 API 키는 로그·repr에 출력하지 않음
FR-6.4 파일이 없거나 손상되면 기본값으로 시작
FR-6.1(보완) save_history: 이력 저장 여부 (FR-7.5)

잘못된 값은 그 항목만 기본값으로 되돌리고 나머지는 살린다.
"""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, fields, asdict
from pathlib import Path
from typing import Any, Dict, Optional

STT_MODELS = ("base", "small", "large-v3-turbo", "large-v3")


@dataclass
class Settings:
    deepl_api_key: str = ""
    azure_api_key: str = ""         # 대체 번역 (Azure Translator)
    azure_region: str = ""          # 예: koreacentral (지역 리소스일 때)
    stt_model: str = "small"
    capture_device: str = ""        # "" = 기본 출력 장치
    always_on_top: bool = True
    opacity: float = 0.85           # 0.2 ~ 1.0
    save_history: bool = True

    def __repr__(self) -> str:      # API 키가 로그에 새지 않게 (FR-6.3)
        masked = "***" if self.deepl_api_key else ""
        az = "***" if self.azure_api_key else ""
        return (f"Settings(deepl_api_key={masked!r}, azure_api_key={az!r}, azure_region={self.azure_region!r}, stt_model={self.stt_model!r}, "
                f"capture_device={self.capture_device!r}, always_on_top={self.always_on_top}, "
                f"opacity={self.opacity}, save_history={self.save_history})")


def _valid(name: str, value: Any) -> bool:
    if name in ("deepl_api_key", "azure_api_key", "azure_region", "capture_device"):
        return isinstance(value, str)
    if name == "stt_model":
        return value in STT_MODELS
    if name in ("always_on_top", "save_history"):
        return isinstance(value, bool)
    if name == "opacity":
        return (isinstance(value, (int, float)) and not isinstance(value, bool)
                and 0.2 <= float(value) <= 1.0)
    return False


def default_config_path() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home() / ".config")
    return Path(base) / "RealTrans" / "config.json"


class SettingsManager:
    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path) if path else default_config_path()
        self.settings = Settings()
        self.load_problems: list[str] = []   # 화면에 알릴 수 있도록 남김

    def load(self) -> Settings:
        self.settings = Settings()
        self.load_problems = []
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("설정 파일 최상위가 객체가 아님")
        except FileNotFoundError:
            return self.settings
        except (OSError, ValueError) as e:       # JSON 손상 포함 (JSONDecodeError는 ValueError)
            self.load_problems.append(f"설정 파일을 읽지 못해 기본값으로 시작: {e}")
            return self.settings
        for f in fields(Settings):
            if f.name not in raw:
                continue
            if _valid(f.name, raw[f.name]):
                value = float(raw[f.name]) if f.name == "opacity" else raw[f.name]
                setattr(self.settings, f.name, value)
            else:
                self.load_problems.append(f"'{f.name}' 값이 올바르지 않아 기본값 사용")
        return self.settings

    def update(self, **changes: Any) -> Dict[str, str]:
        """검증을 통과한 항목만 반영하고, 거절된 항목과 이유를 돌려준다."""
        rejected: Dict[str, str] = {}
        names = {f.name for f in fields(Settings)}
        for k, v in changes.items():
            if k not in names:
                rejected[k] = "알 수 없는 설정 항목"
            elif not _valid(k, v):
                rejected[k] = "허용되지 않는 값"
            else:
                setattr(self.settings, k, float(v) if k == "opacity" else v)
        return rejected

    def save(self) -> None:
        """임시 파일에 쓴 뒤 교체해서, 저장 도중 꺼져도 파일이 깨지지 않게 한다."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(asdict(self.settings), fh, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def reset_to_defaults(self) -> Settings:
        self.settings = Settings()
        return self.settings
