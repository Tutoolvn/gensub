from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QVBoxLayout,
)

from buzz.branding import APP_NAME
from buzz.locale import FIRST_RUN_LANGUAGES
from buzz.settings.settings import DEFAULT_UI_LOCALE


class LanguagePickerDialog(QDialog):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)

        label = QLabel("&Choose your language", self)
        self.languages = QComboBox(self)
        for locale, name in FIRST_RUN_LANGUAGES.items():
            self.languages.addItem(name, locale)
        self.languages.setCurrentIndex(self.languages.findData(DEFAULT_UI_LOCALE))
        label.setBuddy(self.languages)

        buttons = QDialogButtonBox(self)
        continue_button = buttons.addButton("Continue", QDialogButtonBox.ButtonRole.AcceptRole)
        continue_button.setDefault(True)
        buttons.accepted.connect(self.accept)

        layout = QVBoxLayout(self)
        layout.addWidget(label)
        layout.addWidget(self.languages)
        layout.addWidget(buttons)

    @classmethod
    def choose_language(cls) -> str | None:
        dialog = cls()
        if dialog.exec() == QDialog.DialogCode.Accepted:
            return dialog.languages.currentData()
        return None
