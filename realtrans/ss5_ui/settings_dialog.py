"""설정 창 (SS-5/SS-6) — FR-6.1 항목을 고치고 저장한다.

저장 규칙(apply_changes)은 화면과 분리해 두어 테스트할 수 있다.
- API 키 칸을 비워 두면 기존 키를 유지한다. 지우려면 '키 지우기'를 체크한다.
- 모델·키·장치는 정지 후 다시 시작할 때 적용된다. 투명도·항상 위는 바로 적용된다.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QSlider, QVBoxLayout)

from ..core.settings import Settings, SettingsManager

MODEL_LABELS = {
    "base": "base — 가장 빠름, 정확도 낮음",
    "small": "small — 권장 (빠르고 충분히 정확)",
    "large-v3-turbo": "large-v3-turbo — 더 정확, 처음 한 번 1.6GB 내려받음",
    "large-v3": "large-v3 — 가장 정확, 느림(1초 넘는 경우 많음)",
}
RESTART_FIELDS = ("stt_model", "deepl_api_key", "azure_api_key", "azure_region", "capture_device")


def apply_changes(sm: SettingsManager, changes: Dict[str, Any]) -> Dict[str, Any]:
    """검증·저장. 결과: {'rejected': {...}, 'restart_needed': bool, 'save_error': str|None}"""
    before = {k: getattr(sm.settings, k) for k in RESTART_FIELDS}
    rejected = sm.update(**changes)
    err = None
    try:
        sm.save()
    except OSError as e:
        err = f"{type(e).__name__}: {e}"
    restart = any(getattr(sm.settings, k) != before[k] for k in RESTART_FIELDS)
    return {"rejected": rejected, "restart_needed": restart, "save_error": err}


def default_device_lister() -> List[str]:
    try:
        from ..ss1_capture.capturer import list_loopback_devices
        return [d["name"] for d in list_loopback_devices()]
    except Exception:
        return []


class SettingsDialog(QDialog):
    def __init__(self, sm: SettingsManager, parent=None, device_lister: Callable[[], List[str]] = default_device_lister):
        super().__init__(parent)
        self.sm = sm
        s = sm.settings
        self.setWindowTitle("RealTrans 설정")
        self.setMinimumWidth(460)

        self.key = QLineEdit(); self.key.setEchoMode(QLineEdit.Password)
        self.key.setPlaceholderText("저장된 키 있음 — 바꾸려면 새 키 입력" if s.deepl_api_key else "DeepL API 키 (…:fx 로 끝나면 무료 키)")
        self.clear_key = QCheckBox("저장된 키 지우기"); self.clear_key.setEnabled(bool(s.deepl_api_key))
        self.az_key = QLineEdit(); self.az_key.setEchoMode(QLineEdit.Password)
        self.az_key.setPlaceholderText("저장된 키 있음 — 바꾸려면 새 키 입력" if s.azure_api_key else "Azure Translator 키 (선택, DeepL 실패 시 대체)")
        self.az_clear = QCheckBox("저장된 Azure 키 지우기"); self.az_clear.setEnabled(bool(s.azure_api_key))
        self.az_region = QLineEdit(s.azure_region); self.az_region.setPlaceholderText("예: koreacentral (지역 리소스일 때)")
        self.model = QComboBox()
        for name, label in MODEL_LABELS.items():
            self.model.addItem(label, name)
        self.model.setCurrentIndex(max(0, self.model.findData(s.stt_model)))
        self.device = QComboBox(); self.device.addItem("기본 출력 장치", "")
        for n in device_lister():
            self.device.addItem(n, n)
        i = self.device.findData(s.capture_device)
        if i < 0 and s.capture_device:                       # 지금은 안 보이는 장치도 값은 유지
            self.device.addItem(f"{s.capture_device} (연결 안 됨)", s.capture_device); i = self.device.count() - 1
        self.device.setCurrentIndex(max(0, i))
        self.opacity = QSlider(Qt.Horizontal); self.opacity.setRange(20, 100); self.opacity.setValue(round(s.opacity * 100))
        self.opacity_label = QLabel(f"{self.opacity.value()}%")
        self.opacity.valueChanged.connect(lambda v: self.opacity_label.setText(f"{v}%"))
        self.on_top = QCheckBox("항상 다른 창 위에 표시"); self.on_top.setChecked(s.always_on_top)
        self.history = QCheckBox("번역 이력 저장"); self.history.setChecked(s.save_history)

        form = QFormLayout()
        form.addRow("DeepL 키", self.key); form.addRow("", self.clear_key)
        form.addRow("Azure 키 (대체)", self.az_key); form.addRow("", self.az_clear)
        form.addRow("Azure 지역", self.az_region)
        form.addRow("음성 인식 모델", self.model)
        form.addRow("캡처 장치", self.device)
        row = QHBoxLayout(); row.addWidget(self.opacity, 1); row.addWidget(self.opacity_label)
        form.addRow("창 투명도", row)
        form.addRow("", self.on_top); form.addRow("", self.history)

        self.note = QLabel("모델·키·장치는 정지 후 다시 ‘시작’할 때 적용됩니다.")
        self.note.setStyleSheet("color:#6b7280;")
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel | QDialogButtonBox.RestoreDefaults)
        buttons.button(QDialogButtonBox.Save).setText("저장"); buttons.button(QDialogButtonBox.Cancel).setText("취소")
        buttons.button(QDialogButtonBox.RestoreDefaults).setText("기본값")
        buttons.accepted.connect(self._save); buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.RestoreDefaults).clicked.connect(self._defaults)
        self.error = QLabel(""); self.error.setStyleSheet("color:#dc2626;"); self.error.setWordWrap(True)

        lay = QVBoxLayout(self); lay.addLayout(form); lay.addWidget(self.note); lay.addWidget(self.error); lay.addWidget(buttons)
        self.result: Optional[Dict[str, Any]] = None

    def collect(self) -> Dict[str, Any]:
        ch: Dict[str, Any] = {
            "stt_model": self.model.currentData(), "capture_device": self.device.currentData() or "",
            "opacity": self.opacity.value() / 100, "always_on_top": self.on_top.isChecked(),
            "save_history": self.history.isChecked(), "azure_region": self.az_region.text().strip()}
        if self.az_clear.isChecked():
            ch["azure_api_key"] = ""
        elif self.az_key.text().strip():
            ch["azure_api_key"] = self.az_key.text().strip()
        if self.clear_key.isChecked():
            ch["deepl_api_key"] = ""
        elif self.key.text().strip():
            ch["deepl_api_key"] = self.key.text().strip()
        return ch

    def _defaults(self) -> None:
        d = Settings()
        self.model.setCurrentIndex(self.model.findData(d.stt_model)); self.device.setCurrentIndex(0)
        self.opacity.setValue(round(d.opacity * 100)); self.on_top.setChecked(d.always_on_top)
        self.history.setChecked(d.save_history)        # 키는 건드리지 않음

    def _save(self) -> None:
        res = apply_changes(self.sm, self.collect())
        if res["rejected"]:
            self.error.setText("저장하지 못한 항목: " + ", ".join(res["rejected"])); return
        if res["save_error"]:
            self.error.setText("설정 파일에 저장하지 못했습니다 (이번 실행에는 적용됨): " + res["save_error"]); return
        self.result = res
        self.accept()
