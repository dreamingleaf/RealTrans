import queue, threading, time
from realtrans.core.messages import Kind, Translation, StatusEvent
from realtrans.core.settings import Settings
from realtrans.ss4_pipeline.controller import PipelineController, State
from realtrans.ss5_ui.subtitle_model import SubtitleModel


def T(i, kind, src, tgt="", stale=False, failed=False):
    return Translation(i, kind, src, tgt, "deepl", 0.0, failed=failed, stale=stale)


def test_model_interim_overwrites_and_final_confirms():
    m = SubtitleModel(clock=lambda: 0.0)
    m.update(T(0, Kind.INTERIM, "Hel", "헬"))
    m.update(T(0, Kind.INTERIM, "Hello", "안녕", ))
    assert [(l.source, l.final) for l in m.lines()] == [("Hello", False)]
    m.update(T(0, Kind.FINAL, "Hello.", "안녕하세요."))
    assert [(l.target, l.final) for l in m.lines()] == [("안녕하세요.", True)]


def test_model_empty_stale_keeps_previous_target_or_source_only():
    m = SubtitleModel(clock=lambda: 0.0)
    m.update(T(1, Kind.INTERIM, "This", "", stale=True))
    assert m.lines()[0].target == "" and m.lines()[0].source == "This"
    m.update(T(1, Kind.INTERIM, "This mess", "이 난장판"))
    m.update(T(1, Kind.INTERIM, "This mess will", "", stale=True))
    assert m.lines()[0].target == "이 난장판"


def test_model_late_interim_after_final_ignored_and_trim_and_expire():
    t = [0.0]
    m = SubtitleModel(max_finals=2, ttl=10, clock=lambda: t[0])
    m.update(T(0, Kind.FINAL, "a.", "ㄱ"))
    m.update(T(0, Kind.INTERIM, "a", "ㄱ"))
    assert len(m.lines()) == 1
    m.update(T(1, Kind.FINAL, "b.", "ㄴ")); m.update(T(2, Kind.FINAL, "c.", "ㄷ"))
    assert [l.utt_id for l in m.lines()] == [1, 2]
    t[0] = 11.0
    assert m.expire() and m.lines() == []


class FakeStt:
    def __init__(self, model, fail=False):
        self.model_name, self.failed = model, fail
        self.ready = threading.Event(); self.started = self.stopped = False
    def start(self): self.started = True; self.ready.set()
    def stop(self): self.stopped = True

class FakeTrans:
    def __init__(self, in_q, out_q): self.in_q, self.out_q, self.stopped = in_q, out_q, False
    def start(self): pass
    def stop(self): self.stopped = True

class FakeCap:
    def __init__(self): self.started = self.stopped = False
    def start(self): self.started = True
    def stop(self): self.stopped = True

class FakeParts:
    def __init__(self, fail=False): self.fail, self.stts, self.caps, self.trans = fail, [], [], []
    def make_stt(self, model, on_status, in_q, out_q):
        s = FakeStt(model, self.fail); self.stts.append(s); return s
    def make_translator(self, key, on_status, in_q, out_q):
        t = FakeTrans(in_q, out_q); self.trans.append(t); self._out = out_q; return t
    def make_capturer(self, q, on_status, device):
        c = FakeCap(); self.caps.append(c); return c


