from typing import Optional

from PyQt6.QtCore import pyqtSignal, Qt
from PyQt6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QCheckBox,
    QFormLayout,
    QHBoxLayout,
    QPushButton,
)

from buzz.locale import _
from buzz.model_loader import ModelType
from buzz.transcriber.transcriber import (
    TranscriptionOptions,
    FileTranscriptionOptions,
    OutputFormat,
)
from buzz.widgets.transcriber.transcription_options_group_box import (
    TranscriptionOptionsGroupBox,
)


class FileTranscriptionFormWidget(QWidget):
    openai_access_token_changed = pyqtSignal(str)
    transcription_options_changed = pyqtSignal(tuple)

    def __init__(
        self,
        transcription_options: TranscriptionOptions,
        file_transcription_options: FileTranscriptionOptions,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)

        self.transcription_options = transcription_options
        self.file_transcription_options = file_transcription_options

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        # Primary options (Task, Language) in compact mode
        self.transcription_options_group_box = TranscriptionOptionsGroupBox(
            default_transcription_options=self.transcription_options,
            compact_file_mode=True,
            parent=self,
        )
        self.transcription_options_group_box.transcription_options_changed.connect(
            self.on_transcription_options_changed
        )
        layout.addWidget(self.transcription_options_group_box)

        # Toggle button for Advanced options
        self.advanced_toggle_button = QPushButton("▶ " + _("Advanced options"), self)
        self.advanced_toggle_button.setCheckable(True)
        self.advanced_toggle_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.advanced_toggle_button.setStyleSheet("""
            QPushButton {
                text-align: left;
                padding: 6px 12px;
                color: palette(button-text);
                font-weight: 600;
                border: 1px solid palette(mid);
                border-radius: 6px;
                background-color: palette(button);
            }
            QPushButton:hover {
                background-color: palette(midlight);
            }
            QPushButton:pressed {
                background-color: palette(mid);
            }
            QPushButton:focus {
                border: 2px solid palette(window-text);
                padding: 5px 11px;
            }
        """)
        self.advanced_toggle_button.toggled.connect(self.on_toggle_advanced)
        layout.addWidget(self.advanced_toggle_button)

        # Collapsible advanced section
        self.advanced_container = QWidget(self)
        self.advanced_container_layout = QVBoxLayout(self.advanced_container)
        self.advanced_container_layout.setContentsMargins(4, 4, 4, 4)
        self.advanced_container_layout.setSpacing(10)

        # 1. Add model options from group box
        if self.transcription_options_group_box.advanced_container is not None:
            self.advanced_container_layout.addWidget(
                self.transcription_options_group_box.advanced_container
            )

        # 2. Add detailed audio and export options
        self.word_level_timings_checkbox = QCheckBox(_("Word-level timings"))
        self.word_level_timings_checkbox.setChecked(
            self.transcription_options.word_level_timings
        )
        self.word_level_timings_checkbox.stateChanged.connect(
            self.on_word_level_timings_changed
        )

        self.extract_speech_checkbox = QCheckBox(_("Extract speech"))
        self.extract_speech_checkbox.setChecked(
            self.transcription_options.extract_speech
        )
        self.extract_speech_checkbox.stateChanged.connect(
            self.on_extract_speech_changed
        )

        file_transcription_layout = QFormLayout()

        export_format_layout = QHBoxLayout()
        for output_format in OutputFormat:
            export_format_checkbox = QCheckBox(
                f"{output_format.value.upper()}", parent=self
            )
            export_format_checkbox.setChecked(
                output_format in self.file_transcription_options.output_formats
            )
            export_format_checkbox.stateChanged.connect(
                self.get_on_checkbox_state_changed_callback(output_format)
            )
            export_format_layout.addWidget(export_format_checkbox)

        file_transcription_layout.addRow(_("Export:"), export_format_layout)
        file_transcription_layout.addRow("", self.word_level_timings_checkbox)
        file_transcription_layout.addRow("", self.extract_speech_checkbox)

        self.advanced_container_layout.addLayout(file_transcription_layout)

        # Collapsed by default
        self.advanced_container.setVisible(False)
        layout.addWidget(self.advanced_container)

        self.setLayout(layout)

        # An API model sends audio off the machine and needs a key: never hide it.
        if self.transcription_options.model.model_type == ModelType.OPEN_AI_WHISPER_API:
            self.advanced_toggle_button.setChecked(True)

    def on_toggle_advanced(self, expanded: bool):
        self.advanced_container.setVisible(expanded)
        self.advanced_toggle_button.setText(
            ("▼ " if expanded else "▶ ") + _("Advanced options")
        )
        if self.window():
            self.window().adjustSize()

    def focus_model_id(self):
        self.advanced_toggle_button.setChecked(True)
        self.transcription_options_group_box.hugging_face_search_line_edit.setFocus()

    def on_transcription_options_changed(
        self, transcription_options: TranscriptionOptions
    ):
        self.transcription_options = transcription_options
        self.transcription_options_changed.emit(
            (self.transcription_options, self.file_transcription_options)
        )
        if self.transcription_options.openai_access_token != "":
            self.openai_access_token_changed.emit(
                self.transcription_options.openai_access_token
            )

    def on_word_level_timings_changed(self, value: int):
        self.transcription_options.word_level_timings = (
            value == Qt.CheckState.Checked.value
        )

        self.transcription_options_changed.emit(
            (self.transcription_options, self.file_transcription_options)
        )

    def on_extract_speech_changed(self, value: int):
        self.transcription_options.extract_speech = (
            value == Qt.CheckState.Checked.value
        )

        self.transcription_options_changed.emit(
            (self.transcription_options, self.file_transcription_options)
        )

    def get_on_checkbox_state_changed_callback(self, output_format: OutputFormat):
        def on_checkbox_state_changed(state: int):
            if state == Qt.CheckState.Checked.value:
                self.file_transcription_options.output_formats.add(output_format)
            elif state == Qt.CheckState.Unchecked.value:
                self.file_transcription_options.output_formats.remove(output_format)

            self.transcription_options_changed.emit(
                (self.transcription_options, self.file_transcription_options)
            )

        return on_checkbox_state_changed
