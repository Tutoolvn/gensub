from typing import Optional
import os

from PyQt6.QtCore import pyqtSignal, Qt
from PyQt6.QtWidgets import QComboBox, QWidget, QFrame
from PyQt6.QtGui import QStandardItem, QStandardItemModel

from buzz.locale import _
from buzz.transcriber.transcriber import get_language_names


class LanguagesComboBox(QComboBox):
    """LanguagesComboBox displays a list of languages available to use with Whisper"""

    # An explicitly selected Whisper language code, or '' for "detect language".
    languageSelected = pyqtSignal(str)

    def __init__(
        self, default_language: Optional[str], parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent)

        language_names = get_language_names()
        favorite_languages = os.getenv("BUZZ_FAVORITE_LANGUAGES", '')
        favorite_languages = favorite_languages.split(",")
        favorite_languages = [(lang, language_names[lang]) for lang in favorite_languages
                              if lang in language_names]
        if favorite_languages:
            favorite_languages.insert(0, ("-------", "-------"))
            favorite_languages.append(("-------", "-------"))

        whisper_languages = sorted(
            language_names.items(),
            key=lambda lang: lang[1],
        )
        self.languages = [("", _("Detect Language"))] + favorite_languages + whisper_languages

        model = QStandardItemModel()
        for lang in self.languages:
            item = QStandardItem(lang[1])
            if lang[0] == "-------":
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsSelectable & ~Qt.ItemFlag.ItemIsEnabled)
            model.appendRow(item)

        self.setModel(model)
        self.activated.connect(self.on_language_selected)

        default_language_key = default_language if default_language != "" else None
        for i, lang in enumerate(self.languages):
            if lang[0] == default_language_key:
                self.setCurrentIndex(i)

    def on_language_selected(self, index: int):
        self.languageSelected.emit(self.languages[index][0])

    def showPopup(self):
        super().showPopup()
        popup = self.findChild(QFrame)
        if popup and popup.height() > 400:
            popup.setFixedHeight(400)
