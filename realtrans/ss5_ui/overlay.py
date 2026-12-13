"""OverlayWindow (SS-5) — 영상 위에 떠 있는 자막 창.

- 테두리 없음 + 항상 위(설정) + 반투명 배경(설정). 아무 곳이나 잡고 끌어 옮기고, 오른쪽 아래 모서리로 크기 조절.
- 시작/정지 버튼, 상태 표시줄, 자막(번역문 크게 + 원문 작게). 중간 결과는 흐리게.
- 작업 스레드의 결과는 Qt 신호로 화면 스레드에 넘겨 받는다.
"""
from __future__ import annotations

import html
import time
from typing import Callable, Optional

from PySide6.QtCore import QObject, QPoint, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QPushButton, QSizeGrip, QTextBrowser, QVBoxLayout, QWidget)

from ..core.messages import Level, StatusEvent
from ..core.settings import Settings
from ..ss4_pipeline.controller import State
from .subtitle_model import SubtitleModel

FONT = "'Malgun Gothic','Segoe UI','Noto Sans CJK KR','Apple SD Gothic Neo',sans-serif"
DOT = {State.STOPPED: "#6b7280", State.STARTING: "#f59e0b", State.RUNNING: "#22c55e", State.STOPPING: "#f59e0b"}
CLEAR_CODES = ("model_ready", "capture_started", "engine_switch", "engine_recovered")
SHOW_INFO = ("settings_saved",)
NOTICE_SECONDS = 12.0          # 경고·안내는 이 시간이 지나면 사라짐 (오류는 다음 시작·복구 때까지 유지)
STATE_TEXT = {State.STOPPED: "정지됨", State.STARTING: "준비 중…", State.RUNNING: "듣는 중", State.STOPPING: "멈추는 중…"}


class SubtitleView(QTextBrowser):
    """자막 표시 영역. 창 크기만큼 보이고, 내용이 적으면 아래쪽에 붙이며, 마우스 휠로 이전 자막을 볼 수 있다."""

    def __init__(self):
        super().__init__()
        self.setFrameShape(QTextBrowser.NoFrame)
        self.setStyleSheet("QTextBrowser{background:transparent;border:none;}")
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)    # 끌어서 창 이동은 바깥 창이 처리
        self.follow = True                                          # 새 자막을 따라 맨 아래로

    def set_content(self, html_text: str) -> None:
        self.setHtml(html_text)
        self._relayout()

    def _relayout(self) -> None:
        if getattr(self, "_busy", False):
            return
        self._busy = True
        try:
            doc = self.document()
            root = doc.rootFrame(); ff = root.frameFormat()
            ff.setTopMargin(0); root.setFrameFormat(ff)
            doc.setTextWidth(max(10, self.viewport().width()))
            top = max(0, int(self.viewport().height() - doc.size().height()) - 2)   # 내용이 적으면 아래쪽에 붙임
            ff.setTopMargin(top); root.setFrameFormat(ff)
            if self.follow:
                bar = self.verticalScrollBar(); bar.setValue(bar.maximum())
        finally:
            self._busy = False

    def scroll_by(self, delta: int) -> None:
        bar = self.verticalScrollBar()
        bar.setValue(bar.value() - delta)
        self.follow = bar.value() >= bar.maximum() - 2

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        self._relayout()


class Bridge(QObject):
    translation = Signal(object)
    status = Signal(object)
    state = Signal(object)


