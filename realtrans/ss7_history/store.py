"""HistoryStore (SS-7) — 확정된 번역을 날짜별 파일에 쌓는다 (FR-7.x).

- 저장 위치: %APPDATA%\RealTrans\history\YYYY-MM-DD.jsonl (한 줄에 한 문장, 사람이 열어도 읽힘)
- 확정(final)이고 번역에 성공한 것만 저장. 저장 여부는 설정(save_history)을 매번 확인한다.
- 저장이 실패해도 번역 화면에는 영향 없음 (오류는 한 번만 알림).
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional

from ..core.messages import Kind, Translation


@dataclass(frozen=True)
class Entry:
    time: str      # ISO, 초 단위
    source: str
    target: str
    engine: str

    @property
    def date(self) -> str:
        return self.time[:10]

    @property
    def clock(self) -> str:
        return self.time[11:19]


def default_history_dir() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home() / ".config")
    return Path(base) / "RealTrans" / "history"


class HistoryStore:
    def __init__(self, directory: Optional[Path] = None, enabled: Callable[[], bool] = lambda: True,
                 now: Callable[[], dt.datetime] = dt.datetime.now, on_error: Optional[Callable[[str], None]] = None):
        self.dir = Path(directory) if directory else default_history_dir()
        self.enabled, self.now, self.on_error = enabled, now, on_error or (lambda m: None)
        self._lock = threading.Lock()
        self._error_reported = False

    # ---- 쓰기 ----
    def add(self, tr: Translation) -> bool:
        if tr.kind != Kind.FINAL or tr.failed or not tr.source.strip() or not tr.target.strip():
            return False
        if not self.enabled():
            return False
        t = self.now().replace(microsecond=0)
        line = json.dumps({"t": t.isoformat(), "src": tr.source, "tgt": tr.target, "eng": tr.engine}, ensure_ascii=False)
        try:
            with self._lock:
                self.dir.mkdir(parents=True, exist_ok=True)
                with open(self.dir / f"{t.date().isoformat()}.jsonl", "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            self._error_reported = False
            return True
        except OSError as e:
            if not self._error_reported:
                self._error_reported = True
                self.on_error(f"이력을 저장하지 못했습니다: {e}")
            return False

    # ---- 읽기 ----
    def list_days(self) -> List[str]:
        """이력이 있는 날짜 (최신순)."""
        if not self.dir.exists():
            return []
        return sorted((p.stem for p in self.dir.glob("*.jsonl")), reverse=True)

    def read_day(self, day: str) -> List[Entry]:
        path = self.dir / f"{day}.jsonl"
        out: List[Entry] = []
        try:
            with open(path, encoding="utf-8") as f:
                for raw in f:
                    try:
                        d = json.loads(raw)
                        out.append(Entry(str(d["t"]), str(d["src"]), str(d["tgt"]), str(d.get("eng", ""))))
                    except (ValueError, KeyError, TypeError):
                        continue                       # 깨진 줄은 건너뜀
        except FileNotFoundError:
            pass
        return out

    def search(self, query: str, day: Optional[str] = None) -> List[Entry]:
        q = query.strip().lower()
        days = [day] if day else self.list_days()
        res: List[Entry] = []
        for d in days:
            for e in self.read_day(d):
                if not q or q in e.source.lower() or q in e.target.lower():
                    res.append(e)
        return res

    # ---- 내보내기·삭제 ----
    @staticmethod
    def export(entries: List[Entry], path: Path) -> None:
        path = Path(path)
        if path.suffix.lower() == ".csv":
            with open(path, "w", encoding="utf-8-sig", newline="") as f:    # 엑셀에서 한글이 깨지지 않게 BOM
                w = csv.writer(f); w.writerow(["시각", "원문", "번역", "엔진"])
                for e in entries:
                    w.writerow([e.time, e.source, e.target, e.engine])
        else:
            with open(path, "w", encoding="utf-8") as f:
                for e in entries:
                    f.write(f"[{e.time.replace('T', ' ')}]\n{e.target}\n{e.source}\n\n")

    def clear_all(self) -> int:
        n = 0
        with self._lock:
            for p in self.dir.glob("*.jsonl"):
                try:
                    p.unlink(); n += 1
                except OSError:
                    pass
        return n
