from typing import Optional

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from buzz import branding
from buzz.locale import _
from buzz.widgets.theme import app_icon, ensure_widget_theme, gensub_asset_path


class SupportDialog(QDialog):
    """Offline dialog displaying the author's VietQR support code."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        ensure_widget_theme(self)
        self.setObjectName("supportDialog")
        self.setWindowIcon(app_icon())
        self.setWindowTitle(f'{_("Support")} {branding.APP_NAME}')
        self.setMinimumWidth(380)
        self.setMaximumWidth(440)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(12)

        self.title_label = QLabel(f'{_("Support")} {branding.APP_NAME}', self)
        self.title_label.setObjectName("supportDialogTitle")
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.title_label)

        self.subtitle_label = QLabel(
            _(
                "Gen✓Sub is completely free and open source. If you find it useful, "
                "you can buy the author a coffee via VietQR below."
            ),
            self,
        )
        self.subtitle_label.setObjectName("supportDialogSubtitle")
        self.subtitle_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.subtitle_label.setWordWrap(True)
        layout.addWidget(self.subtitle_label)

        self.qr_card = QFrame(self)
        self.qr_card.setObjectName("supportQrCard")
        qr_layout = QVBoxLayout(self.qr_card)
        qr_layout.setContentsMargins(14, 14, 14, 14)
        qr_layout.setSpacing(0)

        self.qr_label = QLabel(self.qr_card)
        self.qr_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        qr_pixmap = QPixmap(gensub_asset_path("support-qr.png"))
        if not qr_pixmap.isNull():
            target_logical_width = 270
            dpr = 2.0
            scaled_width = round(target_logical_width * dpr)
            if qr_pixmap.width() > scaled_width:
                qr_pixmap = qr_pixmap.scaledToWidth(
                    scaled_width, Qt.TransformationMode.SmoothTransformation
                )
            else:
                qr_pixmap = qr_pixmap.scaledToWidth(
                    target_logical_width, Qt.TransformationMode.SmoothTransformation
                )
                dpr = 1.0
            qr_pixmap.setDevicePixelRatio(dpr)
            self.qr_label.setPixmap(qr_pixmap)
        qr_layout.addWidget(self.qr_label)
        layout.addWidget(self.qr_card)

        self.caption_label = QLabel(
            _("Scan with any Vietnamese banking app or e-wallet (VietQR / Napas 247)."),
            self,
        )
        self.caption_label.setObjectName("supportDialogCaption")
        self.caption_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.caption_label.setWordWrap(True)
        layout.addWidget(self.caption_label)

        footer = QHBoxLayout()
        footer.setContentsMargins(0, 4, 0, 0)
        footer.setSpacing(12)

        repository_url = branding.REPOSITORY_URL.rstrip("/")
        if repository_url:
            self.repo_label = QLabel(f'<a href="{repository_url}">GitHub</a>', self)
            self.repo_label.setOpenExternalLinks(True)
            footer.addWidget(self.repo_label)
        else:
            self.repo_label = None

        footer.addStretch(1)

        self.close_button = QPushButton(_("Close"), self)
        self.close_button.setObjectName("primaryButton")
        self.close_button.clicked.connect(self.accept)
        footer.addWidget(self.close_button)

        layout.addLayout(footer)
