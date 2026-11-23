import os
import subprocess
import sys
from tempfile import mkdtemp
from textwrap import dedent
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PyQt6.QtCore import QSettings
from pytestqt.qtbot import QtBot

from buzz import cli
from buzz.cli import parse_command_line
from buzz.locale import get_active_ui_locale, load_ui_translation
from buzz.model_loader import ModelType, TranscriptionModel, WhisperModelSize
from buzz.settings.settings import Settings
from buzz.widgets import application
from buzz.widgets.language_picker_dialog import LanguagePickerDialog
from tests.audio import test_audio_path, test_multibyte_utf8_audio_path


def test_cli_help_all_prints_help_without_prompt_on_a_new_profile(tmp_path):
    # Qt exits the process after printing help.
    script = dedent("""
        import sys
        from types import SimpleNamespace

        from PyQt6.QtCore import QSettings
        from PyQt6.QtWidgets import QApplication

        from buzz.cli import parse_command_line
        from buzz.settings.settings import Settings
        from buzz.widgets import application
        from buzz.widgets.language_picker_dialog import LanguagePickerDialog

        def unexpected_picker():
            raise AssertionError("Opening --help-all must skip the language picker")

        system = SimpleNamespace(uiLanguages=lambda: ["en-US"])
        application.QLocale = SimpleNamespace(system=lambda: system)
        LanguagePickerDialog.choose_language = staticmethod(unexpected_picker)
        settings = Settings()
        settings.settings = QSettings(sys.argv[1], QSettings.Format.IniFormat)
        app = QApplication(["buzz", "--help-all"])
        application.load_initial_ui_translation(settings, app.arguments())
        assert not settings.contains(Settings.Key.UI_LOCALE)
        parse_command_line(app)
    """)
    result = subprocess.run(
        [sys.executable, "-c", script, str(tmp_path / "Buzz.ini")],
        capture_output=True, text=True, timeout=90,
    )
    assert result.returncode == 0, result.stderr
    assert "Usage:" in result.stdout
    assert "--help-all" in result.stdout


@pytest.mark.parametrize("command", [["add", "--txt"], []])
def test_cli_add_does_not_prompt_on_a_new_profile(tmp_path, monkeypatch, command):
    settings = Settings()
    settings.settings = QSettings(str(tmp_path / "Buzz.ini"), QSettings.Format.IniFormat)
    system = SimpleNamespace(uiLanguages=lambda: ["en-US"])
    monkeypatch.setattr(application, "QLocale", SimpleNamespace(system=lambda: system))
    picker = Mock(return_value="en_US")
    monkeypatch.setattr(LanguagePickerDialog, "choose_language", picker)
    monkeypatch.setattr(cli, "Settings", lambda: settings)
    monkeypatch.setattr(cli, "_resolve_model", Mock(return_value="model-path"))
    arguments = ["buzz", *command, test_audio_path]
    app = SimpleNamespace(arguments=lambda: arguments, add_task=Mock())

    original_locale = get_active_ui_locale()
    try:
        application.load_initial_ui_translation(settings, arguments)
        parse_command_line(app)
    finally:
        load_ui_translation(original_locale)

    picker.assert_not_called()
    assert not settings.contains(Settings.Key.UI_LOCALE)
    app.add_task.assert_called_once()
    task = app.add_task.call_args.args[0]
    assert task.transcription_options.language == "vi"
    if command:
        assert {format.value for format in task.file_transcription_options.output_formats} == {"txt"}


@pytest.mark.parametrize("saved_preferences, explicit_options", [
    (False, False),
    (True, False),
    (False, True),
])
def test_cli_file_transcription_defaults(tmp_path, monkeypatch, saved_preferences, explicit_options):
    settings = QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat)
    if saved_preferences:
        settings.setValue("file_transcriber/language", "")
        settings.setValue(
            "file_transcriber/model",
            TranscriptionModel(model_type=ModelType.WHISPER, whisper_model_size=WhisperModelSize.TINY),
        )
    monkeypatch.setattr(cli, "Settings", lambda: SimpleNamespace(settings=settings))
    monkeypatch.setattr(cli, "_resolve_model", Mock(return_value="model-path"))
    arguments = ["buzz", test_audio_path]
    if explicit_options:
        arguments = ["buzz", "add", "--language=", "--model-size", "tiny", test_audio_path]
    app = SimpleNamespace(arguments=lambda: arguments, add_task=Mock())

    parse_command_line(app)

    app.add_task.assert_called_once()
    options = app.add_task.call_args.args[0].transcription_options
    uses_defaults = not saved_preferences and not explicit_options
    assert options.use_default_model is uses_defaults
    assert options.use_default_language is uses_defaults
    assert options.language == ("vi" if uses_defaults else None)
    assert options.model.model_type == (ModelType.FASTER_WHISPER if uses_defaults else ModelType.WHISPER)
    assert options.model.whisper_model_size == (
        WhisperModelSize.LARGEV3TURBO if uses_defaults else WhisperModelSize.TINY
    )


