from PyQt6.QtCore import Qt

from buzz.locale import get_active_ui_locale, load_ui_translation
from buzz.widgets.transcriber.languages_combo_box import LanguagesComboBox


def test_spanish_distinguishes_malay_and_malayalam(qtbot, monkeypatch):
    monkeypatch.delenv("BUZZ_FAVORITE_LANGUAGES", raising=False)
    original_locale = get_active_ui_locale()
    try:
        load_ui_translation("es_ES")
        combo = LanguagesComboBox(None)
        qtbot.add_widget(combo)
        combo.show()

        for name, code in [("Malayo", "ms"), ("Malabar (malayalam)", "ml")]:
            index = combo.findText(name)
            assert index >= 0
            combo.setCurrentIndex(index)
            combo.showPopup()
            with qtbot.wait_signal(combo.languageSelected) as signal:
                qtbot.keyClick(combo.view(), Qt.Key.Key_Return)
            assert signal.args == [code]
    finally:
        load_ui_translation(original_locale)
