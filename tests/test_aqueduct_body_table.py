import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionViewItem

from app_渠系计算前端.earthwork.aqueduct_body_dialog import AqueductBodyDialog
from tests.test_aqueduct_body_dialog import large_structure


@pytest.fixture
def editor(monkeypatch):
    monkeypatch.setattr("app_渠系计算前端.earthwork.aqueduct_widgets.confirm_aqueduct_change",lambda *_: True)
    app = QApplication.instance() or QApplication([])
    source = large_structure()
    source["station_end"] = 408.
    dialog = AqueductBodyDialog(source)
    windows_font = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/msyh.ttc"
    if windows_font.is_file() and "Microsoft YaHei" not in QFontDatabase.families():
        QFontDatabase.addApplicationFont(str(windows_font))
    if "Microsoft YaHei" in QFontDatabase.families():
        dialog.setFont(QFont("Microsoft YaHei", 9))
    dialog.show()
    app.processEvents()
    yield dialog
    dialog.close()
    app.processEvents()


def assert_table_visible(editor, expected_row):
    table = editor.table
    header = table.horizontalHeader()
    assert table.currentRow() == expected_row
    assert table.verticalScrollBar().isVisible()
    assert table.horizontalScrollBar().maximum() == 0
    header_image = editor.grab().toImage()
    for col in range(table.columnCount()):
        point = header.mapTo(editor, QPoint(header.sectionViewportPosition(col) + 3, 3))
        pixel = header_image.pixelColor(round(point.x()*header_image.devicePixelRatio()),
                                        round(point.y()*header_image.devicePixelRatio()))
        assert pixel.name() == "#f8fafc"

        index = table.model().index(expected_row, col)
        option = QStyleOptionViewItem()
        table.initViewItemOption(option)
        table.itemDelegate().initStyleOption(option, index)
        option.rect = table.visualRect(index)
        assert table.viewport().rect().contains(option.rect)
        text_area = table.style().subElementRect(QStyle.SE_ItemViewItemText, option, table)
        assert option.fontMetrics.elidedText(option.text, table.textElideMode(), text_area.width()) == option.text
        assert table.columnWidth(col) >= table.sizeHintForColumn(col)


def test_span_table_selection_mismatch_and_recovery_at_narrow_widths(editor):
    table = editor.table
    for width in (800, 960, 800):
        editor.resize(width, 620)
        QApplication.processEvents()
        table.scrollToItem(table.item(14, 0))
        QApplication.processEvents()
        QTest.mouseClick(table.viewport(), Qt.LeftButton, pos=table.visualItemRect(table.item(14, 2)).center())
        assert table.item(14, 6).text() == "22.625"
        assert_table_visible(editor, 14)

        editor.spans_edit.setText("15×20")
        editor.refresh()
        QApplication.processEvents()
        assert not editor.apply_button.isEnabled() and table.property("ewStale")
        assert table.rowCount() == 21
        assert_table_visible(editor, 14)

        editor.tail_button.click()
        QApplication.processEvents()
        assert editor.apply_button.isEnabled() and not table.property("ewStale")
        assert_table_visible(editor, 14)
