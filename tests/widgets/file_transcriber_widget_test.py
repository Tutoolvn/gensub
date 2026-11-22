from unittest.mock import Mock, patch

import pytest

from PyQt6.QtCore import QSettings, Qt
from pytestqt.qtbot import QtBot

from buzz.model_loader import ModelType, TranscriptionModel, WhisperModelSize
from buzz.settings.settings import Settings
from buzz.transcriber.transcriber import Task, TranscriptionOptions
from buzz.widgets.transcriber.file_transcriber_widget import FileTranscriberWidget
from buzz.widgets.transcriber.transcription_options_group_box import TranscriptionOptionsGroupBox
from buzz.widgets.transcriber.speaker_identification_options_widget import (
    SpeakerIdentificationOptions,
    SpeakerIdentificationOptionsWidget,
    is_speaker_identification_available,
)
from tests.audio import test_audio_path


class TestFileTranscriberWidget:
    @pytest.fixture(autouse=True)
    def fresh_settings(self, monkeypatch, tmp_path):
        settings = Settings()
        settings.settings = QSettings(
            str(tmp_path / "Buzz.ini"), QSettings.Format.IniFormat
        )
        monkeypatch.setattr(FileTranscriberWidget, "settings", settings)

    def test_should_set_window_title(self, qtbot: QtBot):
        widget = FileTranscriberWidget(
            file_paths=[test_audio_path],
        )
        qtbot.add_widget(widget)
        assert widget.windowTitle() == "whisper-french.mp3"

    def test_should_emit_triggered_event(self, qtbot: QtBot):
        widget = FileTranscriberWidget(
            file_paths=[test_audio_path],
        )
        qtbot.add_widget(widget)

        mock_triggered = Mock()
        widget.triggered.connect(mock_triggered)

        with qtbot.wait_signal(widget.triggered, timeout=30 * 1000):
            qtbot.mouseClick(widget.run_button, Qt.MouseButton.LeftButton)

        (
            transcription_options,
            file_transcription_options,
            model_path,
            speaker_identification_options,
        ) = mock_triggered.call_args[0][0]
        assert transcription_options.language == "vi"
        assert transcription_options.uses_default_faster_whisper_turbo
        assert file_transcription_options.file_paths == [test_audio_path]
        assert len(model_path) > 0
        assert isinstance(speaker_identification_options, SpeakerIdentificationOptions)

    def test_old_auto_detect_is_preserved(self, qtbot: QtBot):
        settings = FileTranscriberWidget.settings.settings
        settings.setValue("file_transcriber/language", None)
        settings.setValue("file_transcriber/model", TranscriptionModel())

        widget = FileTranscriberWidget(file_paths=[test_audio_path])
        qtbot.add_widget(widget)

        assert widget.transcription_options.language is None
        assert not widget.transcription_options.use_default_language
        assert widget.transcription_options.model.whisper_model_size == WhisperModelSize.TINY
        assert not widget.transcription_options.use_default_model

    def test_default_model_tracks_task_until_user_selects_model(self, qtbot: QtBot):
        widget = FileTranscriberWidget(file_paths=[test_audio_path])
        qtbot.add_widget(widget)
        controls = widget.findChild(TranscriptionOptionsGroupBox)
        controls.on_task_changed(Task.TRANSLATE)
        assert widget.transcription_options.model.whisper_model_size == WhisperModelSize.SMALL
        widget.transcription_options.validate_model_for_task()
        controls.on_task_changed(Task.TRANSCRIBE)
        assert widget.transcription_options.uses_default_faster_whisper_turbo

        sizes = controls.whisper_model_size_combo_box
        for size in (WhisperModelSize.SMALL, WhisperModelSize.LARGEV3TURBO):
            index = next(i for i in range(sizes.count()) if sizes.itemData(i) == (size, None))
            sizes.setCurrentIndex(index)
        controls.on_task_changed(Task.TRANSLATE)
        with pytest.raises(ValueError, match="does not support translation"):
            widget.transcription_options.validate_model_for_task()
        assert widget.transcription_options.model.whisper_model_size == WhisperModelSize.LARGEV3TURBO

    def test_closing_untouched_dialog_does_not_save_defaults(self, qtbot: QtBot):
        widget = FileTranscriberWidget(file_paths=[test_audio_path])
        qtbot.add_widget(widget)
        widget.close()
        settings = FileTranscriberWidget.settings.settings
        assert not settings.contains("file_transcriber/language")
        assert not settings.contains("file_transcriber/model")

    @pytest.mark.skipif(
        not is_speaker_identification_available(),
        reason="Speaker identification is not available on Intel Macs",
    )
    def test_speaker_identification_options_are_emitted_and_remembered(
        self, qtbot: QtBot
    ):
        widget = FileTranscriberWidget(file_paths=[test_audio_path])
        qtbot.add_widget(widget)

        options_widget = widget.findChild(
            SpeakerIdentificationOptionsWidget
        )
        options_widget.identify_speakers_checkbox.setChecked(True)
        options_widget.speaker_count_combo_box.setCurrentIndex(
            options_widget.speaker_count_combo_box.findData(3)
        )
        options_widget.merge_speaker_sentences_checkbox.setChecked(False)

        mock_triggered = Mock()
        widget.triggered.connect(mock_triggered)
        widget.on_model_loaded("/path/to/model")

        assert mock_triggered.call_args[0][0][3] == SpeakerIdentificationOptions(
            identify_speakers=True,
            speaker_diarizer="msdd",
            speaker_count=3,
            merge_speaker_sentences=False,
        )

        # The dialog was closed, so the choice is shown the next time
        reopened = FileTranscriberWidget(file_paths=[test_audio_path])
        qtbot.add_widget(reopened)
        reopened_options = reopened.findChild(SpeakerIdentificationOptionsWidget)
        assert reopened_options.identify_speakers_checkbox.isChecked()
        assert reopened_options.speaker_count_combo_box.currentData() == 3

        reopened_options.identify_speakers_checkbox.setChecked(False)
        reopened.close()

    def test_speaker_identification_is_hidden_when_unavailable(self, qtbot: QtBot):
        with patch(
            "buzz.widgets.transcriber.file_transcriber_widget.is_speaker_identification_available",
            return_value=False,
        ):
            widget = FileTranscriberWidget(file_paths=[test_audio_path])
        qtbot.add_widget(widget)

        assert widget.findChild(SpeakerIdentificationOptionsWidget) is None

        mock_triggered = Mock()
        widget.triggered.connect(mock_triggered)
        widget.on_model_loaded("/path/to/model")

        assert mock_triggered.call_args[0][0][3].identify_speakers is False

    def test_on_model_loaded_empty_path_shows_error_for_local_model(self, qtbot: QtBot):
        widget = FileTranscriberWidget(file_paths=[test_audio_path])
        qtbot.add_widget(widget)
        widget.transcription_options = TranscriptionOptions(
            model=TranscriptionModel(model_type=ModelType.FASTER_WHISPER)
        )

        mock_triggered = Mock()
        widget.triggered.connect(mock_triggered)

        with patch("buzz.widgets.transcriber.file_transcriber_widget.show_model_download_error_dialog") as mock_err, \
             patch.object(widget, "save_preferences"):
            widget.on_model_loaded("")
            mock_err.assert_called_once()
            mock_triggered.assert_not_called()

    def test_on_model_loaded_empty_path_allowed_for_openai_api(self, qtbot: QtBot):
        widget = FileTranscriberWidget(file_paths=[test_audio_path])
        qtbot.add_widget(widget)
        widget.transcription_options = TranscriptionOptions(
            model=TranscriptionModel(model_type=ModelType.OPEN_AI_WHISPER_API)
        )

        mock_triggered = Mock()
        widget.triggered.connect(mock_triggered)

        with patch("buzz.widgets.transcriber.file_transcriber_widget.show_model_download_error_dialog") as mock_err, \
             patch.object(widget, "save_preferences"):
            widget.on_model_loaded("")
            mock_err.assert_not_called()
            mock_triggered.assert_called_once()


def test_saved_mms_language_is_shown(qtbot):
    options = TranscriptionOptions(
        model=TranscriptionModel(model_type=ModelType.HUGGING_FACE, hugging_face_model_id="facebook/mms-1b-all"),
        language="vie",
    )
    widget = TranscriptionOptionsGroupBox(default_transcription_options=options)
    qtbot.addWidget(widget)
    assert widget.mms_language_line_edit.language() == options.language == "vie"


def test_switching_to_mms_maps_current_language_and_keeps_mms_edit(qtbot):
    options = TranscriptionOptions(model=TranscriptionModel(model_type=ModelType.WHISPER), language="vi")
    widget = TranscriptionOptionsGroupBox(default_transcription_options=options)
    qtbot.addWidget(widget)

    widget.on_model_type_changed(ModelType.HUGGING_FACE)
    widget.on_hugging_face_model_changed("facebook/mms-1b-all")
    assert widget.mms_language_line_edit.language() == options.language == "vie"

    widget.mms_language_line_edit.setText("fra")
    widget.on_model_type_changed(ModelType.WHISPER)
    assert options.language == "vi"
    widget.on_model_type_changed(ModelType.HUGGING_FACE)
    assert widget.mms_language_line_edit.language() == options.language == "fra"
