from __future__ import annotations

import html
from typing import Optional

from PyQt6.QtCore import QByteArray, QEvent, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QFont, QPainter
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from buzz.locale import _
from buzz.widgets.theme import (
    COLORS,
    DISPLAY_APP_MARKUP,
    ensure_widget_theme,
    gensub_asset_path,
    svg_icon,
    svg_pixmap,
)


class IntakeIllustrationWidget(QWidget):
    """Renders the approved sound-wave-to-subtitle SVG illustration cleanly at any DPI."""

    ASPECT_W = 360.0
    ASPECT_H = 320.0

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(260, 230)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._renderer = self._build_renderer()

    def _build_renderer(self) -> QSvgRenderer:
        svg_path = gensub_asset_path("illustration-wave-sub.svg")
        with open(svg_path, "r", encoding="utf-8") as fh:
            svg_text = fh.read()
        sample = html.escape(_("Try listening here."))
        svg_text = svg_text.replace("__SAMPLE_SUBTITLE__", sample)
        return QSvgRenderer(QByteArray(svg_text.encode("utf-8")))

    def sizeHint(self) -> QSize:
        return QSize(360, 320)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        avail_w = max(1.0, float(self.width()))
        avail_h = max(1.0, float(self.height()))
        max_w = min(avail_w, 364.0)
        scale = min(max_w / self.ASPECT_W, avail_h / self.ASPECT_H)
        draw_w = self.ASPECT_W * scale
        draw_h = self.ASPECT_H * scale
        x = (avail_w - draw_w) / 2.0
        y = (avail_h - draw_h) / 2.0
        self._renderer.render(painter, QRectF(x, y, draw_w, draw_h))
        painter.end()


