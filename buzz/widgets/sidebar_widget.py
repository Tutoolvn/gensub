from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QFont, QPainter, QPainterPath
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from buzz import branding
from buzz.locale import _
from buzz.widgets.theme import COLORS, DISPLAY_APP_MARKUP, svg_pixmap


class SidebarNavButton(QPushButton):
    """Navigation link in the left rail with icon, label, optional counter, and active left bar."""

    def __init__(
        self,
        icon_name: str,
        label: str,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._icon_name = icon_name
        self._active = False
        self._count = 0

        self.setObjectName("sidebarNavButton")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setFlat(True)
        self.setFixedHeight(44)
        self.setAccessibleName(label)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 0, 11, 0)
        layout.setSpacing(11)

        self.icon_label = QLabel(self)
        self.icon_label.setFixedSize(20, 20)
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.icon_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(self.icon_label)

        self.text_label = QLabel(label, self)
        self.text_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(self.text_label)

        layout.addStretch(1)

        self.count_label = QLabel("", self)
        self.count_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.count_label.setVisible(False)
        layout.addWidget(self.count_label)

        self._apply_state()

    def set_active(self, active: bool) -> None:
        if self._active == active:
            return
        self._active = active
        self.setProperty("active", active)
        self.style().unpolish(self)
        self.style().polish(self)
        self._apply_state()
        self.update()

    def is_active(self) -> bool:
        return self._active

    def set_count(self, count: int) -> None:
        self._count = max(0, count)
        if self._count > 0:
            self.count_label.setText(str(self._count))
            self.count_label.setVisible(True)
        else:
            self.count_label.setText("")
            self.count_label.setVisible(False)

    def _apply_state(self) -> None:
        color = COLORS["green"] if self._active else COLORS["muted"]
        self.icon_label.setPixmap(svg_pixmap(self._icon_name, color, 20))

        text_font = QFont(self.text_label.font())
        text_font.setPixelSize(15)
        text_font.setWeight(
            QFont.Weight.DemiBold if self._active else QFont.Weight.Medium
        )
        self.text_label.setFont(text_font)
        self.text_label.setStyleSheet(f"color: {color}; background: transparent;")

        count_font = QFont(self.count_label.font())
        count_font.setPixelSize(13)
        count_font.setWeight(QFont.Weight.DemiBold)
        self.count_label.setFont(count_font)
        self.count_label.setStyleSheet(f"color: {color}; background: transparent;")

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if not self._active:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        # 3px wide, 20px tall bar centered vertically on the left edge, rounded on right corners
        rect = QRectF(0.0, 12.0, 3.0, 20.0)
        path.moveTo(rect.left(), rect.top())
        path.lineTo(rect.right() - 1.5, rect.top())
        path.quadTo(rect.right(), rect.top(), rect.right(), rect.top() + 2.0)
        path.lineTo(rect.right(), rect.bottom() - 2.0)
        path.quadTo(rect.right(), rect.bottom(), rect.right() - 1.5, rect.bottom())
        path.lineTo(rect.left(), rect.bottom())
        path.closeSubpath()
        painter.fillPath(path, QColor(COLORS["green"]))
        painter.end()

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)
        if event.reason() in (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason):
            self._set_keyboard_focus(True)

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        if event.reason() != Qt.FocusReason.ActiveWindowFocusReason:
            self._set_keyboard_focus(False)

    def _set_keyboard_focus(self, focused: bool) -> None:
        self.setProperty("keyboardFocus", focused)
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()


