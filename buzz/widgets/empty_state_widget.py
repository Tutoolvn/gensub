from typing import Optional

from PyQt6.QtCore import QEvent, Qt, pyqtSignal
from PyQt6.QtGui import QFont, QPixmap, QColor
from PyQt6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QFrame,
    QScrollArea,
)

from buzz.assets import get_path
from buzz.locale import _
from buzz.widgets.icon import (
    ADD_ICON_PATH,
    RECORD_ICON_PATH,
    Icon,
)


class PrimaryButtonIcon(Icon):
    """Icon that always renders white so it stays legible on primary colored buttons."""
    def get_color(self) -> QColor:
        return QColor("#FFFFFF")


class EmptyStateWidget(QWidget):
    new_transcription_clicked = pyqtSignal()
    record_clicked = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setAcceptDrops(True)

        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        scroll_area = QScrollArea(self)
        scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        scroll_area.setWidgetResizable(True)
        scroll_area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        outer_layout.addWidget(scroll_area)

        content = QWidget()
        main_layout = QVBoxLayout(content)
        main_layout.setContentsMargins(40, 40, 40, 40)
        main_layout.addStretch(1)

        # Container card for centered content
        container = QWidget(content)
        container.setObjectName("empty_state_container")
        container_layout = QVBoxLayout(container)
        container_layout.setSpacing(16)

        # App icon / illustration
        icon_label = QLabel(container)
        icon_size = round(72 * self.devicePixelRatioF())
        icon_pixmap = QPixmap(get_path("assets/buzz-icon-1024.png")).scaled(
            icon_size, icon_size,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        icon_pixmap.setDevicePixelRatio(self.devicePixelRatioF())
        icon_label.setPixmap(icon_pixmap)
        icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        container_layout.addWidget(icon_label)

        # Title
        self.title_label = QLabel(_("Transcribe audio and video easily"), container)
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_label.setWordWrap(True)
        self.title_label.setStyleSheet("color: palette(window-text); margin-top: 8px;")
        container_layout.addWidget(self.title_label)

        # Hint text for drag & drop
        self.hint_label = QLabel(
            _("Drag and drop audio or video files here to get started"), container
        )
        self.hint_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hint_label.setWordWrap(True)
        self.hint_label.setStyleSheet("color: palette(window-text); margin-bottom: 12px;")
        container_layout.addWidget(self.hint_label)

        # Buttons row
        buttons_layout = QHBoxLayout()
        buttons_layout.setSpacing(16)
        buttons_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        # Primary button: Chép lời tệp
        self.new_transcription_button = QPushButton(
            PrimaryButtonIcon(ADD_ICON_PATH, self),
            _("New File Transcription"),
            container,
        )
        self.new_transcription_button.setObjectName("empty_new_transcription_button")
        self.new_transcription_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.new_transcription_button.setMinimumWidth(180)
        self.new_transcription_button.setStyleSheet("""
            QPushButton#empty_new_transcription_button {
                background-color: #2563eb;
                color: #ffffff;
                border: 1px solid #1d4ed8;
                border-radius: 8px;
                padding: 8px 20px;
            }
            QPushButton#empty_new_transcription_button:hover {
                background-color: #1d4ed8;
            }
            QPushButton#empty_new_transcription_button:pressed {
                background-color: #1e40af;
            }
            QPushButton#empty_new_transcription_button:focus {
                border: 2px solid palette(window-text);
                padding: 7px 19px;
            }
        """)
        self.new_transcription_button.clicked.connect(self.new_transcription_clicked)
        buttons_layout.addWidget(self.new_transcription_button)

        # Secondary button: Ghi âm
        self.record_button = QPushButton(
            Icon(RECORD_ICON_PATH, self),
            _("Record"),
            container,
        )
        self.record_button.setObjectName("empty_record_button")
        self.record_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.record_button.setMinimumWidth(180)
        self.record_button.setStyleSheet("""
            QPushButton#empty_record_button {
                background-color: palette(button);
                color: palette(button-text);
                border: 1px solid palette(mid);
                border-radius: 8px;
                padding: 8px 20px;
            }
            QPushButton#empty_record_button:hover {
                background-color: palette(midlight);
                border-color: palette(dark);
            }
            QPushButton#empty_record_button:pressed {
                background-color: palette(mid);
            }
            QPushButton#empty_record_button:focus {
                border: 2px solid palette(window-text);
                padding: 7px 19px;
            }
        """)
        self.record_button.clicked.connect(self.record_clicked)
        buttons_layout.addWidget(self.record_button)

        container_layout.addLayout(buttons_layout)
        main_layout.addWidget(container)
        main_layout.addStretch(1)
        self._update_text_fonts()
        scroll_area.setWidget(content)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange:
            self._update_text_fonts()

    def _update_text_fonts(self):
        base_font = self.font()
        base_size = base_font.pointSize()
        widgets_and_offsets = (
            (self.title_label, 5, True),
            (self.hint_label, 1, False),
            (self.new_transcription_button, 1, True),
            (self.record_button, 1, True),
        )
        for widget, offset, bold in widgets_and_offsets:
            font = QFont(base_font)
            if base_size > 0:
                font.setPointSize(base_size + offset)
            else:
                font.setPixelSize(base_font.pixelSize() + offset)
            if bold:
                font.setBold(True)
            widget.setFont(font)
        for button in (self.new_transcription_button, self.record_button):
            button.setMinimumHeight(max(44, button.sizeHint().height()))

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dropEvent(self, event):
        win = self.window()
        if win and hasattr(win, "dropEvent") and win is not self:
            win.dropEvent(event)
        else:
            event.ignore()
