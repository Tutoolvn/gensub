from unittest.mock import Mock

import pytest
from PyQt6.QtCore import QSettings

from buzz.locale import get_active_ui_locale, load_ui_translation, select_initial_ui_locale
from buzz.settings.settings import Settings
from buzz.widgets.preferences_dialog.models.file_transcription_preferences import (
    FileTranscriptionPreferences,
)


@pytest.fixture
def local_settings(tmp_path):
    settings = Settings()
    settings.settings = QSettings(str(tmp_path / "Buzz.ini"), QSettings.Format.IniFormat)
    return settings


@pytest.fixture
def load_locale(qapp):
    original = get_active_ui_locale()
    yield load_ui_translation
    load_ui_translation(original)


@pytest.mark.parametrize(
    ("system_language", "locale"),
    [
        ("vi-VN", "vi_VN"),
        ("hi-IN", "hi_IN"),
        ("id-ID", "id_ID"),
        ("pt-PT", "pt_BR"),
        ("es_419", "es_ES"),
    ],
)
def test_supported_system_ui_language_is_saved(local_settings, system_language, locale):
    choose_language = Mock()
    assert select_initial_ui_locale(local_settings, system_language, choose_language) == locale
    assert local_settings.ui_locale() == locale
    assert local_settings.contains(Settings.Key.UI_LOCALE)
    choose_language.assert_not_called()


@pytest.mark.parametrize("system_language", ["en-US", "fr-FR", ""])
def test_other_system_languages_prompt_only_once(local_settings, system_language):
    choose_language = Mock(return_value="en_US")
    assert select_initial_ui_locale(local_settings, system_language, choose_language) == "en_US"
    assert select_initial_ui_locale(local_settings, "hi-IN", choose_language) == "en_US"
    choose_language.assert_called_once_with()


def test_existing_selection_is_kept(local_settings):
    local_settings.set_value(Settings.Key.UI_LOCALE, "ja_JP")
    choose_language = Mock()
    assert select_initial_ui_locale(local_settings, "en-US", choose_language) == "ja_JP"
    choose_language.assert_not_called()


@pytest.mark.parametrize(
    ("locale", "language"),
    [
        ("vi_VN", "vi"), ("hi_IN", "hi"), ("id_ID", "id"),
        ("pt_BR", "pt"), ("es_ES", "es"), ("en_US", "en"),
        ("ja_JP", "vi"),
    ],
)
def test_file_language_follows_ui_until_explicitly_saved(
    load_locale, local_settings, locale, language
):
    load_locale(locale)
    file_settings = QSettings(local_settings.settings.fileName(), QSettings.Format.IniFormat)
    file_settings.beginGroup("file_transcriber")
    load = FileTranscriptionPreferences.load

    preferences = load(file_settings)
    assert preferences.language == language
    assert preferences.use_default_language
    assert preferences.to_transcription_options(None)[0].uses_default_faster_whisper_turbo

    preferences.save(file_settings)
    assert not file_settings.contains("language")
    for saved_language in ("fr", None):
        file_settings.setValue("language", saved_language)
        preferences = load(file_settings)
        assert preferences.language == saved_language
        assert not preferences.use_default_language


def test_pending_ui_locale_applies_to_file_default_on_restart(load_locale, local_settings):
    load_locale("en_US")
    local_settings.set_value(Settings.Key.UI_LOCALE, "id_ID")
    file_settings = QSettings(local_settings.settings.fileName(), QSettings.Format.IniFormat)
    file_settings.beginGroup("file_transcriber")

    assert get_active_ui_locale() == "en_US"
    assert FileTranscriptionPreferences.load(file_settings).language == "en"

    load_locale(select_initial_ui_locale(local_settings, "en-US"))

    assert get_active_ui_locale() == "id_ID"
    assert FileTranscriptionPreferences.load(file_settings).language == "id"
