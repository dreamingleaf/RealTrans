"""화면 모양 확인용(가짜 자막). 마이크·모델 없이 오버레이 창만 띄움:  python -m realtrans.tools.ui_preview"""
import sys
from PySide6.QtWidgets import QApplication
from ..core.messages import Kind, Translation
from ..core.settings import Settings
from ..ss4_pipeline.controller import State
from ..ss5_ui.overlay import OverlayWindow

def demo(win):
    win.post_state(State.RUNNING)
    T = lambda i, k, s, t: Translation(i, k, s, t, "deepl", 0.0)
    win.post_translation(T(0, Kind.FINAL, "This mess will mean that you fund one of the largest buildouts of infrastructure in American history.",
                           "이 난장판으로 인해 여러분은 미국 역사상 가장 큰 인프라 확충 사업 중 하나에 자금을 대게 될 것입니다."))
    win.post_translation(T(1, Kind.FINAL, "Meanwhile, your furnace is getting older.", "한편, 여러분의 보일러는 점점 낡아가고 있습니다."))
    win.post_translation(T(2, Kind.INTERIM, "And all across the country, communities are fighting", "그리고 전국 각지의 지역사회들이 맞서 싸우고 있습니다"))

if __name__ == "__main__":
    app = QApplication(sys.argv)
    w = OverlayWindow(Settings()); w.show(); demo(w)
    sys.exit(app.exec())
