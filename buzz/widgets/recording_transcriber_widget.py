import csv
import datetime
import enum
import io
import logging
import os
import re
import time
from enum import auto
from typing import Any, List, Optional, Tuple

import requests
from PyQt6.QtCore import QSignalBlocker, QSize, Qt, QThread, QThreadPool, QTimer, pyqtSignal
from PyQt6.QtGui import QCloseEvent, QColor, QFont, QTextCursor
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from buzz.dialogs import show_model_download_error_dialog
from buzz.locale import _, default_transcription_language
from buzz.model_loader import (
    ModelDownloader,
    ModelType,
    TranscriptionModel,
    WhisperModelSize,
)
from buzz.recording import RecordingAmplitudeListener
from buzz.settings.recording_transcriber_mode import RecordingTranscriberMode
from buzz.settings.settings import Settings
from buzz.sounddevice_compat import sounddevice
from buzz.store.keyring_store import Key, get_password
from buzz.transcriber.recording_transcriber import RecordingTranscriber
from buzz.transcriber.transcriber import (
    TASK_LABEL_TRANSLATIONS,
    Task,
    TranscriptionOptions,
)
from buzz.translator import Translator
from buzz.widgets.audio_devices_combo_box import AudioDevicesComboBox
from buzz.widgets.audio_meter_widget import AudioMeterWidget
from buzz.widgets.live_transcript_view import (
    ColorSwatchButton,
    LiveSegment,
    LiveTranscriptListView,
)
from buzz.widgets.model_download_progress_dialog import ModelDownloadProgressDialog
from buzz.widgets.presentation_window import PresentationWindow
from buzz.widgets.record_button import RecordButton
from buzz.widgets.text_display_box import TextDisplayBox
from buzz.widgets.theme import (
    COLORS,
    app_icon,
    ensure_widget_theme,
    format_model_size_label,
    format_timestamp_hms,
    svg_icon,
    svg_pixmap,
)
from buzz.widgets.transcriber.file_transcriber_widget import api_processing_notice
from buzz.widgets.transcriber.file_transcription_form_widget import AdvancedToggleHeader
from buzz.widgets.transcriber.transcription_options_group_box import (
    TranscriptionOptionsGroupBox,
)

REAL_CHARS_REGEX = re.compile(r"\w")
NO_SPACE_BETWEEN_SENTENCES = re.compile(r"([.!?。！？])([A-Z])")

_PRESENTATION_THEME_PRESETS = {
    "light": (COLORS["ink"], COLORS["paper"]),
    "dark": (COLORS["paper"], COLORS["ink"]),
}


