import datetime as dt
from realtrans.core.messages import Kind, Translation
from realtrans.ss7_history.store import HistoryStore


def T(kind=Kind.FINAL, src="Hello.", tgt="안녕하세요.", failed=False):
    return Translation(0, kind, src, tgt, "deepl", 0.0, failed=failed)


def mk(tmp_path, enabled=True, day=(2026, 11, 18), errs=None):
    t = [dt.datetime(*day, 21, 0, 5, 123)]
    return HistoryStore(tmp_path, lambda: enabled[0] if isinstance(enabled, list) else enabled, lambda: t[0],
                        (errs.append if errs is not None else None)), t


def test_saves_only_successful_finals(tmp_path):
    s, _ = mk(tmp_path)
    assert s.add(T(Kind.INTERIM)) is False and s.add(T(failed=True, tgt="")) is False and s.add(T(tgt=" ")) is False
    assert s.add(T()) is True
    assert s.list_days() == ["2026-11-18"]
    e = s.read_day("2026-11-18")
    assert len(e) == 1 and e[0].target == "안녕하세요." and e[0].clock == "21:00:05"


def test_respects_setting_live(tmp_path):
    flag = [False]
    s, _ = mk(tmp_path, enabled=flag)
    assert s.add(T()) is False
    flag[0] = True
    assert s.add(T()) is True


def test_search_across_days_and_corrupt_line_skipped(tmp_path):
    s, t = mk(tmp_path)
    s.add(T(src="Power plant", tgt="발전소"))
    t[0] = dt.datetime(2026, 11, 19, 9, 0, 0)
    s.add(T(src="Water heater", tgt="온수기"))
    with open(tmp_path / "2026-11-19.jsonl", "a", encoding="utf-8") as f:
        f.write("{깨진 줄\n")
    assert s.list_days() == ["2026-11-19", "2026-11-18"]
    assert [e.target for e in s.search("water")] == ["온수기"]
    assert [e.source for e in s.search("발전")] == ["Power plant"]
    assert len(s.search("", "2026-11-19")) == 1


def test_export_and_clear(tmp_path):
    s, _ = mk(tmp_path / "h")
    s.add(T())
    out = tmp_path / "o.csv"; s.export(s.search(""), out)
    assert out.read_bytes().startswith(b"\xef\xbb\xbf") and "안녕하세요." in out.read_text(encoding="utf-8-sig")
    txt = tmp_path / "o.txt"; s.export(s.search(""), txt)
    assert "Hello." in txt.read_text(encoding="utf-8")
    assert s.clear_all() == 1 and s.list_days() == []


def test_write_failure_reported_once_without_raising(tmp_path):
    blocker = tmp_path / "file"; blocker.write_text("x")
    errs = []
    s, _ = mk(blocker / "sub", errs=errs)            # 폴더를 만들 수 없는 경로
    assert s.add(T()) is False and s.add(T()) is False
    assert len(errs) == 1