class OverlayWindow(QWidget):
    def __init__(self, settings: Settings, model: Optional[SubtitleModel] = None,
                 on_start: Callable[[], None] = lambda: None, on_stop: Callable[[], None] = lambda: None,
                 on_close: Callable[[], None] = lambda: None,
                 on_settings: Optional[Callable[[], None]] = None,
                 on_history: Optional[Callable[[], None]] = None):
        super().__init__()
        self.settings = settings
        self.model = model or SubtitleModel()
        self._on_start, self._on_stop, self._on_close = on_start, on_stop, on_close
        self._on_settings = on_settings
        self._on_history = on_history
        self.state = State.STOPPED
        self._last_status: Optional[StatusEvent] = None
        self._status_at = 0.0
        self._drag: Optional[QPoint] = None
        self.bridge = Bridge()
        self.bridge.translation.connect(self._on_translation)
        self.bridge.status.connect(self._on_status)
        self.bridge.state.connect(self._on_state)

        flags = Qt.FramelessWindowHint
        if settings.always_on_top:
            flags |= Qt.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowTitle("RealTrans")
        self.resize(760, 250)
        self.setMinimumSize(360, 130)

        self.dot = QLabel("●"); self.dot.setStyleSheet("color:#6b7280;font-size:13px;")
        self.status = QLabel(STATE_TEXT[State.STOPPED])
        self.status.setStyleSheet(f"color:#c7cbd4;font:12px {FONT};")
        self.btn = QPushButton("시작"); self.btn.setCursor(Qt.PointingHandCursor); self.btn.clicked.connect(self._toggle)
        self.btn.setStyleSheet(self._btn_css("#2563eb", "#1d4ed8"))
        self.close_btn = QPushButton("✕"); self.close_btn.setCursor(Qt.PointingHandCursor)
        self.close_btn.clicked.connect(self._close_clicked)
        self.close_btn.setStyleSheet("QPushButton{color:#9aa0aa;background:transparent;border:none;font-size:14px;padding:2px 6px;}"
                                     "QPushButton:hover{color:#fff;}")
        self.gear = QPushButton("⚙"); self.gear.setCursor(Qt.PointingHandCursor); self.gear.setToolTip("설정")
        self.gear.clicked.connect(lambda: self._on_settings and self._on_settings())
        self.gear.setStyleSheet(self.close_btn.styleSheet())
        self.hist = QPushButton("🕘"); self.hist.setCursor(Qt.PointingHandCursor); self.hist.setToolTip("번역 이력")
        self.hist.clicked.connect(lambda: self._on_history and self._on_history())
        self.hist.setStyleSheet(self.close_btn.styleSheet())
        top = QHBoxLayout(); top.setSpacing(6)
        for w in (self.dot, self.status):
            top.addWidget(w)
        top.addStretch(1); top.addWidget(self.btn); top.addWidget(self.hist); top.addWidget(self.gear); top.addWidget(self.close_btn)

        self.body = SubtitleView()
        self.grip = QSizeGrip(self)
        lay = QVBoxLayout(self); lay.setContentsMargins(16, 10, 10, 8); lay.setSpacing(6)
        lay.addLayout(top); lay.addWidget(self.body, 1)

        self.timer = QTimer(self); self.timer.setInterval(500); self.timer.timeout.connect(self._tick)
        self.timer.start()
        self._render()

    # ---- 스레드 안전 진입점 (작업 스레드에서 호출해도 됨) ----
    def post_translation(self, tr) -> None: self.bridge.translation.emit(tr)
    def post_status(self, ev) -> None: self.bridge.status.emit(ev)
    def post_state(self, st) -> None: self.bridge.state.emit(st)

    # ---- 화면 갱신 ----
    @staticmethod
    def _btn_css(bg: str, hover: str) -> str:
        return (f"QPushButton{{color:#fff;background:{bg};border:none;border-radius:6px;padding:5px 16px;font:bold 12px {FONT};}}"
                f"QPushButton:hover{{background:{hover};}}QPushButton:disabled{{background:#4b5563;color:#9ca3af;}}")

    def _render(self) -> None:
        parts = []
        for l in self.model.lines():
            if l.failed:
                parts.append(f"<div style='margin-top:6px;'><span style='color:#fbbf24;font:13px {FONT};'>⚠ 번역하지 못했습니다</span><br>"
                             f"<span style='color:#cbd5e1;font:14px {FONT};'>{html.escape(l.source)}</span></div>")
            elif l.final:
                parts.append(f"<div style='margin-top:8px;'><span style='color:#ffffff;font:bold 20px {FONT};'>{html.escape(l.target)}</span><br>"
                             f"<span style='color:#8b93a1;font:12px {FONT};'>{html.escape(l.source)}</span></div>")
            else:
                big = (f"<span style='color:#c9d3ea;font:bold 20px {FONT};'>{html.escape(l.target)}</span><br>" if l.target else "")
                parts.append(f"<div style='margin-top:8px;'>{big}"
                             f"<span style='color:#6f7887;font:italic 12px {FONT};'>{html.escape(l.source)}</span></div>")
        if not parts:
            hint = {State.STOPPED: "‘시작’을 누르고 영어 영상을 재생하세요.", State.STARTING: "음성 인식 준비 중입니다…",
                    State.RUNNING: "말소리를 기다리는 중…", State.STOPPING: ""}[self.state]
            parts.append(f"<span style='color:#6f7887;font:13px {FONT};'>{hint}</span>")
        self.body.set_content("".join(parts))

    def _refresh_status(self) -> None:
        ev = self._last_status
        text, color, tip = STATE_TEXT[self.state], DOT[self.state], ""
        if ev:
            text, tip = ev.message, ev.detail or ""
            color = {Level.ERROR: "#ef4444", Level.WARNING: "#f59e0b"}.get(ev.level, "#22c55e")
        self.status.setText(text if len(text) <= 58 else text[:57] + "…")
        self.status.setToolTip(tip or text)
        self.dot.setStyleSheet(f"color:{color};font-size:13px;")

    def _set_notice(self, ev: Optional[StatusEvent]) -> None:
        self._last_status = ev
        self._status_at = time.monotonic()

    def _on_status(self, ev: StatusEvent) -> None:
        if ev.code in CLEAR_CODES:                      # 문제가 해소됐다는 알림
            self._set_notice(None)
        elif ev.code == "model_loading":
            self._set_notice(ev)
        elif ev.level != Level.INFO or ev.code in SHOW_INFO:
            self._set_notice(ev)
        self._refresh_status()

    def _on_translation(self, tr) -> None:
        self.model.update(tr); self._render()

    def _on_state(self, st: State) -> None:
        self.state = st
        if st == State.STARTING:
            self._set_notice(None)
        self.btn.setEnabled(st in (State.STOPPED, State.RUNNING))
        if st == State.RUNNING:
            self.btn.setText("정지"); self.btn.setStyleSheet(self._btn_css("#dc2626", "#b91c1c"))
        elif st == State.STOPPED:
            self.btn.setText("시작"); self.btn.setStyleSheet(self._btn_css("#2563eb", "#1d4ed8"))
        elif st == State.STARTING:
            self.btn.setText("준비 중"); 
        self._refresh_status(); self._render()

    def apply_settings(self, settings: Settings) -> None:
        """설정 창에서 저장한 뒤 바로 적용되는 항목(투명도·항상 위)."""
        self.settings = settings
        if bool(self.windowFlags() & Qt.WindowStaysOnTopHint) != settings.always_on_top:
            self.setWindowFlag(Qt.WindowStaysOnTopHint, settings.always_on_top)
            self.show()
        self.update()

    def _tick(self) -> None:
        ev = self._last_status
        if ev and ev.level != Level.ERROR and ev.code != "model_loading" \
                and time.monotonic() - self._status_at > NOTICE_SECONDS:
            self._set_notice(None); self._refresh_status()
        if self.model.expire():
            self._render()

    def _toggle(self) -> None:
        (self._on_stop if self.state == State.RUNNING else self._on_start)()

    def _close_clicked(self) -> None:
        self._on_close(); self.close()

    def wheelEvent(self, ev) -> None:
        self.body.scroll_by(ev.angleDelta().y())

    def resizeEvent(self, ev) -> None:
        self.grip.move(self.width() - self.grip.width() - 2, self.height() - self.grip.height() - 2)
        super().resizeEvent(ev)

    # ---- 그리기·끌기 ----
    def paintEvent(self, _ev) -> None:
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(QColor(17, 19, 26, int(255 * self.settings.opacity))); p.setPen(Qt.NoPen)
        p.drawRoundedRect(self.rect(), 12, 12)

    def mousePressEvent(self, ev) -> None:
        if ev.button() == Qt.LeftButton:
            self._drag = ev.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, ev) -> None:
        if self._drag is not None and ev.buttons() & Qt.LeftButton:
            self.move(ev.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, _ev) -> None:
        self._drag = None