def wait(cond, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond(): return True
        time.sleep(0.01)
    return False


def make(parts, settings=None):
    s = settings or Settings()
    got, states, stat = [], [], []
    c = PipelineController(lambda: s, got.append, stat.append, states.append, parts)
    return c, got, states, stat, s


def test_controller_start_stop_restart_reuses_workers():
    p = FakeParts(); c, got, states, stat, s = make(p)
    c.start(); assert wait(lambda: c.state == State.RUNNING)
    p._out.put("x"); assert wait(lambda: got == ["x"])
    c.stop(); assert wait(lambda: c.state == State.STOPPED)
    assert p.caps[0].stopped
    c.start(); assert wait(lambda: c.state == State.RUNNING)
    assert len(p.stts) == 1 and len(p.caps) == 2           # 모델은 다시 올리지 않음
    c.shutdown(); assert p.stts[0].stopped and p.trans[0].stopped


def test_controller_rebuilds_when_model_changes():
    p = FakeParts(); c, _, _, _, s = make(p)
    c.start(); assert wait(lambda: c.state == State.RUNNING)
    c.stop(); assert wait(lambda: c.state == State.STOPPED)
    s.stt_model = "base"
    c.start(); assert wait(lambda: c.state == State.RUNNING)
    assert len(p.stts) == 2 and p.stts[0].stopped and p.stts[1].model_name == "base"
    c.shutdown()


def test_controller_model_failure_returns_to_stopped_with_error():
    p = FakeParts(fail=True); c, _, states, stat, _ = make(p)
    c.start(); assert wait(lambda: c.state == State.STOPPED and any(e.code == "start_failed" for e in stat))
    assert State.RUNNING not in states
    c.shutdown()


def test_apply_changes_saves_validates_and_flags_restart(tmp_path):
    from realtrans.core.settings import SettingsManager
    from realtrans.ss5_ui.settings_dialog import apply_changes
    sm = SettingsManager(tmp_path / "c.json"); sm.load()
    r = apply_changes(sm, {"opacity": 0.5, "always_on_top": False})
    assert r["rejected"] == {} and not r["restart_needed"] and r["save_error"] is None
    r = apply_changes(sm, {"stt_model": "base", "opacity": 5.0})
    assert "opacity" in r["rejected"] and r["restart_needed"]
    sm2 = SettingsManager(tmp_path / "c.json"); sm2.load()
    assert sm2.settings.stt_model == "base" and sm2.settings.opacity == 0.5 and sm2.settings.always_on_top is False


def test_settings_dialog_collect_key_rules(tmp_path):
    import os; os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from realtrans.core.settings import SettingsManager
    from realtrans.ss5_ui.settings_dialog import SettingsDialog
    app = QApplication.instance() or QApplication([])
    sm = SettingsManager(tmp_path / "c.json"); sm.load(); sm.update(deepl_api_key="abc:fx", capture_device="Gone")
    d = SettingsDialog(sm, device_lister=lambda: ["Spk A"])
    assert "deepl_api_key" not in d.collect()                 # 비워 두면 기존 키 유지
    assert d.collect()["capture_device"] == "Gone"            # 안 보이는 장치 값도 유지
    d.key.setText(" new:fx "); assert d.collect()["deepl_api_key"] == "new:fx"
    d.clear_key.setChecked(True); assert d.collect()["deepl_api_key"] == ""


def test_controller_device_lost_returns_to_stopped():
    p = FakeParts(); c, _, states, stat, _ = make(p)
    c.start(); assert wait(lambda: c.state == State.RUNNING)
    c._capture_status(StatusEvent("SS-1", __import__("realtrans.core.messages", fromlist=["Level"]).Level.ERROR,
                                  "device_lost", "끊김"))
    assert wait(lambda: c.state == State.STOPPED) and p.caps[0].stopped
    assert any(e.code == "device_lost" for e in stat)
    c.shutdown()


def test_router_friendly_messages_and_recovery_notice():
    from realtrans.ss3_translate.engines import TranslationError
    from realtrans.ss3_translate.router import TranslationRouter, friendly_failure
    assert "키가 올바르지" in friendly_failure("deepl", TranslationError("AuthorizationException: x", True), True)
    assert "한도" in friendly_failure("deepl", TranslationError("QuotaExceededException", True), True)
    assert "불안정" in friendly_failure("azure", TranslationError("HTTP 500"), False)
    events = []
    class Flaky:
        name = "deepl"; n = 0
        def translate_many(self, texts): 
            Flaky.n += 1
            if Flaky.n == 1: raise TranslationError("ConnectionError")
            return [f"<{t}>" for t in texts]
    t = [0.0]
    r = TranslationRouter([Flaky()], events.append, cooldown_sec=1, clock=lambda: t[0])
    try: r.translate_many(["a"])
    except Exception: pass
    t[0] = 5.0
    assert r.translate_many(["a"])[0] == ["<a>"]
    assert [e.code for e in events] == ["engine_failed", "all_engines_failed", "engine_recovered"]


def test_overlay_notice_expires_and_errors_persist():
    import os; os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from realtrans.core.messages import Level
    from realtrans.core.settings import Settings
    from realtrans.ss5_ui import overlay as ov
    app = QApplication.instance() or QApplication([])
    w = ov.OverlayWindow(Settings())
    w._on_status(StatusEvent("SS-3", Level.WARNING, "engine_failed", "경고"))
    w._on_status(StatusEvent("SS-1", Level.ERROR, "device_lost", "끊김"))     # 오류가 경고를 덮어씀
    w._status_at -= 100; w._tick()
    assert w.status.text() == "끊김"                                          # 오류는 유지
    w._on_status(StatusEvent("SS-3", Level.INFO, "engine_recovered", "복구"))
    assert w.status.text() == "정지됨"
    w._on_status(StatusEvent("SS-3", Level.WARNING, "engine_failed", "경고"))
    w._status_at -= 100; w._tick()
    assert w.status.text() == "정지됨"                                        # 경고는 사라짐


def test_runtime_selftest_never_raises_and_setup_replaces_none_streams(tmp_path, monkeypatch):
    import sys
    from realtrans.core import runtime
    monkeypatch.setenv("APPDATA", str(tmp_path))
    lines = runtime.selftest()
    assert lines[0].startswith("Python") and any("설정/로그 폴더" in l for l in lines)
    assert all(l.startswith(("OK", "FAIL", "Python", "설정/로그")) for l in lines)
    monkeypatch.setattr(sys, "stdout", None); monkeypatch.setattr(sys, "stderr", None)
    runtime.setup_runtime()
    assert sys.stdout is not None and sys.stderr is not None
    print("출력해도 죽지 않음")
    assert (tmp_path / "RealTrans" / "realtrans.log").exists()


def test_add_nvidia_dll_dirs_includes_meipass_on_windows(tmp_path, monkeypatch):
    import sys
    from realtrans.ss2_stt import model_loader as ml
    (tmp_path / "nvidia" / "cublas" / "bin").mkdir(parents=True)
    monkeypatch.setattr(sys, "platform", "win32"); monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    added = []
    monkeypatch.setattr(ml.os, "add_dll_directory", lambda d: added.append(d), raising=False)
    got = ml.add_nvidia_dll_dirs()
    assert any(g.endswith("bin") for g in got) and added