class _ElidedDeviceLabel(QLabel):
    """Single-line label that displays full device name when space permits and elides gracefully when tight."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._full_text = ""
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

    def set_full_text(self, text: str) -> None:
        self._full_text = text
        self.setToolTip(text)
        self.setText(text)
        self.updateGeometry()
        self._update_elided()

    def sizeHint(self) -> QSize:
        if self._full_text:
            fm = self.fontMetrics()
            return QSize(min(300, fm.horizontalAdvance(self._full_text) + 4), fm.height() + 2)
        return super().sizeHint()

    def minimumSizeHint(self) -> QSize:
        return QSize(60, self.fontMetrics().height() + 2)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_elided()

    def _update_elided(self) -> None:
        avail = self.contentsRect().width()
        full_w = self.fontMetrics().horizontalAdvance(self._full_text)
        if avail > 20 and full_w > avail:
            self.setText(
                self.fontMetrics().elidedText(
                    self._full_text, Qt.TextElideMode.ElideRight, avail
                )
            )
        else:
            self.setText(self._full_text)


class RecordingTranscriberWidget(QWidget):
    current_status: "RecordingStatus"
    transcription_options: TranscriptionOptions
    selected_device_id: Optional[int]
    model_download_progress_dialog: Optional[ModelDownloadProgressDialog] = None
    transcriber: Optional[RecordingTranscriber] = None
    model_loader: Optional[ModelDownloader] = None
    transcription_thread: Optional[QThread] = None
    recording_amplitude_listener: Optional[RecordingAmplitudeListener] = None
    device_sample_rate: Optional[int] = None

    transcription_stopped = pyqtSignal()

    class RecordingStatus(enum.Enum):
        STOPPED = auto()
        RECORDING = auto()

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        flags: Optional[Qt.WindowType] = None,
        custom_sounddevice: Optional[Any] = None,
    ) -> None:
        super().__init__(parent)
        ensure_widget_theme(self)
        self.setObjectName("liveRecordWindow")
        self.setWindowIcon(app_icon())
        self.sounddevice = custom_sounddevice or sounddevice

        self._init_environment(flags)
        self._init_state()
        model_types, default_language = self._load_settings()
        self._build_transcription_options(model_types, default_language)
        self._create_ui_widgets(model_types)
        self._build_layout()

    def _init_environment(self, flags: Optional[Qt.WindowType]) -> None:
        self.upload_url = os.getenv("BUZZ_UPLOAD_URL", "")
        if flags is not None:
            self.setWindowFlags(flags)

    def _init_state(self) -> None:
        self.translation_thread = None
        self.translator = None
        self.transcripts: List[str] = []
        self.translations: List[str] = []
        self._transcript_chunk_timestamps: List[int] = []
        self._recording_started_monotonic: Optional[float] = None
        self._elapsed_seconds: int = 0
        self._has_recorded_session: bool = False
        self._syncing_plain_text: bool = False
        self._pending_text_size: Optional[int] = None

        self.current_status = self.RecordingStatus.STOPPED
        self.setWindowTitle(_("Live Recording"))

        self._recording_timer = QTimer(self)
        self._recording_timer.setInterval(1000)
        self._recording_timer.timeout.connect(self._on_recording_timer_tick)

        self._text_size_save_timer = QTimer(self)
        self._text_size_save_timer.setSingleShot(True)
        self._text_size_save_timer.setInterval(100)
        self._text_size_save_timer.timeout.connect(self._commit_text_size_setting)

    def _load_settings(self) -> tuple[list[ModelType], str]:
        self.settings = Settings()
        self.transcriber_mode = list(RecordingTranscriberMode)[
            self.settings.value(key=Settings.Key.RECORDING_TRANSCRIBER_MODE, default_value=0)
        ]

        default_language = self.settings.value(
            key=Settings.Key.RECORDING_TRANSCRIBER_LANGUAGE,
            default_value=default_transcription_language(),
        )

        model_types = [
            model_type for model_type in ModelType if model_type.is_available()
        ]
        return model_types, default_language

    def _build_transcription_options(
        self, model_types: list[ModelType], default_language: str
    ) -> None:
        task = self.settings.value(Settings.Key.RECORDING_TRANSCRIBER_TASK, Task.TRANSCRIBE)
        default_model = TranscriptionModel.default(for_translation=task == Task.TRANSLATE)
        if model_types and default_model.model_type not in model_types:
            default_model = TranscriptionModel(model_type=model_types[0])
        model_key = Settings.Key.RECORDING_TRANSCRIBER_MODEL
        selected_model = self.settings.value(
            key=model_key,
            default_value=default_model,
        )
        use_default_model = not self.settings.settings.contains(model_key.value)
        if selected_model is None or selected_model.model_type not in model_types:
            selected_model = default_model
            use_default_model = True
        openai_access_token = get_password(key=Key.OPENAI_API_KEY)

        self.transcription_options = TranscriptionOptions(
            model=selected_model,
            task=task,
            language=default_language if default_language != "" else None,
            use_default_model=use_default_model,
            use_default_language=not self.settings.settings.contains(
                Settings.Key.RECORDING_TRANSCRIBER_LANGUAGE.value
            ),
            openai_access_token=openai_access_token,
            initial_prompt=self.settings.value(
                key=Settings.Key.RECORDING_TRANSCRIBER_INITIAL_PROMPT, default_value=""
            ),
            word_level_timings=False,
            enable_llm_translation=self.settings.value(
                key=Settings.Key.RECORDING_TRANSCRIBER_ENABLE_LLM_TRANSLATION,
                default_value=False,
            ),
            llm_model=self.settings.value(
                key=Settings.Key.RECORDING_TRANSCRIBER_LLM_MODEL, default_value=""
            ),
            llm_prompt=self.settings.value(
                key=Settings.Key.RECORDING_TRANSCRIBER_LLM_PROMPT, default_value=""
            ),
            silence_threshold=self.settings.value(
                key=Settings.Key.RECORDING_TRANSCRIBER_SILENCE_THRESHOLD,
                default_value=0.0025,
            ),
            line_separator=self.settings.value(
                key=Settings.Key.RECORDING_TRANSCRIBER_LINE_SEPARATOR,
                default_value="\n\n",
            ),
            transcription_step=self.settings.value(
                key=Settings.Key.RECORDING_TRANSCRIBER_TRANSCRIPTION_STEP,
                default_value=3.5,
            ),
        )

    def _create_ui_widgets(self, model_types: list[ModelType]) -> None:
        self.audio_devices_combo_box = AudioDevicesComboBox(self)
        self.audio_devices_combo_box.setObjectName("liveCombo")
        self.audio_devices_combo_box.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.audio_devices_combo_box.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.audio_devices_combo_box.device_changed.connect(self.on_device_changed)
        self.selected_device_id = self.audio_devices_combo_box.get_default_device_id()

        self.microphone_label = QLabel(_("Microphone"), self)
        self.microphone_label.setObjectName("liveMicLabel")

        self.record_button = RecordButton(self)
        self.record_button.clicked.connect(self.on_record_button_clicked)

        # Canonical plain-text buffer (no timestamps) kept in sync with visual segment list
        self.transcription_text_box = TextDisplayBox(self)
        self.transcription_text_box.setPlaceholderText(_("Click Record to begin..."))
        self.transcription_text_box.textChanged.connect(self._on_plain_text_box_changed)
        self.transcription_text_box.hide()

        self.translation_text_box = TextDisplayBox(self)
        self.translation_text_box.setObjectName("liveTranslationBody")
        self.translation_text_box.setPlaceholderText(_("Waiting for AI translation..."))

        self.transcription_options_group_box = TranscriptionOptionsGroupBox(
            default_transcription_options=self.transcription_options,
            model_types=model_types,
            parent=self,
            show_recording_settings=True,
            compact_file_mode=True,
        )
        self.transcription_options_group_box.transcription_options_changed.connect(
            self.on_transcription_options_changed
        )
        self.transcription_options_group_box.advanced_settings_dialog.recording_mode_changed.connect(
            self.on_recording_mode_changed
        )
        self.transcription_options_group_box.advanced_settings_dialog.hide_unconfirmed_changed.connect(
            self.on_hide_unconfirmed_changed
        )
        self.transcription_options_group_box.advanced_settings_button.setObjectName(
            "liveCompactButton"
        )
        self.transcription_options_group_box.advanced_settings_button.setCursor(
            Qt.CursorShape.PointingHandCursor
        )

        self.audio_meter_widget = AudioMeterWidget(self)
        self.audio_meter_widget.stats_changed.connect(self._on_meter_stats_changed)

        self.reset_transcriber_controls()

    def _build_layout(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)

        # Tier 1: Compact config summary strip + expandable setup card
        self.config_strip = self._create_config_strip()
        self.config_strip.hide()
        layout.addWidget(self.config_strip)

        self.setup_card = self._create_setup_card()
        layout.addWidget(self.setup_card)

        # Tier 2: Transcript card (+ Presentation bar + AI translation pane + Footer)
        self.presentation_window: Optional[PresentationWindow] = None
        self.presentation_options_bar = self.create_presentation_options_bar()
        self.presentation_options_bar.hide()

        self.transcript_card = self._create_transcript_card()
        layout.addWidget(self.transcript_card, 1)

        # Tier 3: Bottom recorder control bar
        self.copy_actions_bar = self.create_copy_actions_bar()
        self.copy_actions_bar.hide()

        self.recorder_bar = self._create_recorder_bar()
        layout.addWidget(self.recorder_bar)

        self.setLayout(layout)
        self.resize(760, 640)
        self.setMinimumSize(680, 540)

        self._init_export_settings()
        self._sync_translation_pane_visibility()
        self._refresh_config_summary()
        self._refresh_offline_notice()
        self._refresh_header_and_footer()
        self.reset_recording_amplitude_listener()

    def _make_meta_dot(self, parent: QWidget) -> QLabel:
        dot = QLabel(parent)
        dot.setObjectName("liveMetaDot")
        dot.setFixedSize(3, 3)
        return dot

    def _create_config_strip(self) -> QFrame:
        strip = QFrame(self)
        strip.setObjectName("liveConfigStrip")
        strip.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        row = QHBoxLayout(strip)
        row.setContentsMargins(12, 6, 12, 6)
        row.setSpacing(10)

        summary_row = QHBoxLayout()
        summary_row.setContentsMargins(0, 0, 0, 0)
        summary_row.setSpacing(7)

        mic_icon = QLabel(strip)
        mic_icon.setFixedSize(15, 15)
        mic_icon.setPixmap(svg_pixmap("mic", COLORS["green"], 15))
        summary_row.addWidget(mic_icon)

        self.config_device_label = _ElidedDeviceLabel(strip)
        self.config_device_label.setObjectName("liveConfigDevice")
        summary_row.addWidget(self.config_device_label)

        summary_row.addWidget(self._make_meta_dot(strip))
        self.config_lang_label = QLabel("", strip)
        self.config_lang_label.setObjectName("liveConfigMeta")
        summary_row.addWidget(self.config_lang_label)

        summary_row.addWidget(self._make_meta_dot(strip))
        self.config_task_label = QLabel("", strip)
        self.config_task_label.setObjectName("liveConfigMeta")
        summary_row.addWidget(self.config_task_label)

        summary_row.addWidget(self._make_meta_dot(strip))
        self.config_model_label = QLabel("", strip)
        self.config_model_label.setObjectName("liveConfigMeta")
        summary_row.addWidget(self.config_model_label)
        summary_row.addStretch(1)

        row.addLayout(summary_row, 1)

        # Right side: Locked note (recording) or Setup toggle button (stopped)
        self.lock_note_widget = QWidget(strip)
        lock_layout = QHBoxLayout(self.lock_note_widget)
        lock_layout.setContentsMargins(0, 0, 0, 0)
        lock_layout.setSpacing(5)
        lock_icon = QLabel(self.lock_note_widget)
        lock_icon.setFixedSize(12, 12)
        lock_icon.setPixmap(svg_pixmap("lock", COLORS["muted"], 12))
        lock_layout.addWidget(lock_icon)
        lock_label = QLabel(_("Locked while recording"), self.lock_note_widget)
        lock_label.setObjectName("liveLockNote")
        lock_layout.addWidget(lock_label)
        row.addWidget(self.lock_note_widget)

        self.setup_toggle_button = QPushButton(_("Setup"), strip)
        self.setup_toggle_button.setObjectName("liveSubtleButton")
        self.setup_toggle_button.setCheckable(True)
        self.setup_toggle_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setup_toggle_button.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.setup_toggle_button.setIcon(svg_icon("down", COLORS["muted"], 12))
        self.setup_toggle_button.setIconSize(QSize(12, 12))
        self.setup_toggle_button.toggled.connect(self._on_setup_toggled)
        self.setup_toggle_button.hide()
        row.addWidget(self.setup_toggle_button)

        return strip

    def _create_setup_card(self) -> QFrame:
        card = QFrame(self)
        card.setObjectName("liveSetupCard")
        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(15, 13, 15, 13)
        card_layout.setSpacing(11)

        # Row 1: Microphone selector
        mic_row = QHBoxLayout()
        mic_row.setContentsMargins(0, 0, 0, 0)
        mic_row.setSpacing(10)

        mic_label_box = QHBoxLayout()
        mic_label_box.setContentsMargins(0, 0, 0, 0)
        mic_label_box.setSpacing(9)

        mic_tile = QLabel(card)
        mic_tile.setObjectName("liveMicTile")
        mic_tile.setFixedSize(34, 34)
        mic_tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mic_tile.setPixmap(svg_pixmap("mic", COLORS["green"], 18))
        mic_label_box.addWidget(mic_tile)

        self.microphone_label.setParent(card)
        mic_label_box.addWidget(self.microphone_label)
        mic_row.addLayout(mic_label_box)

        self.audio_devices_combo_box.setParent(card)
        mic_row.addWidget(self.audio_devices_combo_box, 1)
        card_layout.addLayout(mic_row)

        # Row 2: Language + Task segmented control (reusing TranscriptionOptionsGroupBox)
        self.transcription_options_group_box.setParent(card)
        card_layout.addWidget(self.transcription_options_group_box)

        # Row 3: Collapsible Advanced options bar
        advanced_box = QFrame(card)
        advanced_box.setObjectName("advancedBox")
        advanced_box_layout = QVBoxLayout(advanced_box)
        advanced_box_layout.setContentsMargins(0, 0, 0, 0)
        advanced_box_layout.setSpacing(0)

        self.advanced_toggle_button = AdvancedToggleHeader(advanced_box)
        self.advanced_toggle_button.setFixedHeight(40)
        self.advanced_toggle_button.toggled.connect(self._on_toggle_advanced)
        advanced_box_layout.addWidget(self.advanced_toggle_button)

        self.advanced_container = QFrame(advanced_box)
        self.advanced_container.setObjectName("advancedContent")
        adv_layout = QVBoxLayout(self.advanced_container)
        adv_layout.setContentsMargins(12, 10, 12, 10)
        adv_layout.setSpacing(8)

        if self.transcription_options_group_box.advanced_container is not None:
            adv_layout.addWidget(self.transcription_options_group_box.advanced_container)

        ai_row = QHBoxLayout()
        ai_row.setContentsMargins(0, 2, 0, 0)
        ai_row.setSpacing(10)

        self.ai_translate_checkbox = QCheckBox(
            _("Translate with AI"), self.advanced_container
        )
        self.ai_translate_checkbox.setObjectName("gensubCheck")
        self.ai_translate_checkbox.setChecked(
            self.transcription_options.enable_llm_translation
        )
        self.ai_translate_checkbox.toggled.connect(self._on_inline_ai_translate_toggled)
        ai_row.addWidget(self.ai_translate_checkbox)
        ai_row.addStretch(1)
        adv_layout.addLayout(ai_row)

        self.advanced_container.setVisible(False)
        advanced_box_layout.addWidget(self.advanced_container)
        card_layout.addWidget(advanced_box)

        if self.transcription_options.model.model_type == ModelType.OPEN_AI_WHISPER_API:
            self.advanced_toggle_button.setChecked(True)

        return card

    def _create_transcript_card(self) -> QFrame:
        card = QFrame(self)
        card.setObjectName("liveTranscriptCard")
        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(0, 0, 0, 0)
        card_layout.setSpacing(0)

        # Card Header
        head = QFrame(card)
        head.setObjectName("liveCardHead")
        head_layout = QHBoxLayout(head)
        head_layout.setContentsMargins(15, 0, 15, 0)
        head_layout.setSpacing(9)

        card_title = QLabel(_("Transcript"), head)
        card_title.setObjectName("liveCardTitle")
        head_layout.addWidget(card_title)

        self.status_pill = QFrame(head)
        self.status_pill.setObjectName("liveStatusPill")
        self.status_pill.setFixedHeight(23)
        self.status_pill.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
        )
        pill_layout = QHBoxLayout(self.status_pill)
        pill_layout.setContentsMargins(8, 0, 8, 0)
        pill_layout.setSpacing(6)

        self.status_pill_icon = QLabel(self.status_pill)
        self.status_pill_icon.setFixedSize(12, 12)
        self.status_pill_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pill_layout.addWidget(self.status_pill_icon, 0, Qt.AlignmentFlag.AlignVCenter)

        self.status_pill_text = QLabel("", self.status_pill)
        self.status_pill_text.setObjectName("liveStatusPillText")
        pill_layout.addWidget(self.status_pill_text, 0, Qt.AlignmentFlag.AlignVCenter)
        self.status_pill.hide()
        head_layout.addWidget(self.status_pill, 0, Qt.AlignmentFlag.AlignVCenter)

        head_layout.addStretch(1)

        self.card_meta_label = QLabel(_("No content yet"), head)
        self.card_meta_label.setObjectName("liveCardMeta")
        head_layout.addWidget(self.card_meta_label)

        card_layout.addWidget(head)

        # Presentation Bar (visible while recording)
        self.presentation_options_bar.setParent(card)
        card_layout.addWidget(self.presentation_options_bar)

        # Splitter holding transcript stack + optional AI translation pane
        self.transcript_splitter = QSplitter(Qt.Orientation.Vertical, card)
        self.transcript_splitter.setObjectName("liveTranscriptSplitter")
        self.transcript_splitter.setChildrenCollapsible(False)
        self.transcript_splitter.setHandleWidth(2)

        self.transcript_stack = QStackedWidget(self.transcript_splitter)
        self.empty_state_widget = self._create_empty_state(self.transcript_stack)
        self.live_transcript_view = LiveTranscriptListView(self.transcript_stack)
        self.transcript_stack.addWidget(self.empty_state_widget)
        self.transcript_stack.addWidget(self.live_transcript_view)
        self.transcript_stack.setCurrentWidget(self.empty_state_widget)
        self.transcript_splitter.addWidget(self.transcript_stack)

        # AI Translation pane
        self.translation_pane = QFrame(self.transcript_splitter)
        self.translation_pane.setObjectName("liveTranslationPane")
        tr_layout = QVBoxLayout(self.translation_pane)
        tr_layout.setContentsMargins(0, 0, 0, 0)
        tr_layout.setSpacing(0)

        tr_head = QFrame(self.translation_pane)
        tr_head.setObjectName("liveTranslationHead")
        tr_head_layout = QHBoxLayout(tr_head)
        tr_head_layout.setContentsMargins(14, 0, 14, 0)
        tr_head_layout.setSpacing(6)

        tr_icon = QLabel(tr_head)
        tr_icon.setFixedSize(13, 13)
        tr_icon.setPixmap(svg_pixmap("translate", COLORS["green"], 13))
        tr_head_layout.addWidget(tr_icon)

        tr_title = QLabel(_("AI Translation"), tr_head)
        tr_title.setObjectName("liveTranslationTitle")
        tr_head_layout.addWidget(tr_title)

        tr_head_layout.addStretch(1)

        self.translation_meta_label = QLabel(_("Waiting for data"), tr_head)
        self.translation_meta_label.setObjectName("liveTranslationMeta")
        tr_head_layout.addWidget(self.translation_meta_label)

        tr_layout.addWidget(tr_head)

        self.translation_text_box.setParent(self.translation_pane)
        tr_layout.addWidget(self.translation_text_box, 1)

        self.transcript_splitter.addWidget(self.translation_pane)
        self.transcript_splitter.setStretchFactor(0, 3)
        self.transcript_splitter.setStretchFactor(1, 1)

        card_layout.addWidget(self.transcript_splitter, 1)

        # Footer (visible in Stopped state when segments exist)
        self.transcript_footer = QFrame(card)
        self.transcript_footer.setObjectName("liveTranscriptFoot")
        foot_layout = QHBoxLayout(self.transcript_footer)
        foot_layout.setContentsMargins(15, 0, 15, 0)
        foot_layout.setSpacing(6)

        foot_icon = QLabel(self.transcript_footer)
        foot_icon.setFixedSize(15, 15)
        foot_icon.setPixmap(svg_pixmap("shield", COLORS["green"], 15))
        foot_layout.addWidget(foot_icon)

        self.footer_note_label = QLabel(
            _("All text finalized on this device."), self.transcript_footer
        )
        self.footer_note_label.setObjectName("liveFootText")
        foot_layout.addWidget(self.footer_note_label)

        foot_layout.addStretch(1)

        self.footer_duration_label = QLabel("00:00:00", self.transcript_footer)
        self.footer_duration_label.setObjectName("liveFootDuration")
        foot_mono = QFont("Consolas")
        foot_mono.setPixelSize(12)
        self.footer_duration_label.setFont(foot_mono)
        foot_layout.addWidget(self.footer_duration_label)

        self.transcript_footer.hide()
        card_layout.addWidget(self.transcript_footer)

        return card

    def _create_empty_state(self, parent: QWidget) -> QWidget:
        empty = QWidget(parent)
        empty.setObjectName("liveEmptyState")
        layout = QVBoxLayout(empty)
        layout.setContentsMargins(36, 20, 36, 20)
        layout.setSpacing(0)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        icon_tile = QLabel(empty)
        icon_tile.setObjectName("liveEmptyIconTile")
        icon_tile.setFixedSize(50, 50)
        icon_tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_tile.setPixmap(svg_pixmap("mic", COLORS["green"], 24))
        layout.addWidget(icon_tile, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addSpacing(14)

        title = QLabel(_("Click Record to begin..."), empty)
        title.setObjectName("liveEmptyTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(title)
        layout.addSpacing(6)

        desc = QLabel(
            _("Speech from your microphone will appear as text in real time here."),
            empty,
        )
        desc.setObjectName("liveEmptyDesc")
        desc.setWordWrap(True)
        desc.setFixedWidth(410)
        desc.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum)
        desc.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(desc, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addSpacing(14)

        hint_frame = QFrame(empty)
        hint_frame.setObjectName("liveOfflineHint")
        hint_frame.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        hint_layout = QHBoxLayout(hint_frame)
        hint_layout.setContentsMargins(10, 5, 10, 5)
        hint_layout.setSpacing(6)

        hint_icon = QLabel(hint_frame)
        hint_icon.setFixedSize(15, 15)
        hint_icon.setPixmap(svg_pixmap("shield", COLORS["green"], 15))
        hint_layout.addWidget(hint_icon)

        self.offline_hint_label = QLabel(
            _("Processed directly on this device, no Internet required."),
            hint_frame,
        )
        self.offline_hint_label.setObjectName("liveOfflineHintText")
        hint_layout.addWidget(self.offline_hint_label)

        layout.addWidget(hint_frame, 0, Qt.AlignmentFlag.AlignHCenter)
        return empty

    def _create_recorder_bar(self) -> QFrame:
        bar = QFrame(self)
        bar.setObjectName("liveRecorderBar")
        bar.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        row = QHBoxLayout(bar)
        row.setContentsMargins(15, 10, 15, 10)
        row.setSpacing(14)

        # Left column: live AudioMeterWidget or Stopped summary
        self.recorder_left_stack = QStackedWidget(bar)
        self.recorder_left_stack.setFixedHeight(56)

        self.audio_meter_widget.setParent(self.recorder_left_stack)
        self.recorder_left_stack.addWidget(self.audio_meter_widget)

        self.done_summary_widget = QWidget(self.recorder_left_stack)
        done_col = QVBoxLayout(self.done_summary_widget)
        done_col.setContentsMargins(0, 5, 0, 3)
        done_col.setSpacing(6)

        done_top = QHBoxLayout()
        done_top.setContentsMargins(0, 0, 0, 0)
        done_top.setSpacing(7)

        done_clock = QLabel(self.done_summary_widget)
        done_clock.setFixedSize(15, 15)
        done_clock.setPixmap(svg_pixmap("clock", COLORS["green"], 15))
        done_top.addWidget(done_clock)

        done_text = QLabel(_("Recording duration:"), self.done_summary_widget)
        done_text.setObjectName("liveDoneLabel")
        done_top.addWidget(done_text)

        self.done_duration_label = QLabel("00:00:00", self.done_summary_widget)
        self.done_duration_label.setObjectName("liveDoneDuration")
        done_mono = QFont("Consolas")
        done_mono.setPixelSize(13)
        done_mono.setWeight(QFont.Weight.Bold)
        self.done_duration_label.setFont(done_mono)
        done_top.addWidget(self.done_duration_label)
        done_top.addStretch(1)
        done_col.addLayout(done_top)

        done_stats = QHBoxLayout()
        done_stats.setContentsMargins(0, 0, 0, 0)
        done_stats.setSpacing(4)

        avg_lbl = QLabel(f"{_('Average volume')}:", self.done_summary_widget)
        avg_lbl.setObjectName("liveStatLabel")
        done_stats.addWidget(avg_lbl)

        self.done_avg_value_label = QLabel("0.0000", self.done_summary_widget)
        self.done_avg_value_label.setObjectName("liveStatValue")
        done_stats.addWidget(self.done_avg_value_label)

        done_stats.addSpacing(10)

        q_lbl = QLabel(f"{_('Queue')}:", self.done_summary_widget)
        q_lbl.setObjectName("liveStatLabel")
        done_stats.addWidget(q_lbl)

        self.done_queue_value_label = QLabel("0", self.done_summary_widget)
        self.done_queue_value_label.setObjectName("liveStatValue")
        done_stats.addWidget(self.done_queue_value_label)
        done_stats.addStretch(1)
        done_col.addLayout(done_stats)

        self.recorder_left_stack.addWidget(self.done_summary_widget)
        self.recorder_left_stack.setCurrentWidget(self.audio_meter_widget)
        row.addWidget(self.recorder_left_stack, 1)

        # Middle: Live recording timer pill
        self.timer_pill = QFrame(bar)
        self.timer_pill.setObjectName("liveTimerPill")
        timer_layout = QHBoxLayout(self.timer_pill)
        timer_layout.setContentsMargins(13, 0, 13, 0)
        timer_layout.setSpacing(7)

        timer_icon = QLabel(self.timer_pill)
        timer_icon.setFixedSize(15, 15)
        timer_icon.setPixmap(svg_pixmap("clock", COLORS["orange"], 15))
        timer_layout.addWidget(timer_icon)

        self.timer_label = QLabel("00:00:00", self.timer_pill)
        self.timer_label.setObjectName("liveTimerText")
        timer_font = QFont("Consolas")
        timer_font.setPixelSize(15)
        timer_font.setWeight(QFont.Weight.Bold)
        self.timer_label.setFont(timer_font)
        timer_layout.addWidget(self.timer_label)

        self.timer_pill.hide()
        row.addWidget(self.timer_pill, 0, Qt.AlignmentFlag.AlignVCenter)

        # Right: Copy action + primary Record/Stop button
        actions_row = QHBoxLayout()
        actions_row.setContentsMargins(0, 0, 0, 0)
        actions_row.setSpacing(9)

        self.copy_actions_bar.setParent(bar)
        actions_row.addWidget(self.copy_actions_bar)

        self.record_button.setParent(bar)
        actions_row.addWidget(self.record_button)

        row.addLayout(actions_row)
        return bar

    def _init_export_settings(self) -> None:
        self._closing = False
        self._close_waiting_threads = []
        self.transcript_export_file = None
        self.translation_export_file = None
        self.export_file_type = "txt"
        self.export_max_entries = 0
        self.hide_unconfirmed = self.settings.value(
            Settings.Key.RECORDING_TRANSCRIBER_HIDE_UNCONFIRMED, True
        )
        self.export_enabled = self.settings.value(
            key=Settings.Key.RECORDING_TRANSCRIBER_EXPORT_ENABLED,
            default_value=False,
        )

    def create_presentation_options_bar(self) -> QWidget:
        """Create the presentation options bar widget embedded in the transcript card."""
        bar = QFrame(self)
        bar.setObjectName("livePresentBar")
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(10, 0, 10, 0)
        layout.setSpacing(5)

        self.show_presentation_button = QPushButton(
            svg_icon("monitor", COLORS["green"], 13),
            _("Open presentation"),
            bar,
        )
        self.show_presentation_button.setObjectName("liveCompactButton")
        self.show_presentation_button.setIconSize(QSize(13, 13))
        self.show_presentation_button.setMinimumWidth(116)
        self.show_presentation_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.show_presentation_button.setToolTip(_("Show in new window"))
        self.show_presentation_button.clicked.connect(
            self.on_show_presentation_clicked
        )
        layout.addWidget(self.show_presentation_button)

        sep = QFrame(bar)
        sep.setObjectName("liveBarSep")
        sep.setFixedSize(1, 20)
        layout.addWidget(sep)

        text_size_label = QLabel(_("Text Size"), bar)
        text_size_label.setObjectName("livePresentLabel")
        layout.addWidget(text_size_label)

        self.text_size_spinbox = QSpinBox(bar)
        self.text_size_spinbox.setObjectName("liveFontSpin")
        self.text_size_spinbox.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.text_size_spinbox.setRange(10, 100)
        saved_text_size = self.settings.value(
            Settings.Key.PRESENTATION_WINDOW_TEXT_SIZE,
            24,
            int,
        )
        self.text_size_spinbox.setValue(saved_text_size)
        self.text_size_spinbox.valueChanged.connect(self.on_text_size_changed)
        layout.addWidget(self.text_size_spinbox)

        theme_label = QLabel(_("Theme"), bar)
        theme_label.setObjectName("livePresentLabel")
        layout.addWidget(theme_label)

        self.theme_combo = QComboBox(bar)
        self.theme_combo.setObjectName("liveSmallCombo")
        self.theme_combo.addItems([_("Light"), _("Dark"), _("Custom")])
        saved_theme = self.settings.value(
            Settings.Key.PRESENTATION_WINDOW_THEME,
            "light",
        )
        theme_index = {"light": 0, "dark": 1, "custom": 2}.get(saved_theme, 0)
        self.theme_combo.setCurrentIndex(theme_index)
        self.theme_combo.currentIndexChanged.connect(self.on_theme_changed)
        layout.addWidget(self.theme_combo)

        fg_color, bg_color = self._resolved_presentation_swatch_colors(saved_theme)

        self.text_color_button = ColorSwatchButton(_("Text Color"), fg_color, bar)
        self.text_color_button.setToolTip(_("Text Color"))
        self.text_color_button.clicked.connect(self.on_text_color_clicked)
        layout.addWidget(self.text_color_button)

        self.bg_color_button = ColorSwatchButton(_("Background Color"), bg_color, bar)
        self.bg_color_button.setToolTip(_("Background Color"))
        self.bg_color_button.clicked.connect(self.on_bg_color_clicked)
        layout.addWidget(self.bg_color_button)

        layout.addStretch(1)

        self.fullscreen_button = QCheckBox(_("Fullscreen"), bar)
        self.fullscreen_button.setObjectName("liveFullCheck")
        self.fullscreen_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.fullscreen_button.setToolTip(_("Fullscreen"))
        self.fullscreen_button.clicked.connect(self.on_fullscreen_clicked)
        self.fullscreen_button.setEnabled(False)
        layout.addWidget(self.fullscreen_button)

        return bar

    def _resolved_presentation_swatch_colors(self, theme: str) -> tuple[str, str]:
        if theme in _PRESENTATION_THEME_PRESETS:
            return _PRESENTATION_THEME_PRESETS[theme]
        fg = self.settings.value(
            Settings.Key.PRESENTATION_WINDOW_TEXT_COLOR, "#000000"
        )
        bg = self.settings.value(
            Settings.Key.PRESENTATION_WINDOW_BACKGROUND_COLOR, "#FFFFFF"
        )
        return str(fg), str(bg)

    def create_copy_actions_bar(self) -> QWidget:
        """Create the copy action container hosted inside the bottom recorder bar."""
        bar = QWidget(self)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.copy_transcript_button = QPushButton(
            svg_icon("copy", COLORS["green"], 15),
            _("Copy"),
            bar,
        )
        self.copy_transcript_button.setObjectName("liveCopyButton")
        self.copy_transcript_button.setIconSize(QSize(15, 15))
        self.copy_transcript_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy_transcript_button.setToolTip(_("Copy transcription to clipboard"))
        self.copy_transcript_button.clicked.connect(self.on_copy_transcript_clicked)
        layout.addWidget(self.copy_transcript_button)

        return bar

    def _format_model_summary(self) -> str:
        model = self.transcription_options.model
        model_type = model.model_type
        if model_type == ModelType.OPEN_AI_WHISPER_API:
            return "OpenAI API"
        if model_type == ModelType.HUGGING_FACE:
            if model.hugging_face_model_id:
                return f"{model_type.value} · {model.hugging_face_model_id.split('/')[-1]}"
            return model_type.value
        if (
            model.whisper_model_size == WhisperModelSize.CUSTOM
            and model.hugging_face_model_id
        ):
            return f"{model_type.value} · {model.hugging_face_model_id.split('/')[-1]}"
        if model.whisper_model_size is not None:
            return f"{model_type.value} · {format_model_size_label(model.whisper_model_size)}"
        return model_type.value

    def _current_language_display(self) -> str:
        combo = self.transcription_options_group_box.languages_combo_box
        if not combo.isHidden():
            text = combo.currentText().strip()
            if text:
                return text
        return self.transcription_options.language or _("Auto-detect")

    def _current_task_display(self) -> str:
        return TASK_LABEL_TRANSLATIONS.get(
            self.transcription_options.task, _("Transcribe")
        )

    def _current_device_display(self) -> str:
        text = self.audio_devices_combo_box.currentText().strip()
        return text or _("Default microphone")

    def _refresh_config_summary(self) -> None:
        model_summary = self._format_model_summary()
        self.advanced_toggle_button.set_model_summary(model_summary)
        self.config_device_label.set_full_text(self._current_device_display())
        self.config_lang_label.setText(self._current_language_display())
        self.config_task_label.setText(self._current_task_display())
        self.config_model_label.setText(model_summary)

    def _refresh_offline_notice(self) -> None:
        notice = api_processing_notice(
            self.transcription_options.model.model_type, self.settings
        )
        self.offline_hint_label.setText(
            notice or _("Processed directly on this device, no Internet required.")
        )
        self.footer_note_label.setText(
            notice or _("All text finalized on this device.")
        )

    def _sync_translation_pane_visibility(self) -> None:
        enabled = bool(self.transcription_options.enable_llm_translation)
        self.translation_pane.setVisible(enabled)
        self.translation_text_box.setVisible(enabled)
        with QSignalBlocker(self.ai_translate_checkbox):
            self.ai_translate_checkbox.setChecked(enabled)

    def _on_toggle_advanced(self, expanded: bool) -> None:
        self.advanced_container.setVisible(expanded)

    def _on_setup_toggled(self, expanded: bool) -> None:
        self.setup_card.setVisible(expanded)
        self.setup_toggle_button.setIcon(
            svg_icon("up" if expanded else "down", COLORS["muted"], 12)
        )

    def _on_inline_ai_translate_toggled(self, checked: bool) -> None:
        dialog_cb = (
            self.transcription_options_group_box.advanced_settings_dialog.enable_llm_translation_checkbox
        )
        if dialog_cb.isChecked() != checked:
            dialog_cb.setChecked(checked)
        else:
            self.transcription_options.enable_llm_translation = checked
            self._sync_translation_pane_visibility()

    def _on_meter_stats_changed(self, avg: float, queue_size: int) -> None:
        self.done_avg_value_label.setText(f"{avg:.4f}")
        self.done_queue_value_label.setText(str(queue_size))

    def _set_status_pill(self, state: Optional[str]) -> None:
        if state is None:
            self.status_pill.hide()
            return
        self.status_pill.setProperty("state", state)
        self.status_pill.style().unpolish(self.status_pill)
        self.status_pill.style().polish(self.status_pill)
        if state == "live":
            self.status_pill_icon.setPixmap(svg_pixmap("rec-dot-orange", None, 10))
            self.status_pill_text.setText(_("Recording"))
        else:
            self.status_pill_icon.setPixmap(svg_pixmap("check", COLORS["green"], 12))
            self.status_pill_text.setText(_("Stopped"))
        self.status_pill.show()

    def _refresh_header_and_footer(self) -> None:
        seg_count = self.live_transcript_view.transcript_model.segment_count()
        word_count = self.live_transcript_view.transcript_model.word_count()
        has_content = seg_count > 0

        self.transcript_stack.setCurrentWidget(
            self.live_transcript_view if has_content else self.empty_state_widget
        )

        duration_text = format_timestamp_hms(self._elapsed_seconds * 1000)
        self.timer_label.setText(duration_text)
        self.done_duration_label.setText(duration_text)
        self.footer_duration_label.setText(duration_text)

        if self.current_status == self.RecordingStatus.RECORDING:
            self._set_status_pill("live")
            self.card_meta_label.setText(
                _("{count} segments").format(count=seg_count)
                if has_content
                else _("No content yet")
            )
            self.transcript_footer.hide()
            self.translation_meta_label.setText(
                _("Translating")
                if self.translation_text_box.toPlainText().strip()
                else _("Waiting for data")
            )
        elif self._has_recorded_session or has_content:
            self._set_status_pill("done")
            if has_content:
                self.card_meta_label.setText(
                    _("{count} segments · {words} words").format(
                        count=seg_count, words=word_count
                    )
                )
            else:
                self.card_meta_label.setText(_("No content yet"))
            self.transcript_footer.setVisible(has_content)
            self.translation_meta_label.setText(
                _("Completed")
                if self.translation_text_box.toPlainText().strip()
                else _("Waiting for data")
            )
        else:
            self._set_status_pill(None)
            self.card_meta_label.setText(_("No content yet"))
            self.transcript_footer.hide()
            self.translation_meta_label.setText(_("Waiting for data"))

    def _current_elapsed_ms(self) -> int:
        if self._recording_started_monotonic is None:
            return self._elapsed_seconds * 1000
        return max(0, int((time.monotonic() - self._recording_started_monotonic) * 1000))

    def _on_recording_timer_tick(self) -> None:
        if self._recording_started_monotonic is not None:
            self._elapsed_seconds = max(
                0, int(time.monotonic() - self._recording_started_monotonic)
            )
            duration_text = format_timestamp_hms(self._elapsed_seconds * 1000)
            self.timer_label.setText(duration_text)

    def _set_plain_text_silently(self, text_box: TextDisplayBox, text: str) -> None:
        self._syncing_plain_text = True
        try:
            text_box.setPlainText(text)
        finally:
            self._syncing_plain_text = False

    def _on_plain_text_box_changed(self) -> None:
        if self._syncing_plain_text:
            return
        raw = self.transcription_text_box.toPlainText().strip()
        if not raw:
            self.live_transcript_view.transcript_model.clear()
        else:
            self.live_transcript_view.transcript_model.set_segments(
                [LiveSegment(timestamp_ms=self._current_elapsed_ms(), text=raw)]
            )
        self._refresh_header_and_footer()

    def _reset_copy_button_later(self, msec: int):
        # Bound method rather than lambda so PyQt drops the timer if destroyed
        QTimer.singleShot(msec, self._reset_copy_button_text)

    def _reset_copy_button_text(self):
        self.copy_transcript_button.setText(_("Copy"))

    def on_copy_transcript_clicked(self):
        """Handle copy transcript button click (clean text, never timestamps)."""
        transcript_text = self.transcription_text_box.toPlainText().strip()

        if not transcript_text:
            self.copy_transcript_button.setText(_("Nothing to copy!"))
            self._reset_copy_button_later(1500)
            return

        app = QApplication.instance()
        if app is None:
            logging.warning("QApplication instance not available; clipboard disabled")
            self.copy_transcript_button.setText(_("Copy failed"))
            self._reset_copy_button_later(1500)
            return

        clipboard = app.clipboard()
        if clipboard is None:
            logging.warning("Clipboard not available")
            self.copy_transcript_button.setText(_("Copy failed"))
            self._reset_copy_button_later(1500)
            return

        try:
            clipboard.setText(transcript_text)
        except Exception as e:
            logging.warning("Clipboard error: %s", e)
            self.copy_transcript_button.setText(_("Copy failed"))
            self._reset_copy_button_later(1500)
            return

        self.copy_transcript_button.setText(_("Copied!"))
        self._reset_copy_button_later(2000)

    def on_show_presentation_clicked(self):
        """Handle click on 'Open presentation' button."""
        if self.presentation_window is None or not self.presentation_window.isVisible():
            self.presentation_window = PresentationWindow(self)
            self.presentation_window.show()

            self.fullscreen_button.setEnabled(True)
            with QSignalBlocker(self.fullscreen_button):
                self.fullscreen_button.setChecked(self.presentation_window.isFullScreen())

            transcript_text = self.transcription_text_box.toPlainText()
            if transcript_text:
                self.presentation_window.update_transcripts(transcript_text)

            if self.transcription_options.enable_llm_translation:
                translation_text = self.translation_text_box.toPlainText()
                if translation_text:
                    self.presentation_window.update_translations(translation_text)
        else:
            self.presentation_window.raise_()
            self.presentation_window.activateWindow()

    def _commit_text_size_setting(self) -> None:
        if self._pending_text_size is None:
            return
        self.settings.set_value(
            Settings.Key.PRESENTATION_WINDOW_TEXT_SIZE, self._pending_text_size
        )
        if self.presentation_window:
            self.presentation_window.load_settings()

    def on_text_size_changed(self, value: int):
        """Handle text size change with debounce."""
        self._pending_text_size = value
        self._text_size_save_timer.start()

    def on_theme_changed(self, index: int):
        """Handle presentation theme selection change."""
        themes = ["light", "dark", "custom"]
        selected_theme = themes[index] if 0 <= index < len(themes) else "light"
        self.settings.set_value(Settings.Key.PRESENTATION_WINDOW_THEME, selected_theme)

        fg_color, bg_color = self._resolved_presentation_swatch_colors(selected_theme)
        self.text_color_button.set_swatch_color(fg_color)
        self.bg_color_button.set_swatch_color(bg_color)

        if self.presentation_window:
            self.presentation_window.load_settings()

    def on_text_color_clicked(self):
        """Handle text color button click."""
        current_color = QColor(
            self.settings.value(
                Settings.Key.PRESENTATION_WINDOW_TEXT_COLOR,
                "#000000",
            )
        )

        color = QColorDialog.getColor(current_color, self, _("Select Text Color"))
        if color.isValid():
            color_hex = color.name()
            self.settings.set_value(
                Settings.Key.PRESENTATION_WINDOW_TEXT_COLOR, color_hex
            )
            self.settings.set_value(Settings.Key.PRESENTATION_WINDOW_THEME, "custom")
            self.text_color_button.set_swatch_color(color_hex)
            with QSignalBlocker(self.theme_combo):
                self.theme_combo.setCurrentIndex(2)
            if self.presentation_window:
                self.presentation_window.load_settings()

    def on_bg_color_clicked(self):
        """Handle background color button click."""
        current_color = QColor(
            self.settings.value(
                Settings.Key.PRESENTATION_WINDOW_BACKGROUND_COLOR,
                "#FFFFFF",
            )
        )

        color = QColorDialog.getColor(
            current_color, self, _("Select Background Color")
        )
        if color.isValid():
            color_hex = color.name()
            self.settings.set_value(
                Settings.Key.PRESENTATION_WINDOW_BACKGROUND_COLOR, color_hex
            )
            self.settings.set_value(Settings.Key.PRESENTATION_WINDOW_THEME, "custom")
            self.bg_color_button.set_swatch_color(color_hex)
            with QSignalBlocker(self.theme_combo):
                self.theme_combo.setCurrentIndex(2)
            if self.presentation_window:
                self.presentation_window.load_settings()

    def on_fullscreen_clicked(self):
        """Handle fullscreen toggle."""
        if self.presentation_window:
            self.presentation_window.toggle_fullscreen()
            with QSignalBlocker(self.fullscreen_button):
                self.fullscreen_button.setChecked(self.presentation_window.isFullScreen())

    def setup_for_export(self):
        export_folder = self.settings.value(
            key=Settings.Key.RECORDING_TRANSCRIBER_EXPORT_FOLDER,
            default_value="",
        )

        date_time_now = datetime.datetime.now().strftime("%d-%b-%Y %H-%M-%S")

        custom_template = self.settings.value(
            key=Settings.Key.RECORDING_TRANSCRIBER_EXPORT_FILE_NAME,
            default_value="",
        )
        export_file_name_template = (
            custom_template
            if custom_template
            else Settings().get_default_export_file_template()
        )

        self.export_file_type = self.settings.value(
            key=Settings.Key.RECORDING_TRANSCRIBER_EXPORT_FILE_TYPE,
            default_value="txt",
        )
        self.export_max_entries = self.settings.value(
            Settings.Key.RECORDING_TRANSCRIBER_EXPORT_MAX_ENTRIES, 0, int
        )
        self.hide_unconfirmed = self.settings.value(
            Settings.Key.RECORDING_TRANSCRIBER_HIDE_UNCONFIRMED, True
        )
        ext = ".csv" if self.export_file_type == "csv" else ".txt"

        export_file_name = (
            export_file_name_template.replace("{{ input_file_name }}", "live recording")
            .replace("{{ task }}", self.transcription_options.task.value)
            .replace("{{ language }}", self.transcription_options.language or "")
            .replace("{{ model_type }}", self.transcription_options.model.model_type.value)
            .replace(
                "{{ model_size }}",
                self.transcription_options.model.whisper_model_size or "",
            )
            .replace("{{ date_time }}", date_time_now)
            + ext
        )

        translated_ext = ".translated" + ext

        if not os.path.isdir(export_folder):
            self.export_enabled = False

        self.transcript_export_file = os.path.join(export_folder, export_file_name)
        self.translation_export_file = self.transcript_export_file.replace(
            ext, translated_ext
        )

        for path in (self.transcript_export_file, self.translation_export_file):
            if os.path.isfile(path):
                self.write_to_export_file(path, "", mode="w")

    def on_recording_mode_changed(self, mode: RecordingTranscriberMode):
        self.transcriber_mode = mode

    def on_hide_unconfirmed_changed(self, value: bool):
        self.hide_unconfirmed = value

    def on_transcription_options_changed(
        self, transcription_options: TranscriptionOptions
    ):
        self.transcription_options = transcription_options
        self._sync_translation_pane_visibility()
        self._refresh_config_summary()
        self._refresh_offline_notice()
        self.reset_transcriber_controls()

    def reset_transcriber_controls(self):
        button_enabled = True
        if (
            self.transcription_options.model.model_type == ModelType.FASTER_WHISPER
            and self.transcription_options.model.whisper_model_size
            == WhisperModelSize.CUSTOM
            and self.transcription_options.model.hugging_face_model_id == ""
        ):
            button_enabled = False

        if (
            self.transcription_options.model.model_type == ModelType.HUGGING_FACE
            and self.transcription_options.model.hugging_face_model_id == ""
        ):
            button_enabled = False

        self.record_button.setEnabled(button_enabled)

    def on_device_changed(self, device_id: int):
        self.selected_device_id = device_id
        self._refresh_config_summary()
        self.reset_recording_amplitude_listener()

    def reset_recording_amplitude_listener(self):
        if self.recording_amplitude_listener is not None:
            self.recording_amplitude_listener.stop_recording()

        if self.selected_device_id is None or self.selected_device_id == -1:
            return

        self.device_sample_rate = RecordingTranscriber.get_device_sample_rate(
            self.selected_device_id
        )
        logging.debug(f"Device sample rate: {self.device_sample_rate}")

        self.recording_amplitude_listener = RecordingAmplitudeListener(
            input_device_index=self.selected_device_id, parent=self
        )
        self.recording_amplitude_listener.amplitude_changed.connect(
            self.on_recording_amplitude_changed, Qt.ConnectionType.QueuedConnection
        )
        self.recording_amplitude_listener.average_amplitude_changed.connect(
            self.audio_meter_widget.update_average_amplitude,
            Qt.ConnectionType.QueuedConnection,
        )
        self.recording_amplitude_listener.start_recording()

    def _apply_recording_ui_state(self) -> None:
        self._refresh_config_summary()
        self.setup_card.hide()
        with QSignalBlocker(self.setup_toggle_button):
            self.setup_toggle_button.setChecked(False)
        self.config_strip.show()
        self.lock_note_widget.show()
        self.setup_toggle_button.hide()

        self.transcription_options_group_box.setEnabled(False)
        self.audio_devices_combo_box.setEnabled(False)
        self.microphone_label.setEnabled(False)

        self.presentation_options_bar.show()
        self.copy_actions_bar.hide()
        self.recorder_left_stack.setCurrentWidget(self.audio_meter_widget)
        self.timer_pill.show()
        self.record_button.set_recording()
        self._refresh_header_and_footer()

    def _begin_recording_session(self) -> None:
        self._has_recorded_session = True
        self._elapsed_seconds = 0
        self._recording_started_monotonic = time.monotonic()
        self._recording_timer.start()
        self.current_status = self.RecordingStatus.RECORDING
        self._apply_recording_ui_state()

    def _cancel_model_loader(self) -> None:
        loader = self.model_loader
        self.model_loader = None
        if loader is not None:
            signals = getattr(loader, "signals", None)
            if signals is not None:
                for signal, slot in (
                    (signals.progress, self.on_download_model_progress),
                    (signals.error, self.on_download_model_error),
                    (signals.finished, self.on_model_loaded),
                ):
                    try:
                        signal.disconnect(slot)
                    except (TypeError, RuntimeError):
                        pass
            loader.cancel()

    def on_record_button_clicked(self):
        if self.current_status == self.RecordingStatus.STOPPED:
            try:
                self.transcription_options.validate_model_for_task()
            except ValueError as error:
                QMessageBox.warning(self, self.windowTitle(), str(error))
                return

            if self.recording_amplitude_listener is not None:
                self.recording_amplitude_listener.amplitude_changed.disconnect(
                    self.on_recording_amplitude_changed
                )
                self.recording_amplitude_listener.average_amplitude_changed.disconnect(
                    self.audio_meter_widget.update_average_amplitude
                )
                self.recording_amplitude_listener.stop_recording()
                self.recording_amplitude_listener = None
            self.audio_meter_widget.reset_amplitude()

            self._recording_timer.stop()
            self._recording_started_monotonic = None
            self._elapsed_seconds = 0
            self._has_recorded_session = False
            self.copy_actions_bar.hide()
            self.transcription_options_group_box.setEnabled(False)
            self.audio_devices_combo_box.setEnabled(False)
            self.microphone_label.setEnabled(False)
            self.setup_toggle_button.setEnabled(False)

            self.start_recording()

        else:  # RecordingStatus.RECORDING
            self.stop_recording()
            self.set_recording_status_stopped()
            self.presentation_options_bar.hide()
            if self.transcriber is not None:
                self.record_button.setDisabled(True)

    def start_recording(self):
        self.record_button.setDisabled(True)
        self.transcripts = []
        self.translations = []
        self._transcript_chunk_timestamps = []

        if self.upload_url:
            try:
                requests.post(
                    url=self.upload_url,
                    json={"kind": "clear", "text": ""},
                    headers={"Content-Type": "application/json"},
                    timeout=15,
                )
            except Exception as e:
                logging.error(f"Clear upload failed: {str(e)}")

        self._set_plain_text_silently(self.transcription_text_box, "")
        self.translation_text_box.clear()
        self.live_transcript_view.transcript_model.clear()
        self._refresh_header_and_footer()

        if self.export_enabled:
            self.setup_for_export()

        model_path = self.transcription_options.model.get_local_model_path()
        if model_path is not None:
            self.on_model_loaded(model_path)
            return

        self.model_loader = ModelDownloader(model=self.transcription_options.model)
        self.model_loader.signals.progress.connect(self.on_download_model_progress)
        self.model_loader.signals.error.connect(self.on_download_model_error)
        self.model_loader.signals.finished.connect(self.on_model_loaded)
        QThreadPool().globalInstance().start(self.model_loader)

    def on_model_loaded(self, model_path: str):
        if self._closing:
            self.reset_model_download()
            self.model_loader = None
            return
        self.reset_recording_controls()
        self.model_loader = None

        if (
            model_path == ""
            and self.transcription_options.model.model_type
            != ModelType.OPEN_AI_WHISPER_API
        ):
            self.on_transcriber_error("")
            logging.error("Model path is empty, cannot start recording.")
            return

        self.transcription_thread = QThread()

        self.transcriber = RecordingTranscriber(
            input_device_index=self.selected_device_id,
            sample_rate=self.device_sample_rate,
            transcription_options=self.transcription_options,
            model_path=model_path,
            sounddevice=self.sounddevice,
        )

        self.transcriber.moveToThread(self.transcription_thread)

        self.transcription_thread.started.connect(self.transcriber.start)
        self.transcription_thread.finished.connect(
            self._on_transcription_thread_finished
        )
        self.transcription_thread.finished.connect(
            lambda: setattr(self, "transcription_thread", None)
        )

        self.transcriber.transcription.connect(self.on_next_transcription)
        self.transcriber.amplitude_changed.connect(
            self.on_recording_amplitude_changed, Qt.ConnectionType.QueuedConnection
        )
        self.transcriber.average_amplitude_changed.connect(
            self.audio_meter_widget.update_average_amplitude,
            Qt.ConnectionType.QueuedConnection,
        )
        self.transcriber.queue_size_changed.connect(
            self.audio_meter_widget.update_queue_size,
            Qt.ConnectionType.QueuedConnection,
        )

        if self.recording_amplitude_listener is not None:
            self.recording_amplitude_listener.stop_recording()

        self.transcriber.finished.connect(self.on_transcriber_finished)
        self.transcriber.finished.connect(self.transcription_thread.quit)
        self.transcriber.finished.connect(self.transcriber.deleteLater)
        self.transcriber.finished.connect(lambda: setattr(self, "transcriber", None))

        self.transcriber.error.connect(self.on_transcriber_error)
        self.transcriber.error.connect(self.transcription_thread.quit)
        self.transcriber.error.connect(self.transcriber.deleteLater)
        self.transcriber.error.connect(lambda: setattr(self, "transcriber", None))

        if self.transcription_options.enable_llm_translation:
            self.translation_thread = QThread()

            self.translator = Translator(
                self.transcription_options,
                self.transcription_options_group_box.advanced_settings_dialog,
            )

            self.translator.moveToThread(self.translation_thread)

            self.translation_thread.started.connect(self.translator.start)
            self.translation_thread.finished.connect(
                self.translation_thread.deleteLater
            )
            self.translation_thread.finished.connect(
                lambda: setattr(self, "translation_thread", None)
            )

            self.translator.finished.connect(self.translation_thread.quit)
            self.translator.finished.connect(self.translator.deleteLater)
            self.translator.finished.connect(lambda: setattr(self, "translator", None))

            self.translator.translation.connect(self.on_next_translation)

            self.translation_thread.start()

        self.transcription_thread.start()
        self._begin_recording_session()

    def on_download_model_progress(self, progress: Tuple[float, float]):
        (current_size, total_size) = progress

        if self.model_download_progress_dialog is None:
            self.model_download_progress_dialog = ModelDownloadProgressDialog(
                model_type=self.transcription_options.model.model_type, parent=self
            )
            self.model_download_progress_dialog.canceled.connect(
                self.on_cancel_model_progress_dialog
            )

        if self.model_download_progress_dialog is not None and total_size > 0:
            self.model_download_progress_dialog.set_value(
                fraction_completed=current_size / total_size
            )

    def set_recording_status_stopped(self):
        self._recording_timer.stop()
        if self._recording_started_monotonic is not None:
            self._elapsed_seconds = max(
                self._elapsed_seconds,
                int(time.monotonic() - self._recording_started_monotonic),
            )
            self._recording_started_monotonic = None

        self.current_status = self.RecordingStatus.STOPPED
        self.live_transcript_view.transcript_model.finalize_all()

        has_session = (
            self._has_recorded_session
            or self.live_transcript_view.transcript_model.segment_count() > 0
        )

        self.record_button.set_stopped(record_again=has_session)
        self.record_button.setEnabled(True)
        self.transcription_options_group_box.setEnabled(True)
        self.audio_devices_combo_box.setEnabled(True)
        self.microphone_label.setEnabled(True)
        self.setup_toggle_button.setEnabled(True)
        self.presentation_options_bar.hide()
        self.timer_pill.hide()
        self.copy_actions_bar.setVisible(has_session)

        if has_session:
            self._refresh_config_summary()
            self.config_strip.show()
            self.lock_note_widget.hide()
            self.setup_toggle_button.show()
            with QSignalBlocker(self.setup_toggle_button):
                self.setup_toggle_button.setChecked(False)
            self.setup_toggle_button.setIcon(svg_icon("down", COLORS["muted"], 12))
            self.setup_card.hide()
            self.recorder_left_stack.setCurrentWidget(self.done_summary_widget)
        else:
            self.config_strip.hide()
            self.setup_card.show()
            self.recorder_left_stack.setCurrentWidget(self.audio_meter_widget)

        self._refresh_header_and_footer()

    def set_preview_state(
        self,
        *,
        status: str,
        segments: Optional[List[LiveSegment]] = None,
        elapsed_seconds: int = 0,
        amplitude: float = 0.0,
        average_amplitude: float = 0.0,
        queue_size: int = 0,
        device_name: Optional[str] = None,
        presentation_theme: Optional[str] = None,
        presentation_text_size: Optional[int] = None,
    ) -> None:
        """Deterministically configure UI state for previews, screenshots, and widget tests."""
        self._recording_timer.stop()
        self._recording_started_monotonic = None
        self._elapsed_seconds = max(0, elapsed_seconds)

        if device_name:
            with QSignalBlocker(self.audio_devices_combo_box):
                idx = self.audio_devices_combo_box.findText(device_name)
                if idx < 0:
                    self.audio_devices_combo_box.insertItem(0, device_name)
                    self.audio_devices_combo_box.audio_devices.insert(0, (0, device_name))
                    idx = 0
                self.audio_devices_combo_box.setCurrentIndex(idx)

        if presentation_text_size is not None:
            with QSignalBlocker(self.text_size_spinbox):
                self.text_size_spinbox.setValue(presentation_text_size)

        if presentation_theme is not None:
            idx = {"light": 0, "dark": 1, "custom": 2}.get(presentation_theme, 0)
            with QSignalBlocker(self.theme_combo):
                self.theme_combo.setCurrentIndex(idx)
            fg_color, bg_color = self._resolved_presentation_swatch_colors(
                presentation_theme
            )
            self.text_color_button.set_swatch_color(fg_color)
            self.bg_color_button.set_swatch_color(bg_color)

        self.audio_meter_widget.current_amplitude = amplitude
        self.audio_meter_widget.update_average_amplitude(average_amplitude)
        self.audio_meter_widget.update_queue_size(queue_size)

        seg_list = list(segments or [])
        self.live_transcript_view.transcript_model.set_segments(seg_list)
        plain = self.transcription_options.line_separator.join(
            s.text for s in seg_list if s.text
        )
        self._set_plain_text_silently(self.transcription_text_box, plain)

        if status == "idle":
            self._has_recorded_session = False
            self.current_status = self.RecordingStatus.STOPPED
            self.config_strip.hide()
            self.setup_card.show()
            self.presentation_options_bar.hide()
            self.copy_actions_bar.hide()
            self.timer_pill.hide()
            self.recorder_left_stack.setCurrentWidget(self.audio_meter_widget)
            self.record_button.set_stopped(record_again=False)
            self.transcription_options_group_box.setEnabled(True)
            self.audio_devices_combo_box.setEnabled(True)
            self.microphone_label.setEnabled(True)
            self._refresh_config_summary()
            self._refresh_header_and_footer()
        elif status == "recording":
            self._has_recorded_session = True
            self.current_status = self.RecordingStatus.RECORDING
            self._apply_recording_ui_state()
        elif status == "stopped":
            self._has_recorded_session = True
            self.set_recording_status_stopped()

    def on_download_model_error(self, error: str):
        self._cancel_model_loader()
        self.reset_model_download()
        show_model_download_error_dialog(self, error)
        self.stop_recording()
        self._has_recorded_session = False
        self.set_recording_status_stopped()
        self.reset_recording_amplitude_listener()
        self.record_button.setDisabled(False)

    @staticmethod
    def strip_newlines(text):
        return text.replace("\r\n", os.linesep).replace("\n", os.linesep)

    @staticmethod
    def filter_text(text: str):
        text = text.strip()

        if not REAL_CHARS_REGEX.search(text):
            return ""

        return text

    @staticmethod
    def write_to_export_file(
        file_path: str,
        content: str,
        mode: str = "a",
        retries: int = 5,
        delay: float = 0.2,
    ):
        """Write to an export file with retry logic for Windows file locking."""
        for attempt in range(retries):
            try:
                with open(file_path, mode, encoding="utf-8") as f:
                    f.write(content)
                return
            except PermissionError:
                if attempt < retries - 1:
                    time.sleep(delay)
                else:
                    logging.warning(
                        "Export write failed after %d retries: %s", retries, file_path
                    )
            except OSError as e:
                logging.warning("Export write failed: %s", e)
                return

    @staticmethod
    def write_csv_export(file_path: str, text: str, max_entries: int):
        """Append a new column to a single-row CSV export file, applying max_entries limit."""
        existing_columns = []
        if os.path.isfile(file_path):
            try:
                with open(file_path, "r", encoding="utf-8-sig") as f:
                    raw = f.read()
                if raw.strip():
                    reader = csv.reader(io.StringIO(raw))
                    for row in reader:
                        existing_columns = row
                        break
            except OSError:
                pass
        existing_columns.append(text)
        if max_entries > 0:
            existing_columns = existing_columns[-max_entries:]
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(existing_columns)
        for attempt in range(5):
            try:
                with open(file_path, "w", encoding="utf-8-sig") as f:
                    f.write(buf.getvalue())
                return
            except PermissionError:
                if attempt < 4:
                    time.sleep(0.2)
                else:
                    logging.warning(
                        "CSV export write failed after retries: %s", file_path
                    )
            except OSError as e:
                logging.warning("CSV export write failed: %s", e)
                return

    @staticmethod
    def write_txt_export(
        file_path: str,
        text: str,
        mode: str,
        max_entries: int,
        line_separator: str,
    ):
        """Write to a TXT export file, applying max_entries limit when needed."""
        if mode == "a":
            RecordingTranscriberWidget.write_to_export_file(
                file_path, text + line_separator
            )
            if max_entries > 0 and os.path.isfile(file_path):
                raw = RecordingTranscriberWidget.read_export_file(file_path)
                parts = [p for p in raw.split(line_separator) if p]
                if len(parts) > max_entries:
                    parts = parts[-max_entries:]
                    RecordingTranscriberWidget.write_to_export_file(
                        file_path, line_separator.join(parts) + line_separator, mode="w"
                    )
        elif mode == "prepend":
            existing_content = ""
            if os.path.isfile(file_path):
                existing_content = RecordingTranscriberWidget.read_export_file(file_path)
            new_content = text + line_separator + existing_content
            if max_entries > 0:
                parts = [p for p in new_content.split(line_separator) if p]
                if len(parts) > max_entries:
                    parts = parts[:max_entries]
                new_content = line_separator.join(parts) + line_separator
            RecordingTranscriberWidget.write_to_export_file(
                file_path, new_content, mode="w"
            )
        else:
            RecordingTranscriberWidget.write_to_export_file(file_path, text, mode=mode)

    @staticmethod
    def read_export_file(
        file_path: str, retries: int = 5, delay: float = 0.2
    ) -> str:
        """Read an export file with retry logic for Windows file locking."""
        for attempt in range(retries):
            try:
                with open(file_path, "r", encoding="utf-8") as f:
                    return f.read()
            except PermissionError:
                if attempt < retries - 1:
                    time.sleep(delay)
                else:
                    logging.warning(
                        "Export read failed after %d retries: %s", retries, file_path
                    )
            except OSError as e:
                logging.warning("Export read failed: %s", e)
                return ""
        return ""

    @staticmethod
    def find_common_part(text1: str, text2: str) -> str:
        len1, len2 = len(text1), len(text2)
        max_len = 0
        end_index = 0

        lcsuff = [[0] * (len2 + 1) for _ in range(len1 + 1)]

        for i in range(1, len1 + 1):
            for j in range(1, len2 + 1):
                if text1[i - 1] == text2[j - 1]:
                    lcsuff[i][j] = lcsuff[i - 1][j - 1] + 1
                    if lcsuff[i][j] > max_len:
                        max_len = lcsuff[i][j]
                        end_index = i
                else:
                    lcsuff[i][j] = 0

        common_part = text1[end_index - max_len : end_index]

        return common_part if len(common_part) >= 5 else ""

    @staticmethod
    def merge_text_no_overlap(text1: str, text2: str) -> str:
        overlap_start = 0
        for i in range(1, min(len(text1), len(text2)) + 1):
            if text1[-i:] == text2[:i]:
                overlap_start = i

        return text1 + text2[overlap_start:]

    def _rebuild_merged_live_segments(self, display_texts: List[str]) -> None:
        segments: List[LiveSegment] = []
        merged_so_far = ""
        show_pending = (
            not self.hide_unconfirmed
            and self.current_status == self.RecordingStatus.RECORDING
        )
        for idx, chunk in enumerate(display_texts):
            next_merged = self.merge_text_no_overlap(merged_so_far, chunk)
            delta = next_merged[len(merged_so_far) :].strip()
            merged_so_far = next_merged
            delta = NO_SPACE_BETWEEN_SENTENCES.sub(r"\1 \2", delta)
            if not delta:
                continue
            ts = (
                self._transcript_chunk_timestamps[idx]
                if idx < len(self._transcript_chunk_timestamps)
                else self._current_elapsed_ms()
            )
            segments.append(
                LiveSegment(
                    timestamp_ms=ts,
                    text=delta,
                    is_pending=show_pending and idx == len(display_texts) - 1,
                )
            )
        self.live_transcript_view.transcript_model.set_segments(segments)
        self.live_transcript_view.scrollToBottom()
        self._refresh_header_and_footer()

    def process_transcription_merge(
        self,
        text: str,
        texts,
        text_box,
        export_file,
        elapsed_ms: Optional[int] = None,
    ):
        texts.append(text)
        if text_box is self.transcription_text_box:
            self._transcript_chunk_timestamps.append(
                self._current_elapsed_ms() if elapsed_ms is None else elapsed_ms
            )

        last_common_length = None
        for i in range(len(texts) - 1):
            common_part = self.find_common_part(texts[i], texts[i + 1])
            if common_part:
                common_length = len(common_part)
                texts[i] = texts[i][: texts[i].rfind(common_part) + common_length]
                texts[i + 1] = texts[i + 1][texts[i + 1].find(common_part) :]
                if i == len(texts) - 2:
                    last_common_length = common_length
            elif i == len(texts) - 2:
                last_common_length = None

        display_texts = list(texts)
        if self.hide_unconfirmed and len(display_texts) > 1:
            if last_common_length is not None:
                display_texts[-1] = display_texts[-1][:last_common_length]
            else:
                display_texts = display_texts[:-1]

        merged_texts = ""
        for part in display_texts:
            merged_texts = self.merge_text_no_overlap(merged_texts, part)

        merged_texts = NO_SPACE_BETWEEN_SENTENCES.sub(r"\1 \2", merged_texts)

        if text_box is self.transcription_text_box:
            self._set_plain_text_silently(text_box, merged_texts)
            text_box.moveCursor(QTextCursor.MoveOperation.End)
            self._rebuild_merged_live_segments(display_texts)
        else:
            text_box.setPlainText(merged_texts)
            text_box.moveCursor(QTextCursor.MoveOperation.End)

        if self.export_enabled and export_file:
            if self.export_file_type == "csv":
                self.write_to_export_file(export_file, "", mode="w")
                self.write_csv_export(export_file, merged_texts, 0)
            else:
                self.write_to_export_file(export_file, merged_texts, mode="w")

    def on_next_transcription(self, text: str):
        text = self.filter_text(text)

        if len(text) == 0:
            return

        if self.translator is not None:
            self.translator.enqueue(text)

        elapsed_ms = self._current_elapsed_ms()

        if self.transcriber_mode == RecordingTranscriberMode.APPEND_BELOW:
            self._syncing_plain_text = True
            try:
                self.transcription_text_box.moveCursor(QTextCursor.MoveOperation.End)
                if len(self.transcription_text_box.toPlainText()) > 0:
                    self.transcription_text_box.insertPlainText(
                        self.transcription_options.line_separator
                    )
                self.transcription_text_box.insertPlainText(text)
                self.transcription_text_box.moveCursor(QTextCursor.MoveOperation.End)
            finally:
                self._syncing_plain_text = False

            self.live_transcript_view.transcript_model.append_segment(
                LiveSegment(timestamp_ms=elapsed_ms, text=text, is_pending=False)
            )
            self.live_transcript_view.scrollToBottom()
            self._refresh_header_and_footer()

            if self.export_enabled and self.transcript_export_file:
                if self.export_file_type == "csv":
                    self.write_csv_export(
                        self.transcript_export_file, text, self.export_max_entries
                    )
                else:
                    self.write_txt_export(
                        self.transcript_export_file,
                        text,
                        "a",
                        self.export_max_entries,
                        self.transcription_options.line_separator,
                    )

        elif self.transcriber_mode == RecordingTranscriberMode.APPEND_ABOVE:
            self._syncing_plain_text = True
            try:
                self.transcription_text_box.moveCursor(QTextCursor.MoveOperation.Start)
                self.transcription_text_box.insertPlainText(text)
                self.transcription_text_box.insertPlainText(
                    self.transcription_options.line_separator
                )
                self.transcription_text_box.moveCursor(QTextCursor.MoveOperation.Start)
            finally:
                self._syncing_plain_text = False

            self.live_transcript_view.transcript_model.prepend_segment(
                LiveSegment(timestamp_ms=elapsed_ms, text=text, is_pending=False)
            )
            self.live_transcript_view.scrollToTop()
            self._refresh_header_and_footer()

            if self.export_enabled and self.transcript_export_file:
                if self.export_file_type == "csv":
                    existing_columns = []
                    if os.path.isfile(self.transcript_export_file):
                        raw = self.read_export_file(self.transcript_export_file)
                        if raw.strip():
                            reader = csv.reader(io.StringIO(raw))
                            for row in reader:
                                existing_columns = row
                                break
                    new_columns = [text] + existing_columns
                    if self.export_max_entries > 0:
                        new_columns = new_columns[: self.export_max_entries]
                    buf = io.StringIO()
                    writer = csv.writer(buf)
                    writer.writerow(new_columns)
                    self.write_to_export_file(
                        self.transcript_export_file, buf.getvalue(), mode="w"
                    )
                else:
                    self.write_txt_export(
                        self.transcript_export_file,
                        text,
                        "prepend",
                        self.export_max_entries,
                        self.transcription_options.line_separator,
                    )

        elif self.transcriber_mode == RecordingTranscriberMode.APPEND_AND_CORRECT:
            self.process_transcription_merge(
                text,
                self.transcripts,
                self.transcription_text_box,
                self.transcript_export_file,
                elapsed_ms=elapsed_ms,
            )

        if self.presentation_window and self.presentation_window.isVisible():
            current_text = self.transcription_text_box.toPlainText()
            self.presentation_window.update_transcripts(current_text)

        if self.upload_url:
            try:
                requests.post(
                    url=self.upload_url,
                    json={
                        "kind": "transcript",
                        "text": text,
                        "mode": "replace"
                        if self.transcriber_mode
                        == RecordingTranscriberMode.APPEND_AND_CORRECT
                        else "append",
                    },
                    headers={"Content-Type": "application/json"},
                    timeout=15,
                )
            except Exception as e:
                logging.error(f"Transcript upload failed: {str(e)}")

    def on_next_translation(self, text: str, _segment_id: Optional[int] = None):
        if len(text) == 0:
            return

        if self.transcriber_mode == RecordingTranscriberMode.APPEND_BELOW:
            self.translation_text_box.moveCursor(QTextCursor.MoveOperation.End)
            if len(self.translation_text_box.toPlainText()) > 0:
                self.translation_text_box.insertPlainText(
                    self.transcription_options.line_separator
                )
            self.translation_text_box.insertPlainText(self.strip_newlines(text))
            self.translation_text_box.moveCursor(QTextCursor.MoveOperation.End)

            if self.export_enabled and self.translation_export_file:
                if self.export_file_type == "csv":
                    self.write_csv_export(
                        self.translation_export_file, text, self.export_max_entries
                    )
                else:
                    self.write_txt_export(
                        self.translation_export_file,
                        text,
                        "a",
                        self.export_max_entries,
                        self.transcription_options.line_separator,
                    )

        elif self.transcriber_mode == RecordingTranscriberMode.APPEND_ABOVE:
            self.translation_text_box.moveCursor(QTextCursor.MoveOperation.Start)
            self.translation_text_box.insertPlainText(self.strip_newlines(text))
            self.translation_text_box.insertPlainText(
                self.transcription_options.line_separator
            )
            self.translation_text_box.moveCursor(QTextCursor.MoveOperation.Start)

            if self.export_enabled and self.translation_export_file:
                if self.export_file_type == "csv":
                    existing_columns = []
                    if os.path.isfile(self.translation_export_file):
                        raw = self.read_export_file(self.translation_export_file)
                        if raw.strip():
                            reader = csv.reader(io.StringIO(raw))
                            for row in reader:
                                existing_columns = row
                                break
                    new_columns = [text] + existing_columns
                    if self.export_max_entries > 0:
                        new_columns = new_columns[: self.export_max_entries]
                    buf = io.StringIO()
                    writer = csv.writer(buf)
                    writer.writerow(new_columns)
                    self.write_to_export_file(
                        self.translation_export_file, buf.getvalue(), mode="w"
                    )
                else:
                    self.write_txt_export(
                        self.translation_export_file,
                        text,
                        "prepend",
                        self.export_max_entries,
                        self.transcription_options.line_separator,
                    )

        elif self.transcriber_mode == RecordingTranscriberMode.APPEND_AND_CORRECT:
            self.process_transcription_merge(
                text,
                self.translations,
                self.translation_text_box,
                self.translation_export_file,
            )

        self.translation_meta_label.setText(
            _("Translating")
            if self.current_status == self.RecordingStatus.RECORDING
            else _("Completed")
        )

        if self.presentation_window and self.presentation_window.isVisible():
            current_translation = self.translation_text_box.toPlainText()
            self.presentation_window.update_translations(current_translation)

        if self.upload_url:
            try:
                requests.post(
                    url=self.upload_url,
                    json={
                        "kind": "translation",
                        "text": text,
                        "mode": "replace"
                        if self.transcriber_mode
                        == RecordingTranscriberMode.APPEND_AND_CORRECT
                        else "append",
                    },
                    headers={"Content-Type": "application/json"},
                    timeout=15,
                )
            except Exception as e:
                logging.error(f"Translation upload failed: {str(e)}")

    def stop_recording(self):
        self._recording_timer.stop()
        if self.transcriber is not None:
            self.transcriber.stop_recording()

        if self.translator is not None:
            self.translator.stop()

        self.record_button.setDisabled(True)

    def on_transcriber_finished(self):
        self.set_recording_status_stopped()
        self.reset_recording_amplitude_listener()
        self.transcription_stopped.emit()

    def on_transcriber_error(self, error: str):
        self.reset_record_button()
        if self.live_transcript_view.transcript_model.segment_count() == 0:
            self._has_recorded_session = False
        self.set_recording_status_stopped()
        self.reset_recording_amplitude_listener()
        self.transcription_stopped.emit()
        QMessageBox.critical(
            self,
            "",
            _("An error occurred while starting a new recording:")
            + error
            + ". "
            + _(
                "Please check your audio devices or check the application logs for more information."
            ),
        )

    def on_cancel_model_progress_dialog(self):
        self._cancel_model_loader()
        self.reset_model_download()
        self._has_recorded_session = False
        self.set_recording_status_stopped()
        self.reset_recording_amplitude_listener()
        self.record_button.setDisabled(False)

    def reset_model_download(self):
        if self.model_download_progress_dialog is not None:
            self.model_download_progress_dialog.canceled.disconnect(
                self.on_cancel_model_progress_dialog
            )
            self.model_download_progress_dialog.close()
            self.model_download_progress_dialog = None

    def reset_recording_controls(self):
        self.transcription_text_box.setPlaceholderText("")
        self.reset_record_button()
        self.reset_model_download()

    def reset_record_button(self):
        self.record_button.setEnabled(True)

    def on_recording_amplitude_changed(self, amplitude: float):
        self.audio_meter_widget.update_amplitude(amplitude)

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._closing:
            self._do_close()
            super().closeEvent(event)
            return

        if (
            self.current_status == self.RecordingStatus.RECORDING
            or self.transcription_thread is not None
            or self.translation_thread is not None
        ):
            event.ignore()
            self._closing = True

            self._cancel_model_loader()

            self.stop_recording()

            self._close_waiting_threads = []
            for thread in (self.transcription_thread, self.translation_thread):
                try:
                    if thread is not None and thread.isRunning():
                        self._close_waiting_threads.append(thread)
                        thread.finished.connect(self._on_close_thread_finished)
                except RuntimeError:
                    pass

            if not self._close_waiting_threads:
                self._on_close_transcriber_finished()
            return

        self._do_close()
        super().closeEvent(event)

    def _cleanup_transcription_thread(self):
        thread = self.transcription_thread
        self.transcription_thread = None
        if thread is not None:
            try:
                thread.wait()
                thread.deleteLater()
            except RuntimeError:
                pass

    def _on_transcription_thread_finished(self):
        self._cleanup_transcription_thread()

    def _on_close_thread_finished(self):
        thread = self.sender()
        try:
            thread.wait()
        except RuntimeError:
            pass

        if thread in self._close_waiting_threads:
            self._close_waiting_threads.remove(thread)
        if self._close_waiting_threads:
            return

        self._on_close_transcriber_finished()

    def _on_close_transcriber_finished(self):
        self._cleanup_transcription_thread()
        self.close()

    def _do_close(self):
        self._recording_timer.stop()
        self._text_size_save_timer.stop()
        self._cancel_model_loader()
        self.reset_model_download()

        if self.presentation_window:
            self.presentation_window.close()
            self.presentation_window = None

        if self.recording_amplitude_listener is not None:
            self.recording_amplitude_listener.stop_recording()
            self.recording_amplitude_listener.deleteLater()
            self.recording_amplitude_listener = None

        if self.translator is not None:
            self.translator.stop()

        if self.translation_thread is not None:
            self.translation_thread.quit()

        if not self.transcription_options.use_default_language:
            self.settings.set_value(
                Settings.Key.RECORDING_TRANSCRIBER_LANGUAGE,
                self.transcription_options.language,
            )
        self.settings.set_value(
            Settings.Key.RECORDING_TRANSCRIBER_TASK, self.transcription_options.task
        )
        self.settings.set_value(
            Settings.Key.RECORDING_TRANSCRIBER_INITIAL_PROMPT,
            self.transcription_options.initial_prompt,
        )
        if not self.transcription_options.use_default_model:
            self.settings.set_value(
                Settings.Key.RECORDING_TRANSCRIBER_MODEL, self.transcription_options.model
            )
        self.settings.set_value(
            Settings.Key.RECORDING_TRANSCRIBER_ENABLE_LLM_TRANSLATION,
            self.transcription_options.enable_llm_translation,
        )
        self.settings.set_value(
            Settings.Key.RECORDING_TRANSCRIBER_LLM_MODEL,
            self.transcription_options.llm_model,
        )
        self.settings.set_value(
            Settings.Key.RECORDING_TRANSCRIBER_LLM_PROMPT,
            self.transcription_options.llm_prompt,
        )
        self.settings.set_value(
            Settings.Key.RECORDING_TRANSCRIBER_SILENCE_THRESHOLD,
            self.transcription_options.silence_threshold,
        )
        self.settings.set_value(
            Settings.Key.RECORDING_TRANSCRIBER_LINE_SEPARATOR,
            self.transcription_options.line_separator,
        )
        self.settings.set_value(
            Settings.Key.RECORDING_TRANSCRIBER_TRANSCRIPTION_STEP,
            self.transcription_options.transcription_step,
        )
