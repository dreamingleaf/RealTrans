"""이력 보기 창 — 날짜 선택, 검색, 내보내기(txt/csv), 전체 삭제."""
from __future__ import annotations

import html

from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QTextBrowser, QVBoxLayout)

from ..ss7_history.store import HistoryStore

ALL = "(전체)"


class HistoryDialog(QDialog):
    def __init__(self, store: HistoryStore, parent=None):
        super().__init__(parent)
        self.store = store
        self.setWindowTitle("번역 이력"); self.resize(640, 520)
        self.day = QComboBox(); self.search = QLineEdit(); self.search.setPlaceholderText("검색 (원문·번역)")
        self.view = QTextBrowser(); self.count = QLabel("")
        self.export_btn = QPushButton("내보내기…"); self.clear_btn = QPushButton("이력 모두 삭제")
        top = QHBoxLayout(); top.addWidget(self.day); top.addWidget(self.search, 1)
        bot = QHBoxLayout(); bot.addWidget(self.count, 1); bot.addWidget(self.export_btn); bot.addWidget(self.clear_btn)
        lay = QVBoxLayout(self); lay.addLayout(top); lay.addWidget(self.view, 1); lay.addLayout(bot)
        self.day.currentIndexChanged.connect(self.refresh); self.search.textChanged.connect(self.refresh)
        self.export_btn.clicked.connect(self._export); self.clear_btn.clicked.connect(self._clear)
        self.entries = []
        self.reload_days()

    def reload_days(self) -> None:
        self.day.blockSignals(True)
        self.day.clear(); self.day.addItem(ALL)
        for d in self.store.list_days():
            self.day.addItem(d)
        self.day.setCurrentIndex(1 if self.day.count() > 1 else 0)     # 가장 최근 날짜
        self.day.blockSignals(False)
        self.refresh()

    def refresh(self) -> None:
        day = None if self.day.currentText() in (ALL, "") else self.day.currentText()
        self.entries = self.store.search(self.search.text(), day)
        if not self.entries:
            self.view.setHtml("<p style='color:#888'>표시할 이력이 없습니다.</p>")
        else:
            rows = "".join(f"<p><span style='color:#888'>{e.time.replace('T', ' ')}</span><br>"
                           f"<b>{html.escape(e.target)}</b><br><span style='color:#666'>{html.escape(e.source)}</span></p>"
                           for e in self.entries)
            self.view.setHtml(rows)
        self.count.setText(f"{len(self.entries)}건")
        self.export_btn.setEnabled(bool(self.entries))

    def _export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "내보내기", "realtrans_history.txt", "텍스트 (*.txt);;CSV (*.csv)")
        if path:
            try:
                self.store.export(self.entries, path)
            except OSError as e:
                QMessageBox.warning(self, "내보내기", f"저장하지 못했습니다: {e}")

    def _clear(self) -> None:
        if QMessageBox.question(self, "이력 삭제", "저장된 번역 이력을 모두 삭제할까요? 되돌릴 수 없습니다.") == QMessageBox.Yes:
            self.store.clear_all(); self.reload_days()
