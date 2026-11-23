from unittest.mock import Mock

import pytest
from PyQt6.QtCore import QSettings, Qt, QTimer
from PyQt6.QtWidgets import QApplication, QDialogButtonBox

from buzz.locale import select_initial_ui_locale
from buzz.settings.settings import Settings
from buzz.widgets.language_picker_dialog import LanguagePickerDialog
from buzz.widgets.preferences_dialog import general_preferences_widget


def test_language_picker_defaults_to_vietnamese_and_saves_user_choice(qtbot):
    def choose_english():
        dialog = QApplication.activeModalWidget()
        assert isinstance(dialog, LanguagePickerDialog)
        combo = dialog.languages
        assert combo.currentText() == "Tiếng Việt"
        assert {combo.itemText(i) for i in range(combo.count())} == {
            "English", "Tiếng Việt", "हिन्दी", "Bahasa Indonesia",
            "Português (Brasil)", "Español",
        }
        combo.setCurrentIndex(combo.findData("en_US"))
        dialog.findChild(QDialogButtonBox).buttons()[0].click()

    QTimer.singleShot(0, choose_english)
    assert LanguagePickerDialog.choose_language() == "en_US"


@pytest.mark.parametrize("close_with_escape", [True, False])
def test_dismissing_picker_keeps_vietnamese_and_asks_only_once(qtbot, tmp_path, close_with_escape):
    settings = Settings()
    settings.settings = QSettings(str(tmp_path / "Buzz.ini"), QSettings.Format.IniFormat)

    def dismiss():
        dialog = QApplication.activeModalWidget()
        if close_with_escape:
            qtbot.keyClick(dialog, Qt.Key.Key_Escape)
        else:
            dialog.close()

    QTimer.singleShot(0, dismiss)
    assert select_initial_ui_locale(settings, "en-US", LanguagePickerDialog.choose_language) == "vi_VN"
    assert settings.ui_locale() == "vi_VN"

    choose_again = Mock()
    assert select_initial_ui_locale(settings, "en-US", choose_again) == "vi_VN"
    choose_again.assert_not_called()


def test_confirming_vietnamese_in_preferences_after_dismissing_picker(
    qtbot, tmp_path, monkeypatch
):
    settings_path = str(tmp_path / "Buzz.ini")
    settings = Settings()
    settings.settings = QSettings(settings_path, QSettings.Format.IniFormat)
    monkeypatch.setattr(
        general_preferences_widget, "Settings", Mock(return_value=settings, Key=Settings.Key)
    )
    monkeypatch.setattr(general_preferences_widget, "get_password", Mock(return_value=""))

    def dismiss():
        qtbot.keyClick(QApplication.activeModalWidget(), Qt.Key.Key_Escape)

    QTimer.singleShot(0, dismiss)
    assert select_initial_ui_locale(settings, "en-US", LanguagePickerDialog.choose_language) == "vi_VN"
    assert settings.ui_locale() == "vi_VN"

    widget =general_preferences_widget.GeneralPreferencesWidget()
    qtbot.add_widget(widget)
    widget.show()
    combo = widget.ui_language_combo_box
    assert combo.currentText() == "Tiếng Việt"
    assert combo.currentData() == "vi_VN"
    combo.showPopup()
    qtbot.keyClick(combo.view(), Qt.Key.Key_Return)
    settings.settings.sync()

    reopened = Settings()
    reopened.settings = QSettings(settings_path, QSettings.Format.IniFormat)
    assert reopened.contains(Settings.Key.UI_LOCALE)
    choose_language = Mock()
    assert select_initial_ui_locale(reopened, "en-US", choose_language) == "vi_VN"
    choose_language.assert_not_called()
