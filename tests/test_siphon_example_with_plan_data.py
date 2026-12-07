"""倒虹吸示例纵断面的计量条件，使用独立面板以隔离磁盘工况。"""
import os
from pathlib import Path
import sys

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

from PySide6.QtWidgets import QApplication, QWidget

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app_渠系计算前端.siphon import panel as siphon


class ResultView(QWidget):
    def setHtml(self, *_args):
        pass


@pytest.fixture
def example_panel(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(siphon, "create_web_view", lambda parent=None: ResultView(parent))
    panel = siphon.SiphonPanel(show_case_management=False, disable_autosave_load=True)
    panel._add_example_longitudinal()
    assert panel._longitudinal_is_example and panel.longitudinal_nodes
    panel.edit_Q.setText("5.0")
    panel.edit_v.setText("2.0")
    panel.edit_n.setText("0.014")
    panel.edit_xi_inlet.setText("0.5")
    panel.edit_xi_outlet.setText("1.0")
    panel.edit_v1.setText("1.5")
    panel.edit_v_out.setText("1.5")
    panel.edit_v3.setText("1.5")
    panel.inc_cb.setChecked(False)
    panel._num_pipes_user_confirmed = True
    panel._turn_n_user_confirmed = True
    panel._suppress_result_display = True
    yield panel
    panel.close()
    panel.deleteLater()
    app.processEvents()


def test_example_longitudinal_with_plan_data(example_panel, monkeypatch):
    panel = example_panel
    messages = []
    for level in ("warning", "error"):
        monkeypatch.setattr(siphon.InfoBar, level, lambda title, message, **kw: messages.append(message))
    panel.plan_feature_points = [
        siphon.PlanFeaturePoint(chainage=s, x=s, y=0.0) for s in (0., 50., 100.)
    ]
    panel.plan_total_length = 100.0
    panel._execute_calculation()
    assert panel.calculation_result is not None, messages
    assert panel.calculation_result.total_head_loss > 0


def test_example_longitudinal_without_plan_data(example_panel, monkeypatch):
    errors = []
    monkeypatch.setattr(siphon.InfoBar, "error", lambda title, message, **kw: errors.append(message))
    assert not example_panel.plan_feature_points and not example_panel.plan_segments
    example_panel._execute_calculation()
    assert example_panel.calculation_result is None
    assert any("示例数据" in message for message in errors)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
