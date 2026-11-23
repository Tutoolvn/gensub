from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from buzz.locale import _
from buzz.model_loader import ModelType
from buzz.transcriber.transcriber import (
    FileTranscriptionOptions,
    OutputFormat,
    TranscriptionOptions,
)
from buzz.widgets.theme import COLORS, short_model_display_name, svg_pixmap
from buzz.widgets.transcriber.transcription_options_group_box import (
    TranscriptionOptionsGroupBox,
)


class ExportFormatCard(QFrame):
    """Clickable export format option card (SRT / VTT / TXT) matching Screen 3."""

    toggled = pyqtSignal(bool)

    def __init__(
        self,
        title: str,
        description: str,
        checked: bool = False,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("formatCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        self.checkbox = QCheckBox(self)
        self.checkbox.setObjectName("gensubCheck")
        self.checkbox.setChecked(checked)
        self.checkbox.toggled.connect(self._on_toggled)
        layout.addWidget(self.checkbox, 0, Qt.AlignmentFlag.AlignTop)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(2)

        self.title_label = QLabel(title, self)
        self.title_label.setObjectName("formatCardTitle")
        self.title_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        text_col.addWidget(self.title_label)

        self.desc_label = QLabel(description, self)
        self.desc_label.setObjectName("formatCardDesc")
        self.desc_label.setWordWrap(True)
        self.desc_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        text_col.addWidget(self.desc_label)

        layout.addLayout(text_col, 1)
        self._apply_checked_property(checked)

    def _on_toggled(self, checked: bool) -> None:
        self._apply_checked_property(checked)
        self.toggled.emit(checked)

    def _apply_checked_property(self, checked: bool) -> None:
        self.setProperty("checked", checked)
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.checkbox.toggle()
            event.accept()
            return
        super().mousePressEvent(event)


class AdvancedToggleHeader(QToolButton):
    """Full-width collapsible header showing 'Advanced options', current model name, and chevron."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("advancedToggle")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(45)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 0, 12, 0)
        layout.setSpacing(8)

        self.icon_label = QLabel(self)
        self.icon_label.setFixedSize(16, 16)
        self.icon_label.setPixmap(svg_pixmap("sliders", COLORS["green"], 16))
        self.icon_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(self.icon_label)

        self.title_label = QLabel(_("Advanced options"), self)
        self.title_label.setObjectName("advancedTitle")
        self.setAccessibleName(self.title_label.text())
        self.title_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(self.title_label)

        layout.addStretch(1)

        self.model_summary_label = QLabel("", self)
        self.model_summary_label.setObjectName("advancedModel")
        self.model_summary_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(self.model_summary_label)

        self.chevron_label = QLabel(self)
        self.chevron_label.setFixedSize(16, 16)
        self.chevron_label.setPixmap(svg_pixmap("down", COLORS["muted"], 16))
        self.chevron_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(self.chevron_label)

        self.toggled.connect(self._update_chevron)

    def set_model_summary(self, name: str) -> None:
        self.model_summary_label.setText(name)
        self.setAccessibleDescription(name)

    def _update_chevron(self, expanded: bool) -> None:
        self.chevron_label.setPixmap(
            svg_pixmap("up" if expanded else "down", COLORS["muted"], 16)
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
        layout.setSpacing(0)

        # Primary row: Language + Task segmented control
        self.transcription_options_group_box = TranscriptionOptionsGroupBox(
            default_transcription_options=self.transcription_options,
            compact_file_mode=True,
            parent=self,
        )
        self.transcription_options_group_box.transcription_options_changed.connect(
            self.on_transcription_options_changed
        )
        layout.addWidget(self.transcription_options_group_box)

        layout.addSpacing(18)

        # Export subtitles section — visible upfront (SRT / VTT / TXT)
        export_label = QLabel(_("Export subtitles"), self)
        export_label.setObjectName("fieldLabel")
        layout.addWidget(export_label)
        layout.addSpacing(7)

        formats_row = QHBoxLayout()
        formats_row.setContentsMargins(0, 0, 0, 0)
        formats_row.setSpacing(9)

        self.format_cards: dict[OutputFormat, ExportFormatCard] = {}
        format_specs = (
            (OutputFormat.SRT, "SRT", _("Video subtitles")),
            (OutputFormat.VTT, "VTT", _("Web subtitles")),
            (OutputFormat.TXT, "TXT", _("Plain text")),
        )
        for output_format, title, desc in format_specs:
            card = ExportFormatCard(
                title=title,
                description=desc,
                checked=output_format in self.file_transcription_options.output_formats,
                parent=self,
            )
            card.toggled.connect(self._make_format_toggled_callback(output_format))
            self.format_cards[output_format] = card
            formats_row.addWidget(card, 1)

        layout.addLayout(formats_row)
        layout.addSpacing(14)

        # Collapsible Advanced options card
        advanced_box = QFrame(self)
        advanced_box.setObjectName("advancedBox")
        advanced_box_layout = QVBoxLayout(advanced_box)
        advanced_box_layout.setContentsMargins(0, 0, 0, 0)
        advanced_box_layout.setSpacing(0)

        self.advanced_toggle_button = AdvancedToggleHeader(advanced_box)
        self.advanced_toggle_button.toggled.connect(self.on_toggle_advanced)
        advanced_box_layout.addWidget(self.advanced_toggle_button)

        self.advanced_container = QFrame(advanced_box)
        self.advanced_container.setObjectName("advancedContent")
        self.advanced_container_layout = QVBoxLayout(self.advanced_container)
        self.advanced_container_layout.setContentsMargins(12, 11, 12, 12)
        self.advanced_container_layout.setSpacing(10)

        # 1. Model options from group box
        if self.transcription_options_group_box.advanced_container is not None:
            self.advanced_container_layout.addWidget(
                self.transcription_options_group_box.advanced_container
            )

        # 2. Detailed audio options
        toggles_row = QHBoxLayout()
        toggles_row.setContentsMargins(0, 0, 0, 0)
        toggles_row.setSpacing(16)

        self.word_level_timings_checkbox = QCheckBox(
            _("Word-level timings"), self.advanced_container
        )
        self.word_level_timings_checkbox.setObjectName("gensubCheck")
        self.word_level_timings_checkbox.setChecked(
            self.transcription_options.word_level_timings
        )
        self.word_level_timings_checkbox.stateChanged.connect(
            self.on_word_level_timings_changed
        )
        toggles_row.addWidget(self.word_level_timings_checkbox)

        self.extract_speech_checkbox = QCheckBox(
            _("Extract speech"), self.advanced_container
        )
        self.extract_speech_checkbox.setObjectName("gensubCheck")
        self.extract_speech_checkbox.setChecked(
            self.transcription_options.extract_speech
        )
        self.extract_speech_checkbox.stateChanged.connect(
            self.on_extract_speech_changed
        )
        toggles_row.addWidget(self.extract_speech_checkbox)
        toggles_row.addStretch(1)

        self.advanced_container_layout.addLayout(toggles_row)

        # Collapsed by default
        self.advanced_container.setVisible(False)
        advanced_box_layout.addWidget(self.advanced_container)

        layout.addWidget(advanced_box)
        self.setLayout(layout)

        self._refresh_model_summary()

        # An API model sends audio off the machine and needs a key: never hide it.
        if self.transcription_options.model.model_type == ModelType.OPEN_AI_WHISPER_API:
            self.advanced_toggle_button.setChecked(True)

    def _refresh_model_summary(self) -> None:
        model = self.transcription_options.model
        summary = short_model_display_name(
            model.model_type,
            model.whisper_model_size,
            model.hugging_face_model_id,
        )
        self.advanced_toggle_button.set_model_summary(summary)

    def on_toggle_advanced(self, expanded: bool):
        self.advanced_container.setVisible(expanded)
        win = self.window()
        if win is not None and win.property("_gensub_auto_adjust"):
            win.adjustSize()

    def focus_model_id(self):
        self.advanced_toggle_button.setChecked(True)
        self.transcription_options_group_box.hugging_face_search_line_edit.setFocus()

    def on_transcription_options_changed(
        self, transcription_options: TranscriptionOptions
    ):
        self.transcription_options = transcription_options
        self._refresh_model_summary()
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

    def _make_format_toggled_callback(self, output_format: OutputFormat):
        def on_toggled(checked: bool):
            if checked:
                self.file_transcription_options.output_formats.add(output_format)
            else:
                self.file_transcription_options.output_formats.discard(output_format)
            self.transcription_options_changed.emit(
                (self.transcription_options, self.file_transcription_options)
            )

        return on_toggled