class DropZoneFrame(QFrame):
    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("dropZone")
        self.setAcceptDrops(True)
        self.setProperty("dragging", False)

    def _set_dragging(self, active: bool) -> None:
        if self.property("dragging") == active:
            return
        self.setProperty("dragging", active)
        self.style().unpolish(self)
        self.style().polish(self)

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            self._set_dragging(True)
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragLeaveEvent(self, event) -> None:
        self._set_dragging(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:
        self._set_dragging(False)
        win = self.window()
        if win and hasattr(win, "dropEvent") and win is not self:
            win.dropEvent(event)
        else:
            event.ignore()


class EmptyStateWidget(QWidget):
    new_transcription_clicked = pyqtSignal()
    record_clicked = pyqtSignal()
    url_transcription_clicked = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        ensure_widget_theme(self)
        self.setAcceptDrops(True)

        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(0, 0, 0, 0)

        scroll_area = QScrollArea(self)
        scroll_area.setObjectName("gensubScrollArea")
        scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        scroll_area.setWidgetResizable(True)
        scroll_area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        outer_layout.addWidget(scroll_area)

        content = QWidget()
        content.setObjectName("emptyStateContent")
        main_layout = QVBoxLayout(content)
        main_layout.setContentsMargins(44, 42, 44, 42)
        main_layout.setSpacing(0)

        # Welcome heading & tagline
        welcome_text = _("Welcome to {app_name}").format(app_name=DISPLAY_APP_MARKUP)
        self.title_label = QLabel(welcome_text, content)
        self.title_label.setObjectName("welcomeTitle")
        self.title_label.setTextFormat(Qt.TextFormat.RichText)
        self.title_label.setWordWrap(True)
        main_layout.addWidget(self.title_label)

        main_layout.addSpacing(10)

        self.hint_label = QLabel(
            _("Speech to text and subtitles, offline, free"), content
        )
        self.hint_label.setObjectName("welcomeSubtitle")
        self.hint_label.setWordWrap(True)
        main_layout.addWidget(self.hint_label)

        main_layout.addSpacing(29)

        # Intake two-column card
        intake_panel = QFrame(content)
        intake_panel.setObjectName("intakePanel")
        intake_panel.setMinimumHeight(400)
        intake_layout = QHBoxLayout(intake_panel)
        intake_layout.setContentsMargins(0, 0, 0, 0)
        intake_layout.setSpacing(0)

        # Left column: drop zone wrapper
        drop_wrapper = QWidget(intake_panel)
        drop_wrapper_layout = QVBoxLayout(drop_wrapper)
        drop_wrapper_layout.setContentsMargins(18, 18, 18, 18)

        self.drop_zone = DropZoneFrame(drop_wrapper)
        drop_layout = QVBoxLayout(self.drop_zone)
        drop_layout.setContentsMargins(32, 32, 32, 32)
        drop_layout.setSpacing(0)
        drop_layout.addStretch(1)

        drop_icon_badge = QLabel(self.drop_zone)
        drop_icon_badge.setObjectName("dropIconBadge")
        drop_icon_badge.setFixedSize(53, 53)
        drop_icon_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        drop_icon_badge.setPixmap(svg_pixmap("upload", COLORS["green"], 25))
        drop_layout.addWidget(drop_icon_badge)

        drop_layout.addSpacing(20)

        self.drop_title_label = QLabel(_("Drag and drop files here"), self.drop_zone)
        self.drop_title_label.setObjectName("dropTitle")
        self.drop_title_label.setWordWrap(True)
        drop_layout.addWidget(self.drop_title_label)

        drop_layout.addSpacing(8)

        self.drop_desc_label = QLabel(
            _("Choose an audio or video file to get started."), self.drop_zone
        )
        self.drop_desc_label.setObjectName("dropDescription")
        self.drop_desc_label.setWordWrap(True)
        drop_layout.addWidget(self.drop_desc_label)

        drop_layout.addSpacing(21)

        # Primary and secondary buttons
        buttons_layout = QHBoxLayout()
        buttons_layout.setContentsMargins(0, 0, 0, 0)
        buttons_layout.setSpacing(9)

        self.new_transcription_button = QPushButton(
            svg_icon("plus", COLORS["white"], 20),
            _("Transcribe File"),
            self.drop_zone,
        )
        self.new_transcription_button.setObjectName("primaryButton")
        self.new_transcription_button.setIconSize(QSize(20, 20))
        self.new_transcription_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.new_transcription_button.clicked.connect(self.new_transcription_clicked)
        buttons_layout.addWidget(self.new_transcription_button)

        self.record_button = QPushButton(
            svg_icon("mic", COLORS["green"], 20),
            _("Record"),
            self.drop_zone,
        )
        self.record_button.setObjectName("secondaryButton")
        self.record_button.setIconSize(QSize(20, 20))
        self.record_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.record_button.clicked.connect(self.record_clicked)
        buttons_layout.addWidget(self.record_button)

        buttons_layout.addStretch(1)
        drop_layout.addLayout(buttons_layout)

        drop_layout.addSpacing(26)

        # Popular format chips
        formats_layout = QHBoxLayout()
        formats_layout.setContentsMargins(0, 0, 0, 0)
        formats_layout.setSpacing(9)

        formats_label = QLabel(_("Common formats"), self.drop_zone)
        formats_label.setObjectName("fileTypesLabel")
        formats_layout.addWidget(formats_label)

        for ext in ("MP3", "WAV", "M4A", "MP4"):
            chip = QLabel(ext, self.drop_zone)
            chip.setObjectName("formatChip")
            formats_layout.addWidget(chip)

        formats_layout.addStretch(1)
        drop_layout.addLayout(formats_layout)
        drop_layout.addStretch(1)

        drop_wrapper_layout.addWidget(self.drop_zone)
        intake_layout.addWidget(drop_wrapper, 136)

        # Right column: illustration
        art_panel = QFrame(intake_panel)
        art_panel.setObjectName("intakeArtPanel")
        art_layout = QVBoxLayout(art_panel)
        art_layout.setContentsMargins(18, 18, 18, 18)
        self.illustration_widget = IntakeIllustrationWidget(art_panel)
        art_layout.addWidget(self.illustration_widget)
        intake_layout.addWidget(art_panel, 100)

        main_layout.addWidget(intake_panel)
        main_layout.addSpacing(16)

        # Link strip
        link_strip = QFrame(content)
        link_strip.setObjectName("linkStrip")
        link_layout = QHBoxLayout(link_strip)
        link_layout.setContentsMargins(14, 11, 14, 11)
        link_layout.setSpacing(11)

        link_icon = QLabel(link_strip)
        link_icon.setFixedSize(20, 20)
        link_icon.setPixmap(svg_pixmap("link", COLORS["green"], 20))
        link_layout.addWidget(link_icon)

        link_text = QLabel(_("Have a link to audio or video?"), link_strip)
        link_text.setObjectName("linkStripText")
        link_layout.addWidget(link_text)

        link_layout.addStretch(1)

        self.url_transcription_button = QPushButton(
            _("Transcribe from link"), link_strip
        )
        self.url_transcription_button.setObjectName("ghostButton")
        self.url_transcription_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.url_transcription_button.clicked.connect(self.url_transcription_clicked)
        link_layout.addWidget(self.url_transcription_button)

        main_layout.addWidget(link_strip)
        main_layout.addStretch(1)

        self._update_text_fonts()
        scroll_area.setWidget(content)
        if self.window() is not self:
            self.window().installEventFilter(self)

    def eventFilter(self, watched, event) -> bool:
        # Qt sends the application font change to top-level windows with QSS.
        if event.type() == QEvent.Type.ApplicationFontChange:
            QTimer.singleShot(0, self._update_text_fonts)
        return super().eventFilter(watched, event)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() in (
            QEvent.Type.FontChange,
            QEvent.Type.ApplicationFontChange,
        ):
            self._update_text_fonts()

    def _update_text_fonts(self) -> None:
        base_font = self.font()
        app = QApplication.instance()
        if app is not None and app.font().pointSize() > base_font.pointSize():
            base_font = app.font()
        base_size = base_font.pointSize()

        if base_size >= 16:
            # Respect large accessibility / user-configured font sizes dynamically
            title_font = QFont(base_font)
            title_font.setPointSize(base_size + 5)
            title_font.setBold(True)
            self.title_label.setFont(title_font)

            hint_font = QFont(base_font)
            hint_font.setPointSize(base_size + 1)
            self.hint_label.setFont(hint_font)

            for button in (
                self.new_transcription_button,
                self.record_button,
                self.url_transcription_button,
            ):
                btn_font = QFont(base_font)
                btn_font.setPointSize(base_size + 1)
                btn_font.setBold(True)
                button.setFont(btn_font)
        else:
            title_font = QFont(base_font)
            title_font.setPixelSize(46)
            title_font.setWeight(QFont.Weight.Bold)
            title_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, -2.7)
            self.title_label.setFont(title_font)

            hint_font = QFont(base_font)
            hint_font.setPixelSize(17)
            self.hint_label.setFont(hint_font)

            for button in (
                self.new_transcription_button,
                self.record_button,
                self.url_transcription_button,
            ):
                btn_font = QFont(base_font)
                btn_font.setPixelSize(15)
                btn_font.setWeight(QFont.Weight.DemiBold)
                button.setFont(btn_font)

        for button in (
            self.new_transcription_button,
            self.record_button,
            self.url_transcription_button,
        ):
            button.setMinimumHeight(max(44, button.sizeHint().height()))
        self.title_label.updateGeometry()
        self.hint_label.updateGeometry()

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            self.drop_zone._set_dragging(True)
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragLeaveEvent(self, event) -> None:
        self.drop_zone._set_dragging(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:
        self.drop_zone._set_dragging(False)
        win = self.window()
        if win and hasattr(win, "dropEvent") and win is not self:
            win.dropEvent(event)
        else:
            event.ignore()
