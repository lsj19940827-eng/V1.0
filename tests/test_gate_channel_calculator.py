import pytest

from PySide6.QtWidgets import QApplication

from app_渠系计算前端.earthwork.channel_size_calculator import RectangularChannelCalculator
from calc_渠系计算算法内核.明渠设计 import quick_calculate_rectangular


@pytest.mark.parametrize(("increase", "flow_increased"), [("", 2.5), ("35", 2.7)])
def test_adopts_rectangular_channel_width_and_wall_height(increase, flow_increased):
    app = QApplication.instance() or QApplication([])
    calculator = RectangularChannelCalculator()
    received = []
    calculator.dimensions_applied.connect(lambda width, height: received.append((width, height)))
    calculator.set_flow(2.)
    calculator.fields["increase_percent"].setText(increase)
    assert not calculator.apply_button.isEnabled()

    calculator.calculate_button.click()
    assert f"{flow_increased:.3f}" in calculator.result_label.text()
    calculator.apply_button.click()

    result = quick_calculate_rectangular(2., .014, 3000., .1, 100.,
        manual_increase_percent=float(increase) if increase else None)
    assert received == [(result["b_design"], result["h_prime"])]
    assert received[0][1] == pytest.approx(result["h_increased"] + result["Fb"])
    calculator.fields["flow"].setText("3")
    saved = calculator.values()
    calculator.set_values(saved)
    calculator.set_flow(4.)
    assert calculator.fields["flow"].text() == "3"
    assert not calculator.apply_button.isEnabled()
    calculator.close()
    app.processEvents()


def test_project_prefills_calculate_a_suggestion_and_keep_manual_overrides():
    app = QApplication.instance() or QApplication([])
    calculator = RectangularChannelCalculator()
    source = {"flow": 2., "roughness": .016, "slope_inverse": 2500., "increase_percent": 30.}
    calculator.set_values({}, defaults=source)
    result = quick_calculate_rectangular(2., .016, 2500., .1, 100., manual_increase_percent=30.)
    assert calculator.suggest_dimensions() == (result["b_design"], result["h_prime"])
    assert calculator.values() == {}

    calculator.fields["increase_percent"].setText("0")
    saved = calculator.values()
    calculator.set_values(saved, defaults={**source, "flow": 3.})
    assert calculator.fields["flow"].text() == "3.0"
    assert calculator.fields["increase_percent"].text() == "0"
    calculator.close()
    app.processEvents()
