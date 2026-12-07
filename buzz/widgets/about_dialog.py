import json
from typing import Optional
from urllib.parse import urlsplit
from platformdirs import user_log_dir

from PyQt6 import QtGui
from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkRequest, QNetworkReply
from PyQt6.QtWidgets import (
    QDialog,
    QWidget,
    QVBoxLayout,
    QLabel,
    QPushButton,
    QDialogButtonBox,
    QMessageBox,
)

from buzz.__version__ import VERSION
from buzz import branding
from buzz.locale import _
from buzz.widgets.cuda_installer_widget import CudaInstallerDialog
from buzz.widgets.support_dialog import SupportDialog
from buzz.widgets.theme import app_icon, svg_pixmap


class AboutDialog(QDialog):
    def __init__(
        self,
        network_access_manager: Optional[QNetworkAccessManager] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)

        self.setWindowIcon(app_icon())
        self.setWindowTitle(f'{_("About")} {branding.APP_NAME}')
        self.repository_url = branding.REPOSITORY_URL.rstrip("/")

        if network_access_manager is None:
            network_access_manager = QNetworkAccessManager(self)

        self.network_access_manager = network_access_manager
        self.network_access_manager.finished.connect(self.on_latest_release_reply)

        layout = QVBoxLayout(self)

        image_label = QLabel()
        image_label.setPixmap(svg_pixmap("app-icon", None, 80))
        image_label.setAlignment(
            Qt.AlignmentFlag(
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignHCenter
            )
        )

        app_label = QLabel(branding.APP_NAME)
        app_label.setAlignment(
            Qt.AlignmentFlag(
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignHCenter
            )
        )
        app_label_font = QtGui.QFont()
        app_label_font.setBold(True)
        app_label_font.setPointSize(20)
        app_label.setFont(app_label_font)

        version_label = QLabel(f"{_('Version')} {VERSION}")
        version_label.setAlignment(
            Qt.AlignmentFlag(
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignHCenter
            )
        )

        self.check_updates_button = QPushButton(_("Check for updates"), self)
        self.check_updates_button.clicked.connect(self.on_click_check_for_updates)
        self.check_updates_button.setVisible(bool(self.repository_url))

        credit_label = QLabel(
            f'<a href="{branding.UPSTREAM_CREDIT_URL}">{_("Based on Buzz by Chidi Williams")}</a>'
        )
        credit_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        credit_label.setOpenExternalLinks(True)

        self.show_logs_button = QPushButton(_("Show logs"), self)
        self.show_logs_button.clicked.connect(self.on_click_show_logs)

        self.cuda_installer_button = QPushButton(_("Install CUDA Acceleration"), self)
        self.cuda_installer_button.clicked.connect(self.on_click_cuda_installer)

        self.support_button = QPushButton(_("Support the author"), self)
        self.support_button.clicked.connect(self.on_click_support)

        button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton(QDialogButtonBox.StandardButton.Close), self
        )
        button_box.button(QDialogButtonBox.StandardButton.Close).setText(_("Close"))
        button_box.accepted.connect(self.accept)
        button_box.rejected.connect(self.reject)

        layout.addWidget(image_label)
        layout.addWidget(app_label)
        layout.addWidget(version_label)
        layout.addWidget(credit_label)
        if self.repository_url:
            repository_label = QLabel(f'<a href="{self.repository_url}">GitHub</a>')
            repository_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            repository_label.setOpenExternalLinks(True)
            layout.addWidget(repository_label)
        layout.addWidget(self.check_updates_button)
        layout.addWidget(self.show_logs_button)
        layout.addWidget(self.cuda_installer_button)
        layout.addWidget(self.support_button)
        layout.addWidget(button_box)

        self.setLayout(layout)
        self.setMinimumWidth(350)

    def on_click_check_for_updates(self):
        if not self.repository_url:
            return
        repository_path = urlsplit(self.repository_url).path
        url = QUrl(f"https://api.github.com/repos{repository_path}/releases/latest")
        self.check_updates_button.setDisabled(True)
        self.network_access_manager.get(QNetworkRequest(url))

    def on_click_show_logs(self):
        log_dir = user_log_dir(appname=branding.APP_ID)
        QDesktopServices.openUrl(QUrl.fromLocalFile(log_dir))

    def on_click_cuda_installer(self):
        dialog = CudaInstallerDialog(self)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def on_click_support(self):
        dialog = SupportDialog(parent=self)
        dialog.open()

    def on_latest_release_reply(self, reply: QNetworkReply):
        if reply.error() == QNetworkReply.NetworkError.NoError:
            response = json.loads(reply.readAll().data())
            tag_name = response.get("tag_name") or response.get("name", "")
            if self.is_version_lower(VERSION, tag_name.removeprefix("v")):
                QDesktopServices.openUrl(QUrl(f"{self.repository_url}/releases/latest"))
            else:
                QMessageBox.information(self, "", _("You're up to date!"))
        self.check_updates_button.setEnabled(True)

    @staticmethod
    def is_version_lower(version_a: str, version_b: str):
        return version_a.replace(".", "") < version_b.replace(".", "")