class SidebarWidget(QFrame):
    home_clicked = pyqtSignal()
    jobs_clicked = pyqtSignal()
    import_folder_requested = pyqtSignal()
    preferences_requested = pyqtSignal()
    plugins_requested = pyqtSignal()
    about_requested = pyqtSignal()
    help_requested = pyqtSignal()
    support_requested = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("sidebar")
        self.setFixedWidth(224)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(17, 30, 17, 22)
        layout.setSpacing(0)

        # Brand identity: 42x42 mark + Gen✓Sub wordmark
        brand_row = QHBoxLayout()
        brand_row.setContentsMargins(7, 0, 7, 0)
        brand_row.setSpacing(10)

        self.brand_mark = QLabel(self)
        self.brand_mark.setFixedSize(42, 42)
        self.brand_mark.setPixmap(svg_pixmap("app-icon", None, 42))
        brand_row.addWidget(self.brand_mark)

        self.wordmark_label = QLabel(DISPLAY_APP_MARKUP, self)
        self.wordmark_label.setObjectName("brandWordmark")
        self.wordmark_label.setTextFormat(Qt.TextFormat.RichText)
        wordmark_font = QFont(self.wordmark_label.font())
        wordmark_font.setPixelSize(26)
        wordmark_font.setWeight(QFont.Weight.Bold)
        wordmark_font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 94.0)
        self.wordmark_label.setFont(wordmark_font)
        brand_row.addWidget(self.wordmark_label)
        brand_row.addStretch(1)
        layout.addLayout(brand_row)

        layout.addSpacing(40)

        # Main navigation
        nav_layout = QVBoxLayout()
        nav_layout.setContentsMargins(0, 0, 0, 0)
        nav_layout.setSpacing(5)

        self.home_button = SidebarNavButton("home", _("Home"), self)
        self.home_button.clicked.connect(self.home_clicked)
        nav_layout.addWidget(self.home_button)

        self.jobs_button = SidebarNavButton("list", _("Transcriptions"), self)
        self.jobs_button.clicked.connect(self.jobs_clicked)
        nav_layout.addWidget(self.jobs_button)

        layout.addLayout(nav_layout)
        layout.addStretch(1)

        # Support CTA above privacy footer
        self.support_button = QPushButton(self)
        self.support_button.setObjectName("sidebarSupportButton")
        self.support_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.support_button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.support_button.setFlat(True)
        self.support_button.setFixedHeight(38)
        self.support_button.setAccessibleName(_("Support the author"))

        support_layout = QHBoxLayout(self.support_button)
        support_layout.setContentsMargins(10, 0, 10, 0)
        support_layout.setSpacing(9)

        support_icon = QLabel(self.support_button)
        support_icon.setFixedSize(16, 16)
        support_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        support_icon.setPixmap(svg_pixmap("heart", COLORS["orange"], 16))
        support_icon.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        support_layout.addWidget(support_icon)

        support_label = QLabel(_("Support the author"), self.support_button)
        support_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        support_font = QFont(support_label.font())
        support_font.setPixelSize(13)
        support_font.setWeight(QFont.Weight.DemiBold)
        support_label.setFont(support_font)
        support_label.setStyleSheet(f"color: {COLORS['ink']}; background: transparent;")
        support_layout.addWidget(support_label)
        support_layout.addStretch(1)

        self.support_button.clicked.connect(self.support_requested)
        layout.addWidget(self.support_button)
        layout.addSpacing(10)

        # Privacy footer
        privacy_frame = QFrame(self)
        privacy_frame.setObjectName("sidebarPrivacy")
        privacy_layout = QHBoxLayout(privacy_frame)
        privacy_layout.setContentsMargins(8, 13, 4, 0)
        privacy_layout.setSpacing(9)

        shield_label = QLabel(privacy_frame)
        shield_label.setFixedSize(16, 18)
        shield_label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)
        shield_label.setPixmap(svg_pixmap("shield", COLORS["green"], 16))
        privacy_layout.addWidget(shield_label, 0, Qt.AlignmentFlag.AlignTop)

        privacy_text_layout = QVBoxLayout()
        privacy_text_layout.setContentsMargins(0, 0, 0, 0)
        privacy_text_layout.setSpacing(3)

        self.privacy_title = QLabel(privacy_frame)
        self.privacy_title.setObjectName("sidebarPrivacyTitle")
        privacy_text_layout.addWidget(self.privacy_title)

        self.privacy_body = QLabel(privacy_frame)
        self.privacy_body.setObjectName("sidebarPrivacyBody")
        self.privacy_body.setTextFormat(Qt.TextFormat.PlainText)
        self.privacy_body.setWordWrap(True)
        privacy_text_layout.addWidget(self.privacy_body)

        privacy_layout.addLayout(privacy_text_layout, 1)
        layout.addWidget(privacy_frame)

        self.set_active_page("home")
        self.set_api_processing_notice("")
        self.update_action = QAction(_("View update"), self)
        self.update_action.setVisible(False)

    def set_api_processing_notice(self, notice: str) -> None:
        self.privacy_title.setText(_("API processing") if notice else _("On-device processing"))
        self.privacy_body.setText(notice or _("Your files stay on this computer."))

    def set_active_page(self, page: str) -> None:
        self.home_button.set_active(page == "home")
        self.jobs_button.set_active(page in ("jobs", "viewer"))

    def set_jobs_count(self, count: int) -> None:
        self.jobs_button.set_count(count)

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        menu.addAction(_("Import Folder..."), self.import_folder_requested.emit)
        menu.addSeparator()
        menu.addAction(_("Preferences..."), self.preferences_requested.emit)
        menu.addAction(_("Plugins..."), self.plugins_requested.emit)
        if branding.REPOSITORY_URL:
            menu.addAction(_("Help"), self.help_requested.emit)
        menu.addAction(self.update_action)
        menu.addAction(_("Support the author..."), self.support_requested.emit)
        menu.addAction(_("About"), self.about_requested.emit)
        menu.exec(event.globalPos())
