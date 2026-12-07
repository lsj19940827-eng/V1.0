"""Dialog harness for exercising the shared profile-source form in isolation."""
from PySide6.QtWidgets import QDialog, QVBoxLayout
from app_渠系计算前端.earthwork.pipe_profile_sources import _ProfileSourceForm


class PipeProfileSourcesDialog(QDialog, _ProfileSourceForm):
    def __init__(self, inputs, parent=None, *, selected=None, terrain=None, initial_action="source"):
        super().__init__(parent)
        self.setWindowTitle("管线纵断面来源")
        self.resize(690, 330)
        self._build_source_form(QVBoxLayout(self), embedded=False)
        self._load_source_context(inputs, selected, terrain, initial_action)

    def _finish_selection(self):
        self.accept()
