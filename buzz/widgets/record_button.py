from typing import Optional

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtWidgets import QPushButton, QSizePolicy, QWidget

from buzz.locale import _
from buzz.widgets.theme import COLORS, svg_icon


class RecordButton(QPushButton):
    def __init__(self, parent: Optional[QWidget]) -> None:
        super().__init__(_("Record"), parent)
        self.setObjectName("liveRecordButton")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(
            QSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        )
        self.set_stopped(record_again=False)

    def _set_recording_property(self, recording: bool) -> None:
        self.setProperty("recording", recording)
        self.style().unpolish(self)
        self.style().polish(self)

    def set_stopped(self, record_again: bool = False):
        self.setText(_("Record again") if record_again else _("Record"))
        icon_size = 16 if record_again else 18
        self.setIcon(
            svg_icon("mic", COLORS["white"], icon_size, disabled_color=COLORS["white"])
        )
        self.setIconSize(QSize(icon_size, icon_size))
        self._set_recording_property(False)
        self.setDefault(True)

    def set_recording(self):
        self.setText(_("Stop"))
        self.setIcon(
            svg_icon("rec-dot-white", None, 14, disabled_color=None)
        )
        self.setIconSize(QSize(14, 14))
        self._set_recording_property(True)
        self.setDefault(False)