@pytest.mark.parametrize("explicit_api", [False, True])
def test_cli_requires_explicit_openai_api(tmp_path, monkeypatch, explicit_api):
    settings = QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat)
    settings.setValue(
        "file_transcriber/model",
        TranscriptionModel(model_type=ModelType.OPEN_AI_WHISPER_API),
    )
    monkeypatch.setattr(cli, "Settings", lambda: SimpleNamespace(settings=settings))
    get_token = Mock(return_value="fake-token")
    monkeypatch.setattr(cli, "get_password", get_token)
    arguments = ["buzz", test_audio_path]
    if explicit_api:
        arguments = ["buzz", "add", "--model-type", "openaiapi", test_audio_path]
    app = SimpleNamespace(arguments=lambda: arguments, add_task=Mock())
    if explicit_api:
        parse_command_line(app)
        get_token.assert_called_once()
        assert app.add_task.call_args.args[0].transcription_options.openai_access_token == "fake-token"
    else:
        with pytest.raises(SystemExit) as exit_info:
            parse_command_line(app)
        assert exit_info.value.code == 1
        get_token.assert_not_called()
        app.add_task.assert_not_called()


def test_cli_loads_saved_mms_language(tmp_path, monkeypatch):
    settings = QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat)
    settings.setValue("file_transcriber/language", "vie")
    settings.setValue(
        "file_transcriber/model",
        TranscriptionModel(model_type=ModelType.HUGGING_FACE, hugging_face_model_id="facebook/mms-1b-all"),
    )
    monkeypatch.setattr(cli, "Settings", lambda: SimpleNamespace(settings=settings))
    monkeypatch.setattr(cli, "_resolve_model", Mock(return_value="model-path"))
    app = SimpleNamespace(arguments=lambda: ["buzz", test_audio_path], add_task=Mock())
    parse_command_line(app)
    assert app.add_task.call_args.args[0].transcription_options.language == "vie"


@pytest.mark.parametrize("saved_language, options, expected", [
    ("vie", [], "vi"),
    ("qaa", [], None),
    ("vie", ["--language", "fr"], "fr"),
    ("vie", ["--language", "vie"], "invalid"),
])
def test_cli_switches_from_saved_mms_model(tmp_path, monkeypatch, saved_language, options, expected):
    settings = QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat)
    settings.setValue("file_transcriber/language", saved_language)
    settings.setValue("file_transcriber/model", TranscriptionModel(
        model_type=ModelType.HUGGING_FACE, hugging_face_model_id="facebook/mms-1b-all",
    ))
    monkeypatch.setattr(cli, "Settings", lambda: SimpleNamespace(settings=settings))
    monkeypatch.setattr(cli, "_resolve_model", Mock(return_value="model-path"))
    arguments = ["buzz", "add", "--model-type", "whisper", *options, test_audio_path]
    app = SimpleNamespace(arguments=lambda: arguments, add_task=Mock())

    if expected == "invalid":
        with pytest.raises(SystemExit) as error:
            parse_command_line(app)
        assert error.value.code == 1
        app.add_task.assert_not_called()
    else:
        parse_command_line(app)
        transcription = app.add_task.call_args.args[0].transcription_options
        assert transcription.model.model_type == ModelType.WHISPER
        assert transcription.language == expected


class TestCLI:
    # A batch of more than one file also covers the single file case. The app
    # closes its database when the CLI run finishes, so only one CLI test can
    # run per pytest process.
    @pytest.mark.parametrize(
        "qapp_args",
        [
            pytest.param(
                [
                    "main.py",
                    "add",
                    "--task",
                    "transcribe",
                    "--model-size",
                    "tiny",
                    "--output-directory",
                    mkdtemp(),
                    "--txt",
                    test_audio_path,
                    test_multibyte_utf8_audio_path,
                ],
            )
        ],
        indirect=True,
    )
    def test_cli_multiple_files(self, qapp, qapp_args, qtbot: QtBot):
        """Every file in a batch must be transcribed, not just the first one.
        """
        output_directory = qapp_args[7]

        parse_command_line(qapp)

        def all_outputs_exist():
            outputs = [
                file for file in os.listdir(output_directory) if file.endswith(".txt")
            ]
            assert len(outputs) == 2

        qtbot.wait_until(all_outputs_exist, timeout=5 * 60 * 1000)
