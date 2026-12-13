"""RealTrans 실행 진입점:  python -m realtrans"""
import sys

from .core.settings import SettingsManager


def main() -> int:
    from .core.runtime import selftest, setup_runtime, show_message
    log = setup_runtime()
    if "--selftest" in sys.argv:
        lines = selftest()
        for l in lines:
            log.info("selftest %s", l)
        show_message("RealTrans 점검 결과", "\n".join(lines))
        return 0 if not any(l.startswith("FAIL") for l in lines) else 1
    try:
        return _run(log)
    except Exception:
        log.exception("시작 중 치명적 오류")
        show_message("RealTrans", "프로그램을 시작하지 못했습니다.\n자세한 내용은 로그 파일을 확인하세요:\n"
                     "%APPDATA%\\RealTrans\\realtrans.log")
        return 1


def _run(log) -> int:
    from PySide6.QtWidgets import QApplication
    from .ss4_pipeline.controller import PipelineController
    from .ss5_ui.overlay import OverlayWindow

    sm = SettingsManager()
    settings = sm.load()
    app = QApplication(sys.argv)
    from .core.messages import Level, StatusEvent
    from .ss7_history.store import HistoryStore
    holder = {}
    store = HistoryStore(enabled=lambda: sm.settings.save_history,
                         on_error=lambda m: holder["w"].post_status(StatusEvent("SS-7", Level.WARNING, "history_error", m)))

    def on_translation(t) -> None:
        store.add(t)
        holder["w"].post_translation(t)

    def on_status(e) -> None:
        log.log({"info": 20, "warning": 30, "error": 40}.get(e.level.value, 20), "[%s] %s: %s %s",
                e.source, e.code, e.message, e.detail or "")
        holder["w"].post_status(e)

    ctrl = PipelineController(
        lambda: sm.settings,
        on_translation=on_translation,
        on_status=on_status,
        on_state=lambda s: holder["w"].post_state(s))
    def open_settings() -> None:
        from .ss5_ui.settings_dialog import SettingsDialog
        dlg = SettingsDialog(sm, win)
        if dlg.exec() and dlg.result:
            win.apply_settings(sm.settings)
            if dlg.result["restart_needed"]:
                from .core.messages import Level, StatusEvent
                note = "변경은 정지 후 다시 ‘시작’하면 적용됩니다" if ctrl.state.value != "stopped" else "설정 저장됨"
                win.post_status(StatusEvent("SS-6", Level.WARNING if ctrl.state.value != "stopped" else Level.INFO, "settings_saved", note))

    def open_history() -> None:
        from .ss5_ui.history_dialog import HistoryDialog
        HistoryDialog(store, win).exec()

    win = OverlayWindow(settings, on_start=ctrl.start, on_stop=ctrl.stop, on_close=lambda: None,
                        on_settings=open_settings, on_history=open_history)
    holder["w"] = win
    app.aboutToQuit.connect(ctrl.shutdown)
    win.show()
    if sm.load_problems:
        from .core.messages import Level, StatusEvent
        win.post_status(StatusEvent("SS-6", Level.WARNING, "settings", sm.load_problems[0]))
    if not settings.deepl_api_key and not settings.azure_api_key:
        from .core.messages import Level, StatusEvent
        win.post_status(StatusEvent("SS-6", Level.WARNING, "no_key", "번역 키가 없습니다 — ⚙ 설정에서 DeepL 키를 입력하세요"))
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
