import logging
import os
import platform
from html import escape
from typing import Optional
from uuid import UUID

from PyQt6 import sip
from PyQt6.QtCore import QEvent, QSignalBlocker, QSize, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPalette, QTextCharFormat, QTextCursor
from PyQt6.QtSql import QSqlRecord
from PyQt6.QtWidgets import (
    QAbstractItemDelegate,
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from buzz.db.entity.transcription import Transcription
from buzz.db.service.transcription_service import TranscriptionService
from buzz.locale import _
from buzz.paths import file_path_as_title
from buzz.settings.settings import Settings
from buzz.settings.shortcut import Shortcut
from buzz.settings.shortcuts import Shortcuts
from buzz.speaker_transcript import SPEAKER_COLORS, group_speaker_segments
from buzz.store.keyring_store import Key, get_password
from buzz.transcriber.file_transcriber import is_video_file
from buzz.transcriber.transcriber import TranscriptionOptions, get_language_names
from buzz.translator import Translator
from buzz.widgets.audio_player import AudioPlayer
from buzz.widgets.icon import (
    FileDownloadIcon,
    ResizeIcon,
    ScrollToCurrentIcon,
    SpeakerIdentificationIcon,
    TranslateIcon,
    VisibilityIcon,
)
from buzz.widgets.jobs_page_widget import SearchInputBox
from buzz.widgets.preferences_dialog.models.file_transcription_preferences import (
    FileTranscriptionPreferences,
)
from buzz.widgets.text_display_box import TextDisplayBox
from buzz.widgets.theme import (
    COLORS,
    SPEAKER_BADGE_STYLES,
    app_icon,
    ensure_widget_theme,
    format_duration_short,
    probe_media_duration_ms,
    svg_icon,
    svg_pixmap,
)
from buzz.widgets.toolbar import ToolBar
from buzz.widgets.transcriber.advanced_settings_dialog import AdvancedSettingsDialog
from buzz.widgets.transcription_viewer.export_transcription_menu import (
    ExportTranscriptionMenu,
)
from buzz.widgets.transcription_viewer.transcription_resizer_widget import (
    TranscriptionResizerWidget,
)
from buzz.widgets.transcription_viewer.transcription_segments_editor_widget import (
    Column,
    TranscriptionSegmentsEditorWidget,
)
from buzz.widgets.transcription_viewer.transcription_view_mode_tool_button import (
    TranscriptionViewModeToolButton,
    ViewMode,
)
from buzz.widgets.transcription_viewer.waveform_seek_bar import WaveformSeekBar
from buzz.widgets.video_player import VideoPlayer

if not (platform.system() == "Darwin" and platform.machine() == "x86_64"):
    from buzz.widgets.transcription_viewer.speaker_identification_widget import (
        SpeakerIdentificationWidget,
    )


class SpeakerFilterButton(QPushButton):
    """Speaker filter pill inside the right-hand Speakers panel (Screen 4)."""

    def __init__(
        self,
        speaker_value: Optional[str],
        label: str,
        count: int,
        badge_index: Optional[int] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.speaker_value = speaker_value
        self.setObjectName("speakerFilterButton")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 0, 8, 0)
        layout.setSpacing(8)

        if badge_index is None:
            icon_lbl = QLabel(self)
            icon_lbl.setFixedSize(25, 25)
            icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            icon_lbl.setPixmap(svg_pixmap("people", COLORS["ink"], 16))
            icon_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            layout.addWidget(icon_lbl)
        else:
            fg, bg = SPEAKER_BADGE_STYLES[badge_index % len(SPEAKER_BADGE_STYLES)]
            badge_lbl = QLabel(str(badge_index + 1), self)
            badge_lbl.setFixedSize(25, 25)
            badge_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            badge_lbl.setStyleSheet(
                f"background-color: {bg}; color: {fg}; border-radius: 6px; "
                f"font-size: 12px; font-weight: 700;"
            )
            badge_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            layout.addWidget(badge_lbl)

        name_lbl = QLabel(label, self)
        name_lbl.setStyleSheet(
            f"color: {COLORS['ink']}; font-size: 13px; font-weight: 600; background: transparent;"
        )
        name_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(name_lbl, 1)

        count_lbl = QLabel(str(count), self)
        count_lbl.setStyleSheet(
            f"color: {COLORS['muted']}; font-size: 13px; font-weight: 600; background: transparent;"
        )
        count_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(count_lbl)


class ReviewHeaderLabel(QLabel):
    def __init__(
        self, text: str, elide_mode: Qt.TextElideMode, parent: QWidget
    ) -> None:
        super().__init__(parent)
        self._elide_mode = elide_mode
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.set_full_text(text)

    def set_full_text(self, text: str) -> None:
        self._full_text = text
        self.setAccessibleName(text)
        self.setToolTip(f"<qt>{escape(text)}</qt>")
        self._update_visible_text()

    def _update_visible_text(self) -> None:
        self.setText(
            self.fontMetrics().elidedText(
                self._full_text, self._elide_mode, self.contentsRect().width()
            )
        )

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_visible_text()


class TranscriptionViewerWidget(QWidget):
    AUDIO_PLAYER_MAX_HEIGHT = 80
    MINIMUM_WIDTH = 800
    VIDEO_SPLITTER_SIZES_KEY = "video_splitter_sizes_v2"
    resize_button_clicked = pyqtSignal()
    viewer_closed = pyqtSignal(UUID, bool)
    back_requested = pyqtSignal()
    transcription: Transcription
    settings = Settings()

    def __init__(
        self,
        transcription: Transcription,
        transcription_service: TranscriptionService,
        shortcuts: Shortcuts,
        parent: Optional["QWidget"] = None,
        flags: Qt.WindowType = Qt.WindowType.Widget,
        transcriptions_updated_signal: Optional[pyqtSignal] = None,
        embedded: bool = False,
        duration_ms: Optional[int] = None,
    ) -> None:
        super().__init__(parent, flags)
        ensure_widget_theme(self)
        self.setObjectName("reviewPage")

        self.transcription = transcription
        self.transcription_service = transcription_service
        self.shortcuts = shortcuts
        self._embedded = embedded
        self._duration_override_ms = duration_ms
        self._selected_speaker_filter: Optional[str] = None
        self._active_segment_row = -1
        self._is_playing = False
        self._resolved_duration_ms = 0

        self.setMinimumWidth(self.MINIMUM_WIDTH)
        self.setMinimumHeight(500)
        self.setWindowTitle(file_path_as_title(transcription.file))
        self.setWindowIcon(app_icon())

        self.transcription_resizer_dialog = None
        self.speaker_identification_dialog = None
        self.speaker_identification_button = None
        self.transcriptions_updated_signal = transcriptions_updated_signal
        self.modified = False
        self._viewer_closed_emitted = False

        self.translation_thread = None
        self.translator = None
        self.translation_requested = False
        self.view_mode = ViewMode.TIMESTAMPS

        self._init_search_debounce()
        self._load_segments_and_settings()

        self.openai_access_token = get_password(Key.OPENAI_API_KEY)
        preferences = self.load_preferences()
        (
            self.transcription_options,
            self.file_transcription_options,
        ) = preferences.to_transcription_options(
            openai_access_token=self.openai_access_token,
        )

        self._setup_translation()
        self._setup_table_widget()
        self._setup_speaker_filter()
        self._setup_media_players()
        self._setup_current_segment_frame()
        self._setup_toolbar()
        self._setup_speaker_identification_monitoring()
        self._finalize_ui()

    def _init_search_debounce(self):
        self.search_text = ""
        self.current_search_index = 0
        self.search_results = []
        self.search_debounce_timer = QTimer()
        self.search_debounce_timer.setSingleShot(True)
        self.search_debounce_timer.timeout.connect(self.perform_search)
        self._segment_search_refresh_timer = QTimer(self)
        self._segment_search_refresh_timer.setSingleShot(True)
        self._segment_search_refresh_timer.timeout.connect(self._refresh_segment_search)

    def _load_segments_and_settings(self):
        self.segment_looping_enabled = self.settings.settings.value(
            "transcription_viewer/segment_looping_enabled", False, type=bool
        )
        self.playback_controls_visible = self.settings.settings.value(
            "transcription_viewer/playback_controls_visible", False, type=bool
        )
        self.find_widget_visible = self.settings.settings.value(
            "transcription_viewer/find_widget_visible", False, type=bool
        )
        self.currently_selected_segment = None
        segments = self.transcription_service.get_transcription_segments(
            transcription_id=self.transcription.id_as_uuid
        )
        self.has_translations = any(
            (segment.translation or "").strip() for segment in segments
        )
        self.has_speakers = any(
            (segment.speaker or "").strip() for segment in segments
        )
        if self._duration_override_ms is not None and self._duration_override_ms > 0:
            self._resolved_duration_ms = self._duration_override_ms
        else:
            probed = (
                probe_media_duration_ms(self.transcription.file)
                if self.transcription.file
                else None
            )
            if probed and probed > 0:
                self._resolved_duration_ms = probed
            elif segments:
                self._resolved_duration_ms = max(s.end_time for s in segments)

    def _setup_translation(self):
        self.transcription_options_dialog = AdvancedSettingsDialog(
            transcription_options=self.transcription_options, parent=self
        )
        self.transcription_options_dialog.transcription_options_changed.connect(
            self.on_transcription_options_changed
        )
        self.transcription_options_dialog.accepted.connect(
            self.on_translation_settings_accepted
        )
        self.transcription_options_dialog.rejected.connect(
            self.on_translation_settings_rejected
        )
        self.translator = Translator(
            self.transcription_options,
            self.transcription_options_dialog,
        )
        self.translation_thread = QThread()
        self.translator.moveToThread(self.translation_thread)
        self.translation_thread.started.connect(self.translator.start)
        self.translation_thread.start()

    def _setup_table_widget(self):
        self.table_widget = TranscriptionSegmentsEditorWidget(
            transcription_id=UUID(hex=self.transcription.id),
            translator=self.translator,
            parent=self,
            card_mode=True,
        )
        self.table_widget.segment_selected.connect(self.on_segment_selected)
        self.table_widget.timestamp_being_edited.connect(
            self.on_timestamp_being_edited
        )
        self.table_widget.speakers_changed.connect(self.on_speakers_changed)
        self.table_widget.timestamp_clicked.connect(self.on_segment_timestamp_clicked)
        self.table_widget.model().dataChanged.connect(self._mark_modified)
        self.table_widget.model().dataChanged.connect(self._on_segment_data_changed)

    def _setup_speaker_filter(self):
        self.speaker_filter_frame = QFrame()
        self.speaker_filter_frame.setFrameStyle(QFrame.Shape.StyledPanel)
        self.speaker_filter_frame.setMaximumHeight(50)

        speaker_filter_layout = QHBoxLayout(self.speaker_filter_frame)
        speaker_filter_layout.setContentsMargins(10, 5, 10, 5)
        speaker_filter_layout.addWidget(QLabel(_("Speaker:")))

        self.speaker_filter_combo = QComboBox()
        self.speaker_filter_combo.setMinimumWidth(180)
        self.speaker_filter_combo.currentIndexChanged.connect(
            self._on_speaker_filter_changed
        )
        speaker_filter_layout.addWidget(self.speaker_filter_combo)
        speaker_filter_layout.addStretch()
        self.speaker_filter_frame.hide()
        self._refresh_speaker_filter()

    def _setup_media_players(self):
        self.text_display_box = TextDisplayBox(self)
        self.is_video = (
            is_video_file(self.transcription.file)
            if self.transcription.file
            else False
        )
        self.audio_player = AudioPlayer(
            file_path=self.transcription.file or "", decode_audio=not self.is_video
        )
        self.video_player = None

        self.media_player_stack = QStackedWidget()
        self.media_player_stack.addWidget(self.audio_player)
        # Keep the legacy AudioPlayer UI collapsed while its engine powers the Gen✓Sub waveform bar.
        if not self.is_video:
            self.media_player_stack.setMaximumHeight(0)

        if self.is_video:
            self.video_player = VideoPlayer(file_path=self.transcription.file or "")
            self.media_player_stack.addWidget(self.video_player)
            if not self.video_player._ffmpeg_player.has_video:
                self.media_player_stack.setMaximumHeight(0)

        self.current_media_player = None
        self.load_transcription_media()

        self.audio_player.position_ms_changed.connect(
            self.on_audio_player_position_ms_changed
        )
        self.audio_player.media_player.durationChanged.connect(
            self._on_media_duration_changed
        )
        self._audio_loader_connected = self.audio_player.audio_loader()
        if self._audio_loader_connected is not None:
            self._audio_loader_connected.done.connect(self._on_audio_samples_ready)

        self._video_loader_connected = None
        if self.video_player:
            self.video_player.position_ms_changed.connect(
                self.on_audio_player_position_ms_changed
            )
            self.video_player.media_player.durationChanged.connect(
                self._on_media_duration_changed
            )
            self._video_loader_connected = self.video_player.audio_loader()
            if self._video_loader_connected is not None:
                self._video_loader_connected.done.connect(
                    self._on_audio_samples_ready
                )

        self.audio_player.playback_state_changed.connect(
            self.on_audio_playback_state_changed
        )
        if self.video_player:
            self.video_player.media_player.playbackStateChanged.connect(
                self.on_audio_playback_state_changed
            )

    def _setup_current_segment_frame(self):
        self.current_segment_frame = QFrame()
        self.current_segment_frame.setFrameStyle(QFrame.Shape.NoFrame)

        segment_layout = QVBoxLayout(self.current_segment_frame)
        segment_layout.setContentsMargins(4, 4, 4, 4)
        segment_layout.setSpacing(0)

        self.current_segment_text = QLabel("")
        self.current_segment_text.setAlignment(
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop
        )
        self.current_segment_text.setWordWrap(True)
        self.current_segment_text.setMinimumHeight(60)
        self.current_segment_text.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred
        )

        self.current_segment_scroll_area = QScrollArea()
        self.current_segment_scroll_area.setWidget(self.current_segment_text)
        self.current_segment_scroll_area.setWidgetResizable(True)
        self.current_segment_scroll_area.setFrameStyle(QFrame.Shape.NoFrame)
        self.current_segment_scroll_area.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.current_segment_scroll_area.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )

        segment_layout.addWidget(self.current_segment_scroll_area)
        self.current_segment_frame.hide()

    def _setup_toolbar(self):
        # Secondary tools are available from the review header.
        self._legacy_toolbar = ToolBar(self)

        self.view_mode_tool_button = TranscriptionViewModeToolButton(
            self.shortcuts,
            self.has_translations,
            self.translator.translation,
            self.has_speakers,
            parent=self,
        )
        self.view_mode_tool_button.view_mode_changed.connect(
            self.on_view_mode_changed
        )
        self._legacy_toolbar.addWidget(self.view_mode_tool_button)

        self.export_transcription_menu = ExportTranscriptionMenu(
            self.transcription,
            self.transcription_service,
            self.has_translations,
            self.translator.translation,
            self,
        )

        export_tool_button = QToolButton()
        export_tool_button.setText(_("Export"))
        export_tool_button.setIcon(FileDownloadIcon(self))
        export_tool_button.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        export_tool_button.setMenu(self.export_transcription_menu)
        export_tool_button.setPopupMode(
            QToolButton.ToolButtonPopupMode.MenuButtonPopup
        )
        export_tool_button.clicked.connect(export_tool_button.showMenu)
        self._legacy_toolbar.addWidget(export_tool_button)

        translate_button = QToolButton()
        translate_button.setText(_("Translate with AI"))
        translate_button.setIcon(TranslateIcon(self))
        translate_button.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        translate_button.clicked.connect(self.on_translate_button_clicked)
        self._legacy_toolbar.addWidget(translate_button)

        resize_button = QToolButton()
        resize_button.setText(_("Resize"))
        resize_button.setObjectName("resize_button")
        resize_button.setIcon(ResizeIcon(self))
        resize_button.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        resize_button.clicked.connect(self.on_resize_button_clicked)
        self._legacy_toolbar.addWidget(resize_button)

        if not (platform.system() == "Darwin" and platform.machine() == "x86_64"):
            self.speaker_identification_button = QToolButton()
            self.speaker_identification_button.setText(_("Identify Speakers"))
            self.speaker_identification_button.setObjectName(
                "speaker_identification_button"
            )
            self.speaker_identification_button.setIcon(SpeakerIdentificationIcon(self))
            self.speaker_identification_button.setToolButtonStyle(
                Qt.ToolButtonStyle.ToolButtonTextBesideIcon
            )
            self.speaker_identification_button.clicked.connect(
                self.on_speaker_identification_button_clicked
            )
            self._legacy_toolbar.addWidget(self.speaker_identification_button)

        self.find_button = QToolButton()
        self.find_button.setText(_("Find"))
        self.find_button.setIcon(VisibilityIcon(self))
        self.find_button.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        self.find_button.setToolTip(_("Show/Hide Search Bar (Ctrl+F)"))
        self.find_button.setCheckable(True)
        self.find_button.setChecked(False)
        self.find_button.clicked.connect(self.toggle_search_bar_visibility)
        self._legacy_toolbar.addWidget(self.find_button)

        self._legacy_toolbar.hide()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 26, 32, 25)
        layout.setSpacing(17)

    def _build_review_header(self) -> QWidget:
        header = QWidget(self)
        header_layout = QVBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(6)

        # Back link row
        back_row = QHBoxLayout()
        back_row.setContentsMargins(0, 0, 0, 0)
        back_row.setSpacing(8)

        self.back_button = QToolButton(header)
        self.back_button.setObjectName("backButton")
        self.back_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.back_button.setIcon(svg_icon("back", COLORS["muted"], 16))
        self.back_button.setIconSize(QSize(16, 16))
        self.back_button.setText(_("Transcriptions"))
        self.back_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.back_button.clicked.connect(self._on_back_clicked)
        back_row.addWidget(self.back_button)
        back_row.addStretch(1)
        header_layout.addLayout(back_row)

        # Title + meta (left) and Search / Translate / Export (right)
        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(12)

        info_col = QVBoxLayout()
        info_col.setContentsMargins(0, 0, 0, 0)
        info_col.setSpacing(6)

        self.title_label = ReviewHeaderLabel(
            self._resolve_display_title(), Qt.TextElideMode.ElideMiddle, header
        )
        self.title_label.setObjectName("reviewTitle")
        info_col.addWidget(self.title_label)

        meta_row = QHBoxLayout()
        meta_row.setContentsMargins(0, 0, 0, 0)
        meta_row.setSpacing(7)

        media_icon_name = "video" if self.is_video else "wave"
        media_icon = QLabel(header)
        media_icon.setFixedSize(16, 16)
        media_icon.setPixmap(svg_pixmap(media_icon_name, COLORS["muted"], 16))
        meta_row.addWidget(media_icon)

        self.meta_label = ReviewHeaderLabel(
            self._build_meta_text(), Qt.TextElideMode.ElideRight, header
        )
        self.meta_label.setObjectName("reviewMeta")
        meta_row.addWidget(self.meta_label, 1)
        info_col.addLayout(meta_row)

        title_row.addLayout(info_col, 1)

        actions_row = QHBoxLayout()
        actions_row.setContentsMargins(0, 0, 0, 0)
        actions_row.setSpacing(7)

        self.header_search_box = SearchInputBox(
            _("Search transcript"), width=196, parent=header
        )
        self.header_search_box.text_changed.connect(self._on_header_search_changed)
        self.header_search_box.line_edit.returnPressed.connect(self.search_next_if_results)
        actions_row.addWidget(self.header_search_box)

        self.translate_btn = QPushButton(
            svg_icon("translate", COLORS["green"], 16),
            _("Translate text"),
            header,
        )
        self.translate_btn.setObjectName("secondaryButton")
        self.translate_btn.setIconSize(QSize(16, 16))
        self.translate_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.translate_btn.clicked.connect(self.on_translate_button_clicked)
        actions_row.addWidget(self.translate_btn)

        self.export_btn = QToolButton(header)
        self.export_btn.setObjectName("exportButton")
        self.export_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.export_btn.setIcon(svg_icon("download", COLORS["white"], 16))
        self.export_btn.setIconSize(QSize(16, 16))
        self.export_btn.setText(f'{_("Export")}  ▾')
        self.export_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.export_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.export_btn.setMenu(self.export_transcription_menu)
        actions_row.addWidget(self.export_btn)

        self.review_options_button = QToolButton(header)
        self.review_options_button.setObjectName("iconButton")
        self.review_options_button.setIcon(svg_icon("sliders", COLORS["green"], 18))
        self.review_options_button.setIconSize(QSize(18, 18))
        self.review_options_button.setAccessibleName(_("Advanced options"))
        self.review_options_button.setToolTip(_("Advanced options"))
        self.review_options_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.review_options_button.setCheckable(True)
        self.review_options_button.toggled.connect(self._set_review_options_visible)
        actions_row.addWidget(self.review_options_button)

        title_row.addLayout(actions_row, 0)
        title_row.setAlignment(actions_row, Qt.AlignmentFlag.AlignBottom)
        header_layout.addLayout(title_row)

        return header

    def _set_review_options_visible(self, visible: bool) -> None:
        self._commit_open_editor()
        self._legacy_toolbar.setVisible(visible)
        self.table_widget.set_card_mode(not visible)

    def _resolve_display_title(self) -> str:
        if self.transcription.name and self.transcription.name.strip():
            return self.transcription.name.strip()
        if self.transcription.file:
            base = os.path.basename(self.transcription.file)
            stem, _ext = os.path.splitext(base)
            return stem or base
        return self.transcription.url or _("Transcript")

    def _build_meta_text(self) -> str:
        parts = []
        if self.transcription.file:
            parts.append(os.path.basename(self.transcription.file))
        elif self.transcription.url:
            parts.append(self.transcription.url)

        lang = (self.transcription.language or "").strip()
        if lang:
            names = get_language_names()
            parts.append(names.get(lang, lang))

        if self._resolved_duration_ms > 0:
            parts.append(format_duration_short(self._resolved_duration_ms))

        return "  •  ".join(parts)

    def _build_speakers_panel(self) -> QFrame:
        panel = QFrame(self)
        panel.setObjectName("speakersPanel")
        panel.setFixedWidth(212)
        panel.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Maximum)

        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 14, 12, 13)
        layout.setSpacing(0)

        head_row = QHBoxLayout()
        head_row.setContentsMargins(4, 0, 4, 9)
        head_row.setSpacing(7)
        icon_lbl = QLabel(panel)
        icon_lbl.setFixedSize(16, 16)
        icon_lbl.setPixmap(svg_pixmap("people", COLORS["ink"], 16))
        head_row.addWidget(icon_lbl)
        title_lbl = QLabel(_("Speakers"), panel)
        title_lbl.setObjectName("panelHeading")
        head_row.addWidget(title_lbl)
        head_row.addStretch(1)
        layout.addLayout(head_row)

        self.speaker_buttons_container = QWidget(panel)
        self.speaker_buttons_layout = QVBoxLayout(self.speaker_buttons_container)
        self.speaker_buttons_layout.setContentsMargins(0, 0, 0, 0)
        self.speaker_buttons_layout.setSpacing(2)
        layout.addWidget(self.speaker_buttons_container)

        layout.addSpacing(10)

        foot_frame = QFrame(panel)
        foot_frame.setObjectName("speakersFoot")
        foot_layout = QHBoxLayout(foot_frame)
        foot_layout.setContentsMargins(3, 10, 3, 0)
        foot_layout.setSpacing(7)

        clock_lbl = QLabel(foot_frame)
        clock_lbl.setFixedSize(16, 16)
        clock_lbl.setPixmap(svg_pixmap("clock", COLORS["muted"], 16))
        foot_layout.addWidget(clock_lbl, 0, Qt.AlignmentFlag.AlignTop)

        hint_lbl = QLabel(_("Click a timestamp to listen from that segment."), foot_frame)
        hint_lbl.setObjectName("speakersHint")
        hint_lbl.setWordWrap(True)
        foot_layout.addWidget(hint_lbl, 1)

        layout.addWidget(foot_frame)
        return panel

    def _rebuild_speakers_panel(self) -> None:
        if not hasattr(self, "speakers_panel"):
            return
        while self.speaker_buttons_layout.count():
            item = self.speaker_buttons_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        segments = self.table_widget.segments()
        counts: dict[str, int] = {}
        order: list[str] = []
        for seg in segments:
            sp = (seg.value("speaker") or "").strip()
            if sp:
                if sp not in counts:
                    order.append(sp)
                    counts[sp] = 0
                counts[sp] += 1

        self.has_speakers = bool(order)
        self.speakers_panel.setVisible(self.has_speakers)
        if not self.has_speakers:
            self._selected_speaker_filter = None
            return

        self.speaker_panel_group = QButtonGroup(self)
        self.speaker_panel_group.setExclusive(True)

        all_btn = SpeakerFilterButton(
            None, _("All"), len(segments), badge_index=None, parent=self.speaker_buttons_container
        )
        all_btn.setChecked(self._selected_speaker_filter is None)
        all_btn.clicked.connect(lambda: self._select_speaker_filter(None))
        self.speaker_panel_group.addButton(all_btn)
        self.speaker_buttons_layout.addWidget(all_btn)

        for idx, speaker in enumerate(order):
            btn = SpeakerFilterButton(
                speaker,
                speaker,
                counts[speaker],
                badge_index=idx,
                parent=self.speaker_buttons_container,
            )
            btn.setChecked(self._selected_speaker_filter == speaker)
            btn.clicked.connect(
                lambda checked=False, sp=speaker: self._select_speaker_filter(sp)
            )
            self.speaker_panel_group.addButton(btn)
            self.speaker_buttons_layout.addWidget(btn)

    def _select_speaker_filter(self, speaker: Optional[str]) -> None:
        self._selected_speaker_filter = speaker
        if self.view_mode == ViewMode.SPEAKERS:
            self.speaker_filter_combo.setCurrentIndex(
                self.speaker_filter_combo.findData(speaker)
            )
        elif self.view_mode == ViewMode.TIMESTAMPS and self.search_text:
            self.perform_search(highlight=False)
        else:
            self._apply_inline_filters()

    def _on_header_search_changed(self, text: str) -> None:
        with QSignalBlocker(self.search_input):
            self.search_input.setText(text)
        self.search_debounce_timer.stop()
        self.search_text = text.strip()
        if self.search_text:
            self.perform_search(highlight=self.view_mode != ViewMode.TIMESTAMPS)
        else:
            self._reset_search_results()

    def _apply_inline_filters(self) -> None:
        if self.view_mode != ViewMode.TIMESTAMPS:
            return
        shown = self.table_widget.apply_segment_filter(
            speaker=self._selected_speaker_filter,
            query=self.search_text,
        )
        self._update_segment_count_label(shown)

    def _update_segment_count_label(self, count: Optional[int] = None) -> None:
        if not hasattr(self, "segment_count_label"):
            return
        if count is None:
            count = self.table_widget.model().rowCount()
        if count > 0:
            self.segment_count_label.setText(
                _("{count} segments").format(count=count)
            )
        else:
            self.segment_count_label.setText(_("No results"))

    def _build_player_bar(self) -> QFrame:
        bar = QFrame(self)
        bar.setObjectName("playerBar")
        bar.setFixedHeight(110)

        layout = QHBoxLayout(bar)
        layout.setContentsMargins(13, 12, 16, 12)
        layout.setSpacing(15)

        # Transport buttons (prev / play-pause / next)
        transport_widget = QWidget(bar)
        transport_widget.setFixedWidth(137)
        transport_layout = QHBoxLayout(transport_widget)
        transport_layout.setContentsMargins(0, 0, 0, 0)
        transport_layout.setSpacing(4)
        transport_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.prev_segment_button = QToolButton(transport_widget)
        self.prev_segment_button.setObjectName("transportButton")
        self.prev_segment_button.setIcon(svg_icon("previous", COLORS["green"], 18))
        self.prev_segment_button.setIconSize(QSize(18, 18))
        self.prev_segment_button.setToolTip(_("Previous segment"))
        self.prev_segment_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.prev_segment_button.clicked.connect(lambda: self.step_segment(-1))
        transport_layout.addWidget(self.prev_segment_button)

        self.play_toggle_button = QToolButton(transport_widget)
        self.play_toggle_button.setObjectName("playToggleButton")
        self.play_toggle_button.setIcon(svg_icon("play-fill", COLORS["white"], 18))
        self.play_toggle_button.setIconSize(QSize(18, 18))
        self.play_toggle_button.setToolTip(_("Play"))
        self.play_toggle_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.play_toggle_button.clicked.connect(self.toggle_audio_playback)
        transport_layout.addWidget(self.play_toggle_button)

        self.next_segment_button = QToolButton(transport_widget)
        self.next_segment_button.setObjectName("transportButton")
        self.next_segment_button.setIcon(svg_icon("next", COLORS["green"], 18))
        self.next_segment_button.setIconSize(QSize(18, 18))
        self.next_segment_button.setToolTip(_("Next segment"))
        self.next_segment_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.next_segment_button.clicked.connect(lambda: self.step_segment(1))
        transport_layout.addWidget(self.next_segment_button)

        layout.addWidget(transport_widget)

        # Center waveform seek bar
        self.waveform_bar = WaveformSeekBar(bar)
        self.waveform_bar.set_duration_ms(self._resolved_duration_ms)
        self.waveform_bar.seek_requested.connect(self._on_waveform_seek_requested)
        layout.addWidget(self.waveform_bar, 1)

        # Right tail: elapsed/duration + speed selector
        tail_widget = QWidget(bar)
        tail_widget.setFixedWidth(120)
        tail_layout = QVBoxLayout(tail_widget)
        tail_layout.setContentsMargins(0, 0, 0, 0)
        tail_layout.setSpacing(6)
        tail_layout.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.player_time_label = QLabel(tail_widget)
        self.player_time_label.setObjectName("playerTimeLabel")
        self.player_time_label.setTextFormat(Qt.TextFormat.RichText)
        self.player_time_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        tail_layout.addWidget(self.player_time_label)

        self.player_speed_combo = QComboBox(tail_widget)
        self.player_speed_combo.setObjectName("speedCombo")
        self.player_speed_combo.addItems(["0,75×", "1×", "1,25×", "1,5×", "2×"])
        self.player_speed_combo.setCurrentIndex(1)
        self.player_speed_combo.currentTextChanged.connect(self._on_player_speed_changed)
        tail_layout.addWidget(self.player_speed_combo, 0, Qt.AlignmentFlag.AlignRight)

        layout.addWidget(tail_widget)
        self._update_player_time_label(0, self._resolved_duration_ms)
        return bar

    def _update_player_time_label(self, position_ms: int, duration_ms: int) -> None:
        if not hasattr(self, "player_time_label"):
            return
        pos_str = format_duration_short(position_ms)
        dur_str = format_duration_short(duration_ms if duration_ms > 0 else self._resolved_duration_ms)
        self.player_time_label.setText(
            f'<b>{pos_str}</b> <span style="color:{COLORS["muted"]};">/ {dur_str}</span>'
        )

    def _on_media_duration_changed(self, duration_ms: int) -> None:
        if duration_ms > 0:
            self._resolved_duration_ms = duration_ms
            if hasattr(self, "waveform_bar"):
                self.waveform_bar.set_duration_ms(duration_ms)
            if hasattr(self, "meta_label"):
                self.meta_label.set_full_text(self._build_meta_text())
            pos = self.current_media_player.position_ms if self.current_media_player else 0
            self._update_player_time_label(pos, duration_ms)

    def _on_audio_samples_ready(self) -> None:
        if sip.isdeleted(self):
            return
        samples = self._decoded_samples()
        if samples is not None and hasattr(self, "waveform_bar"):
            self.waveform_bar.set_audio_samples(samples)
        if self.current_media_player and self.current_media_player.duration_ms > 0:
            self._on_media_duration_changed(self.current_media_player.duration_ms)

    def _on_waveform_seek_requested(self, position_ms: int) -> None:
        if self.current_media_player:
            self.current_media_player.set_position(position_ms)
        self._sync_position_ui(position_ms)

    def _on_player_speed_changed(self, speed_text: str) -> None:
        normalized = speed_text.replace("×", "x").replace(",", ".")
        self.on_speed_changed(normalized)

    def _on_back_clicked(self) -> None:
        if self._embedded:
            self.back_requested.emit()
        else:
            self.close()

    def step_segment(self, delta: int) -> None:
        segments = self.table_widget.segments()
        if not segments:
            return
        base = self._active_segment_row if self._active_segment_row >= 0 else 0
        next_idx = max(0, min(len(segments) - 1, base + delta))
        start_ms = int(segments[next_idx].value("start_time") or 0)
        self.on_segment_timestamp_clicked(next_idx, start_ms, autoplay=False)

    def on_segment_timestamp_clicked(self, row: int, start_ms: int, *, autoplay: bool = True) -> None:
        self._active_segment_row = row
        self.table_widget.set_active_segment_row(row, is_playing=self._is_playing)
        if 0 <= row < self.table_widget.model().rowCount():
            self.currently_selected_segment = self.table_widget.model().record(row)
            self._update_segment_loop_range(self.currently_selected_segment)
        if self.current_media_player:
            self.current_media_player.set_position(start_ms)
            if autoplay and not self.current_media_player.is_playing():
                self.current_media_player.play()
        self._sync_position_ui(start_ms, active_row_override=row)

    def set_preview_playback_state(self, position_ms: int, playing: bool = True) -> None:
        """Helper used for deterministic state synchronization and visual checks."""
        self._is_playing = playing
        self._update_play_button_visual(playing)
        self._sync_position_ui(position_ms)

    def _update_play_button_visual(self, playing: bool) -> None:
        if not hasattr(self, "play_toggle_button"):
            return
        if playing:
            self.play_toggle_button.setIcon(svg_icon("pause", COLORS["white"], 18))
            self.play_toggle_button.setToolTip(_("Pause"))
        else:
            self.play_toggle_button.setIcon(svg_icon("play-fill", COLORS["white"], 18))
            self.play_toggle_button.setToolTip(_("Play"))

    def _sync_position_ui(
        self, position_ms: int, active_row_override: Optional[int] = None
    ) -> None:
        duration_ms = (
            self.current_media_player.duration_ms
            if self.current_media_player and self.current_media_player.duration_ms > 0
            else self._resolved_duration_ms
        )
        if hasattr(self, "waveform_bar"):
            self.waveform_bar.set_duration_ms(duration_ms)
            self.waveform_bar.set_position_ms(position_ms)
        self._update_player_time_label(position_ms, duration_ms)

        if active_row_override is not None:
            row = active_row_override
        else:
            row = self.table_widget.find_segment_index_at(position_ms)
            if row == -1:
                segs = self.table_widget.segments()
                for idx, seg in enumerate(segs):
                    if int(seg.value("start_time") or 0) <= position_ms:
                        row = idx
        if row != -1:
            self._active_segment_row = row
            self.table_widget.set_active_segment_row(row, is_playing=self._is_playing)

    def _finalize_ui(self):
        self.create_search_bar()
        self.create_loop_controls()
        layout = self.layout()

        # 1. Top Review Header
        self.review_header = self._build_review_header()
        layout.addWidget(self.review_header, 0)
        layout.addWidget(self._legacy_toolbar, 0)

        # Optional collapsible legacy search / loop / speaker filter bars (hidden by default)
        layout.addWidget(self.search_frame, 0)
        layout.addWidget(self.speaker_filter_frame, 0)
        layout.addWidget(self.loop_controls_frame, 0)

        # 2. Middle Review Grid: Transcript panel (left) + Speakers panel (right)
        review_grid = QHBoxLayout()
        review_grid.setContentsMargins(0, 0, 0, 0)
        review_grid.setSpacing(15)

        transcript_panel = QFrame(self)
        transcript_panel.setObjectName("transcriptPanel")
        transcript_layout = QVBoxLayout(transcript_panel)
        transcript_layout.setContentsMargins(1, 1, 1, 1)
        transcript_layout.setSpacing(0)

        list_head = QFrame(transcript_panel)
        list_head.setObjectName("listHead")
        list_head_layout = QHBoxLayout(list_head)
        list_head_layout.setContentsMargins(17, 0, 17, 0)
        list_head_layout.setSpacing(12)

        list_title = QLabel(_("Transcript"), list_head)
        list_title.setObjectName("panelHeading")
        list_head_layout.addWidget(list_title)
        list_head_layout.addStretch(1)

        self.segment_count_label = QLabel("", list_head)
        self.segment_count_label.setObjectName("panelCount")
        list_head_layout.addWidget(self.segment_count_label)
        transcript_layout.addWidget(list_head)

        self.media_splitter = QSplitter(Qt.Orientation.Vertical)
        self.media_splitter.setHandleWidth(4)
        self.media_splitter.addWidget(self.table_widget)
        self.media_splitter.addWidget(self.media_player_stack)
        self.media_splitter.setCollapsible(0, False)
        self.media_splitter.setCollapsible(1, True)
        self.media_splitter.setStretchFactor(0, 1)
        self.media_splitter.setStretchFactor(1, 0)
        self.media_splitter.splitterMoved.connect(self.on_splitter_moved)

        transcript_layout.addWidget(self.media_splitter, 1)
        transcript_layout.addWidget(self.text_display_box, 1)
        transcript_layout.addWidget(self.current_segment_frame, 0)

        review_grid.addWidget(transcript_panel, 1)

        self.speakers_panel = self._build_speakers_panel()
        review_grid.addWidget(self.speakers_panel, 0, Qt.AlignmentFlag.AlignTop)

        layout.addLayout(review_grid, 1)

        # 3. Bottom Waveform Player Bar
        self.player_bar = self._build_player_bar()
        layout.addWidget(self.player_bar, 0)

        self.current_segment_frame.hide()
        self.setLayout(layout)
        self.setup_shortcuts()
        self.restore_ui_state()
        if not self._embedded:
            self.load_geometry()
        self._rebuild_speakers_panel()
        self._update_segment_count_label()
        self.reset_view()

    def load_transcription_media(self):
        if self.is_video and self.video_player:
            self.media_player_stack.setCurrentWidget(self.video_player)
            self.current_media_player = self.video_player
        else:
            self.media_player_stack.setCurrentWidget(self.audio_player)
            self.current_media_player = self.audio_player

        if hasattr(self, "media_splitter"):
            self.load_splitter_sizes()

    def restore_ui_state(self):
        """Restore UI state from settings"""
        if self.playback_controls_visible:
            self.show_loop_controls()

        if self.find_widget_visible:
            self.show_search_bar()

    def create_search_bar(self):
        """Create the search bar widget (shown via Ctrl+F)"""
        self.search_frame = QFrame()
        self.search_frame.setFrameStyle(QFrame.Shape.StyledPanel)
        self.search_frame.setMaximumHeight(60)

        search_layout = QHBoxLayout(self.search_frame)
        search_layout.setContentsMargins(10, 5, 10, 5)

        search_label = QLabel(_("Find:"))
        search_label.setStyleSheet("font-weight: bold;")
        search_layout.addWidget(search_label)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText(_("Enter text to find..."))
        self.search_input.textChanged.connect(self.on_search_text_changed)
        self.search_input.returnPressed.connect(self.search_next)
        self.search_input.setMinimumWidth(300)
        self.search_input.installEventFilter(self)
        search_layout.addWidget(self.search_input)

        self.search_prev_button = QPushButton("↑")
        self.search_prev_button.setToolTip(_("Previous match (Shift+Enter)"))
        self.search_prev_button.clicked.connect(self.search_previous)
        self.search_prev_button.setEnabled(False)
        self.search_prev_button.setMaximumWidth(40)
        self.search_prev_button.setMinimumHeight(30)
        search_layout.addWidget(self.search_prev_button)

        self.search_next_button = QPushButton("↓")
        self.search_next_button.setToolTip(_("Next match (Ctrl+Enter)"))
        self.search_next_button.clicked.connect(self.search_next)
        self.search_next_button.setEnabled(False)
        self.search_next_button.setMaximumWidth(40)
        self.search_next_button.setMinimumHeight(30)
        search_layout.addWidget(self.search_next_button)

        self.clear_search_button = QPushButton(_("Clear"))
        self.clear_search_button.clicked.connect(self.clear_search)
        self.clear_search_button.setMaximumWidth(80)
        self.clear_search_button.setMinimumHeight(30)
        search_layout.addWidget(self.clear_search_button)

        self.search_results_label = QLabel("")
        self.search_results_label.setStyleSheet(f"color: {COLORS['muted']};")
        search_layout.addWidget(self.search_results_label)

        search_layout.addStretch()
        self.search_frame.hide()

    def create_loop_controls(self):
        """Create the loop controls widget"""
        self.loop_controls_frame = QFrame()
        self.loop_controls_frame.setFrameStyle(QFrame.Shape.StyledPanel)
        self.loop_controls_frame.setMaximumHeight(50)

        loop_layout = QHBoxLayout(self.loop_controls_frame)
        loop_layout.setContentsMargins(10, 5, 10, 5)
        loop_layout.setSpacing(8)

        loop_label = QLabel(_("Playback Controls:"))
        loop_label.setStyleSheet("font-weight: bold;")
        loop_layout.addWidget(loop_label)

        self.loop_toggle = QCheckBox(_("Loop Segment"))
        self.loop_toggle.setChecked(self.segment_looping_enabled)
        self.loop_toggle.setToolTip(
            _("Enable/disable looping when clicking on transcript segments")
        )
        self.loop_toggle.toggled.connect(self.on_loop_toggle_changed)
        loop_layout.addWidget(self.loop_toggle)

        self.follow_audio_enabled = self.settings.settings.value(
            "transcription_viewer/follow_audio_enabled", False, type=bool
        )
        self.follow_audio_toggle = QCheckBox(_("Follow Audio"))
        self.follow_audio_toggle.setChecked(self.follow_audio_enabled)
        self.follow_audio_toggle.setToolTip(
            _(
                "Enable/disable following the current audio position in the transcript. When enabled, automatically scrolls to current text."
            )
        )
        self.follow_audio_toggle.toggled.connect(self.on_follow_audio_toggle_changed)
        loop_layout.addWidget(self.follow_audio_toggle)

        separator1 = QFrame()
        separator1.setFrameShape(QFrame.Shape.VLine)
        separator1.setFrameShadow(QFrame.Shadow.Sunken)
        separator1.setMaximumHeight(20)
        loop_layout.addWidget(separator1)

        speed_label = QLabel(_("Speed:"))
        speed_label.setStyleSheet("font-weight: bold;")
        loop_layout.addWidget(speed_label)

        self.speed_combo = QComboBox()
        self.speed_combo.setEditable(True)
        self.speed_combo.addItems(["0.5x", "0.75x", "1x", "1.25x", "1.5x", "2x"])
        self.speed_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.speed_combo.currentTextChanged.connect(self.on_speed_changed)
        self.speed_combo.setMaximumWidth(80)
        loop_layout.addWidget(self.speed_combo)

        self.speed_down_btn = QPushButton("-")
        self.speed_down_btn.setMaximumWidth(40)
        self.speed_down_btn.setMinimumHeight(30)
        self.speed_down_btn.clicked.connect(self.decrease_speed)
        loop_layout.addWidget(self.speed_down_btn)

        self.speed_up_btn = QPushButton("+")
        self.speed_up_btn.setMaximumWidth(40)
        self.speed_up_btn.setMinimumHeight(30)
        self.speed_up_btn.clicked.connect(self.increase_speed)
        loop_layout.addWidget(self.speed_up_btn)

        self.initialize_speed_control()

        separator2 = QFrame()
        separator2.setFrameShape(QFrame.Shape.VLine)
        separator2.setFrameShadow(QFrame.Shadow.Sunken)
        separator2.setMaximumHeight(20)
        loop_layout.addWidget(separator2)

        self.scroll_to_current_button = QPushButton(_("Scroll to Current"))
        self.scroll_to_current_button.setIcon(ScrollToCurrentIcon(self))
        self.scroll_to_current_button.setToolTip(
            _("Scroll to the currently spoken text")
        )
        self.scroll_to_current_button.clicked.connect(
            self.on_scroll_to_current_button_clicked
        )
        self.scroll_to_current_button.setMinimumHeight(30)
        self.scroll_to_current_button.setStyleSheet("QPushButton { padding: 4px 8px; }")
        loop_layout.addWidget(self.scroll_to_current_button)

        loop_layout.addStretch()
        self.loop_controls_frame.hide()

    def show_loop_controls(self):
        self.loop_controls_frame.show()
        self.playback_controls_visible = True
        self.settings.settings.setValue(
            "transcription_viewer/playback_controls_visible",
            self.playback_controls_visible,
        )

    def hide_loop_controls(self):
        self.loop_controls_frame.hide()
        self.playback_controls_visible = False
        self.settings.settings.setValue(
            "transcription_viewer/playback_controls_visible",
            self.playback_controls_visible,
        )

    def toggle_playback_controls_visibility(self):
        if self.loop_controls_frame.isVisible():
            self.hide_loop_controls()
        else:
            self.show_loop_controls()

    def _decoded_samples(self):
        if self.current_media_player is None or sip.isdeleted(self.current_media_player):
            return None
        return self.current_media_player.decoded_samples()

    def _decoding_audio(self):
        if self.current_media_player is None or sip.isdeleted(self.current_media_player):
            return None
        return self.current_media_player.audio_loader()

    def toggle_audio_playback(self):
        if self.current_media_player is None:
            return
        if self.current_media_player.is_playing():
            self.current_media_player.pause()
        else:
            self.current_media_player.play()

    def replay_current_segment(self):
        if self.currently_selected_segment is None:
            return
        start_time = self.currently_selected_segment.value("start_time")
        if self.current_media_player:
            self.current_media_player.set_position(start_time)
        if self.current_media_player and not self.current_media_player.is_playing():
            self.current_media_player.play()

    def decrease_segment_start(self):
        self._adjust_segment_timestamp("start_time", -500)

    def increase_segment_start(self):
        self._adjust_segment_timestamp("start_time", 500)

    def decrease_segment_end(self):
        self._adjust_segment_timestamp("end_time", -500)

    def increase_segment_end(self):
        self._adjust_segment_timestamp("end_time", 500)

    def _adjust_segment_timestamp(self, field: str, delta_ms: int):
        if self.currently_selected_segment is None:
            return

        segment_id = self.currently_selected_segment.value("id")
        segments = self.table_widget.segments()
        current_row = -1
        for i, segment in enumerate(segments):
            if segment.value("id") == segment_id:
                current_row = i
                break

        if current_row == -1:
            return

        start_col = Column.START.value
        end_col = Column.END.value

        current_start_time = self.table_widget.model().record(current_row).value("start_time")
        current_end_time = self.table_widget.model().record(current_row).value("end_time")

        current_value = current_start_time if field == "start_time" else current_end_time
        new_value = current_value + delta_ms

        if field == "start_time":
            new_value = max(0, new_value)
            if new_value >= current_end_time:
                return
            if current_row > 0:
                prev_segment = self.table_widget.model().record(current_row - 1)
                prev_end = prev_segment.value("end_time")
                if new_value < prev_end:
                    if new_value <= prev_segment.value("start_time"):
                        return
                    self.table_widget.model().setData(
                        self.table_widget.model().index(current_row - 1, end_col),
                        new_value,
                    )
        else:
            if new_value <= current_start_time:
                return
            if current_row < len(segments) - 1:
                next_segment = self.table_widget.model().record(current_row + 1)
                next_start = next_segment.value("start_time")
                if new_value > next_start:
                    if new_value >= next_segment.value("end_time"):
                        return
                    self.table_widget.model().setData(
                        self.table_widget.model().index(current_row + 1, start_col),
                        new_value,
                    )

        column = start_col if field == "start_time" else end_col
        self.table_widget.model().setData(
            self.table_widget.model().index(current_row, column),
            new_value,
        )
        self.currently_selected_segment = self.table_widget.model().record(current_row)

        if self.segment_looping_enabled:
            updated_start = self.currently_selected_segment.value("start_time")
            updated_end = self.currently_selected_segment.value("end_time")
            if self.current_media_player:
                self.current_media_player.set_range((updated_start, updated_end))

    def on_audio_playback_state_changed(self, state):
        from PyQt6.QtMultimedia import QMediaPlayer

        self._is_playing = state == QMediaPlayer.PlaybackState.PlayingState
        self._update_play_button_visual(self._is_playing)
        if self._active_segment_row >= 0:
            self.table_widget.set_active_segment_row(
                self._active_segment_row, is_playing=self._is_playing
            )

    def initialize_speed_control(self):
        try:
            if self.current_media_player:
                current_speed = self.current_media_player.media_player.playbackRate()
                current_speed = max(0.1, min(5.0, current_speed))
                speed_text = f"{current_speed:.2f}x"
                self.speed_combo.setCurrentText(speed_text)
        except Exception as e:
            logging.warning(f"Could not initialize speed control: {e}")
            self.speed_combo.setCurrentText("1.0x")

    def on_speed_changed(self, speed_text: str):
        try:
            clean_text = speed_text.replace("x", "").replace("×", "").replace(",", ".").strip()
            speed_value = float(clean_text)
            speed_value = max(0.1, min(5.0, speed_value))

            if not speed_text.endswith("x"):
                speed_text = f"{speed_value:.2f}x"

            self.speed_combo.blockSignals(True)
            self.speed_combo.setCurrentText(speed_text)
            self.speed_combo.blockSignals(False)

            if hasattr(self, "player_speed_combo"):
                formatted = (
                    f"{speed_value:g}".replace(".", ",") + "×"
                )
                self.player_speed_combo.blockSignals(True)
                idx = self.player_speed_combo.findText(formatted)
                if idx >= 0:
                    self.player_speed_combo.setCurrentIndex(idx)
                self.player_speed_combo.blockSignals(False)

            if self.current_media_player:
                self.current_media_player.media_player.setPlaybackRate(speed_value)
            self.settings.set_value(self.settings.Key.AUDIO_PLAYBACK_RATE, speed_value)
        except ValueError:
            logging.warning(f"Invalid speed value: {speed_text}")
            current_text = self.speed_combo.currentText()
            if current_text != speed_text:
                self.speed_combo.setCurrentText(current_text)

    def increase_speed(self):
        current_speed = self.get_current_speed()
        new_speed = min(5.0, current_speed + 0.05)
        self.set_speed(new_speed)

    def decrease_speed(self):
        current_speed = self.get_current_speed()
        new_speed = max(0.1, current_speed - 0.05)
        self.set_speed(new_speed)

    def get_current_speed(self) -> float:
        try:
            speed_text = self.speed_combo.currentText()
            return float(speed_text.replace("x", "").replace("×", "").replace(",", "."))
        except ValueError:
            return 1.0

    def set_speed(self, speed: float):
        speed = max(0.1, min(5.0, speed))
        speed_text = f"{speed:.2f}x"
        self.speed_combo.setCurrentText(speed_text)
        self.audio_player.media_player.setPlaybackRate(speed)
        self.settings.set_value(self.settings.Key.AUDIO_PLAYBACK_RATE, speed)

    def on_search_text_changed(self, text: str):
        with QSignalBlocker(self.header_search_box.line_edit):
            self.header_search_box.setText(text)
        self.search_text = text.strip()
        if self.search_text:
            self.search_debounce_timer.start(300)
            self.search_frame.show()
        else:
            self.search_debounce_timer.stop()
            self.clear_search()

    def perform_search(self, *, highlight: bool = True):
        self.search_results = []
        self.current_search_index = 0

        if self.view_mode == ViewMode.TIMESTAMPS:
            self._apply_inline_filters()
            self.search_in_table()
        else:
            self._clear_text_match()
            self.search_in_text()

        self.update_search_ui(highlight=highlight)

    def search_in_table(self):
        segments = self.table_widget.segments()
        search_text_lower = self.search_text.casefold()
        max_results = 100

        for i, segment in enumerate(segments):
            if len(self.search_results) >= max_results:
                break
            if self.table_widget.isRowHidden(i):
                continue
            fields = ("text", "speaker", "translation")
            if any(search_text_lower in (segment.value(field) or "").casefold() for field in fields):
                self.search_results.append(("table", i, segment))

    def search_in_text(self):
        document = self.text_display_box.document()
        cursor = QTextCursor(document)
        while len(self.search_results) < 100:
            cursor = document.find(self.search_text, cursor)
            if cursor.isNull():
                break
            self.search_results.append(
                ("text", cursor.selectionStart(), cursor.selectionEnd())
            )

    def update_search_ui(self, *, highlight: bool = True):
        if self.search_results:
            if len(self.search_results) >= 100:
                self.search_results_label.setText(_("1 of 100+ matches"))
            else:
                self.search_results_label.setText(
                    _("1 of ") + str(len(self.search_results)) + _(" matches")
                )
            self.search_prev_button.setEnabled(True)
            self.search_next_button.setEnabled(True)
            if highlight:
                self.highlight_current_match()
        else:
            self.search_results_label.setText(_("No matches found"))
            self.search_prev_button.setEnabled(False)
            self.search_next_button.setEnabled(False)
        self._sync_text_search_count()

    def _sync_text_search_count(self):
        if self.view_mode != ViewMode.TIMESTAMPS:
            self.segment_count_label.setText(self.search_results_label.text())

    def highlight_current_match(self):
        if not self.search_results:
            return
        match_type, match_data, match_end = self.search_results[self.current_search_index]
        if match_type == "table":
            self.highlight_table_match(match_data)
        else:
            self.highlight_text_match(match_data, match_end)

    def highlight_table_match(self, row_index: int):
        if self.table_widget.isRowHidden(row_index):
            return
        self.table_widget.selectRow(row_index)
        self.table_widget.scrollTo(
            self.table_widget.model().index(row_index, Column.TEXT.value)
        )

    def highlight_text_match(self, start_pos: int, end_pos: Optional[int] = None):
        cursor = QTextCursor(self.text_display_box.document())
        cursor.setPosition(start_pos)
        cursor.setPosition(
            end_pos if end_pos is not None else start_pos + len(self.search_text),
            QTextCursor.MoveMode.KeepAnchor,
        )
        self.text_display_box.setTextCursor(cursor)
        self.text_display_box.ensureCursorVisible()

    def search_next(self):
        if not self.search_results:
            return
        self.current_search_index = (self.current_search_index + 1) % len(
            self.search_results
        )
        self.highlight_current_match()
        self.update_search_results_label()

    def search_previous(self):
        if not self.search_results:
            return
        self.current_search_index = (self.current_search_index - 1) % len(
            self.search_results
        )
        self.highlight_current_match()
        self.update_search_results_label()

    def search_next_if_results(self):
        if self.search_results:
            self.search_next()

    def search_previous_if_results(self):
        if self.search_results:
            self.search_previous()

    def update_search_results_label(self):
        if self.search_results:
            if len(self.search_results) >= 100:
                self.search_results_label.setText(
                    str(self.current_search_index + 1) + _(" of 100+ matches")
                )
            else:
                self.search_results_label.setText(
                    str(self.current_search_index + 1)
                    + _(" of ")
                    + str(len(self.search_results))
                    + _(" matches")
                )
        self._sync_text_search_count()

    def _clear_text_match(self):
        cursor = self.text_display_box.textCursor()
        cursor.clearSelection()
        self.text_display_box.setTextCursor(cursor)

    def _reset_search_results(self):
        self.search_text = ""
        self.search_results = []
        self.current_search_index = 0
        self.search_results_label.setText("")
        self.search_prev_button.setEnabled(False)
        self.search_next_button.setEnabled(False)
        self._apply_inline_filters()
        self._clear_text_match()
        self._sync_text_search_count()

    def clear_search(self):
        self.search_debounce_timer.stop()
        with QSignalBlocker(self.search_input), QSignalBlocker(self.header_search_box.line_edit):
            self.search_input.clear()
            self.header_search_box.clear()
        self._reset_search_results()
        self.search_input.setFocus()

    def hide_search_bar(self):
        self.search_frame.hide()
        self.find_button.setChecked(False)
        self.clear_search()
        self.search_input.clearFocus()
        self.find_widget_visible = False
        self.settings.settings.setValue("transcription_viewer/find_widget_visible", False)

    def setup_shortcuts(self):
        from PyQt6.QtGui import QKeySequence, QShortcut

        search_shortcut = QShortcut(
            QKeySequence(self.shortcuts.get(Shortcut.SEARCH_TRANSCRIPT)), self
        )
        search_shortcut.activated.connect(self.focus_search_input)

        search_next_shortcut = QShortcut(
            QKeySequence(self.shortcuts.get(Shortcut.SEARCH_NEXT)), self
        )
        search_next_shortcut.activated.connect(self.search_next_if_results)

        search_prev_shortcut = QShortcut(
            QKeySequence(self.shortcuts.get(Shortcut.SEARCH_PREVIOUS)), self
        )
        search_prev_shortcut.activated.connect(self.search_previous_if_results)

        scroll_to_current_shortcut = QShortcut(
            QKeySequence(self.shortcuts.get(Shortcut.SCROLL_TO_CURRENT_TEXT)), self
        )
        scroll_to_current_shortcut.activated.connect(
            self.on_scroll_to_current_button_clicked
        )

        play_pause_shortcut = QShortcut(
            QKeySequence(self.shortcuts.get(Shortcut.PLAY_PAUSE_AUDIO)), self
        )
        play_pause_shortcut.activated.connect(self.toggle_audio_playback)

        replay_segment_shortcut = QShortcut(
            QKeySequence(self.shortcuts.get(Shortcut.REPLAY_CURRENT_SEGMENT)), self
        )
        replay_segment_shortcut.activated.connect(self.replay_current_segment)

        playback_controls_shortcut = QShortcut(
            QKeySequence(self.shortcuts.get(Shortcut.TOGGLE_PLAYBACK_CONTROLS)), self
        )
        playback_controls_shortcut.activated.connect(
            self.toggle_playback_controls_visibility
        )

        decrease_start_shortcut = QShortcut(
            QKeySequence(self.shortcuts.get(Shortcut.DECREASE_SEGMENT_START)), self
        )
        decrease_start_shortcut.activated.connect(self.decrease_segment_start)

        increase_start_shortcut = QShortcut(
            QKeySequence(self.shortcuts.get(Shortcut.INCREASE_SEGMENT_START)), self
        )
        increase_start_shortcut.activated.connect(self.increase_segment_start)

        decrease_end_shortcut = QShortcut(
            QKeySequence(self.shortcuts.get(Shortcut.DECREASE_SEGMENT_END)), self
        )
        decrease_end_shortcut.activated.connect(self.decrease_segment_end)

        increase_end_shortcut = QShortcut(
            QKeySequence(self.shortcuts.get(Shortcut.INCREASE_SEGMENT_END)), self
        )
        increase_end_shortcut.activated.connect(self.increase_segment_end)

    def focus_search_input(self):
        if self.search_frame.isVisible():
            self.hide_search_bar()
        else:
            self.search_frame.show()
            self.find_button.setChecked(True)
            self.search_input.setFocus()
            self.search_input.selectAll()
            self.find_widget_visible = True
            self.settings.settings.setValue(
                "transcription_viewer/find_widget_visible", True
            )

    def toggle_search_bar_visibility(self):
        if self.search_frame.isVisible():
            self.hide_search_bar()
        else:
            self.show_search_bar()
        self.find_widget_visible = self.search_frame.isVisible()
        self.settings.settings.setValue(
            "transcription_viewer/find_widget_visible", self.find_widget_visible
        )

    def show_search_bar(self):
        self.search_frame.show()
        self.find_button.setChecked(True)
        self.search_input.setFocus()
        self.search_input.selectAll()
        self.find_widget_visible = True
        self.settings.settings.setValue("transcription_viewer/find_widget_visible", True)

    def eventFilter(self, obj, event):
        if obj == self.search_input and event.type() == QEvent.Type.KeyPress:
            if (
                event.key() == Qt.Key.Key_Return
                and event.modifiers() == Qt.KeyboardModifier.ShiftModifier
            ):
                self.search_previous()
                return True
            elif event.key() == Qt.Key.Key_Escape:
                self.hide_search_bar()
                return True
        return super().eventFilter(obj, event)

    def _refresh_speaker_filter(self):
        if not hasattr(self, "speaker_filter_combo"):
            return

        previous_filter = (
            self.speaker_filter_combo.currentData()
            if self.speaker_filter_combo.count()
            else None
        )
        segments = self.transcription_service.get_transcription_segments(
            transcription_id=self.transcription.id_as_uuid
        )
        speakers = []
        has_unassigned = False
        for segment in segments:
            speaker = (segment.speaker or "").strip()
            if speaker:
                if speaker not in speakers:
                    speakers.append(speaker)
            else:
                has_unassigned = True

        self.speaker_filter_combo.blockSignals(True)
        self.speaker_filter_combo.clear()
        self.speaker_filter_combo.addItem(_("All speakers"), None)
        for speaker in speakers:
            self.speaker_filter_combo.addItem(speaker, speaker)
        if has_unassigned:
            self.speaker_filter_combo.addItem(_("Unassigned"), "")

        previous_index = self.speaker_filter_combo.findData(previous_filter)
        self.speaker_filter_combo.setCurrentIndex(max(previous_index, 0))
        self.speaker_filter_combo.blockSignals(False)

    def _render_speakers_view(self, _index=None):
        if not hasattr(self, "text_display_box"):
            return

        segments = self.transcription_service.get_transcription_segments(
            transcription_id=self.transcription.id_as_uuid
        )
        selected_speaker = (
            self.speaker_filter_combo.currentData()
            if hasattr(self, "speaker_filter_combo")
            else None
        )

        paragraph_split_time = int(os.getenv("BUZZ_PARAGRAPH_SPLIT_TIME", "2000"))
        groups, speaker_order = group_speaker_segments(
            segments, paragraph_split_time=paragraph_split_time
        )

        colors = {
            speaker: QColor(SPEAKER_COLORS[index % len(SPEAKER_COLORS)])
            for index, speaker in enumerate(speaker_order)
        }
        default_text_color = self.text_display_box.palette().color(
            QPalette.ColorRole.Text
        )

        self.text_display_box.clear()
        cursor = self.text_display_box.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.Start)
        rendered_group_count = 0

        for group in groups:
            speaker = group.speaker
            if selected_speaker is not None and speaker != selected_speaker:
                continue

            speaker_label = speaker or _("Unassigned")
            label_format = QTextCharFormat()
            label_format.setFontWeight(QFont.Weight.Bold)
            label_format.setForeground(colors.get(speaker, QColor(COLORS["speaker_fallback"])))
            cursor.insertText(f"● {speaker_label}\n", label_format)

            body_format = QTextCharFormat()
            body_format.setForeground(default_text_color)
            cursor.insertText(group.text + "\n\n", body_format)
            rendered_group_count += 1

        if rendered_group_count == 0:
            empty_format = QTextCharFormat()
            empty_format.setForeground(default_text_color)
            cursor.insertText(_("No segments for this speaker."), empty_format)

        cursor.movePosition(QTextCursor.MoveOperation.Start)
        self.text_display_box.setTextCursor(cursor)

    def _on_speaker_filter_changed(self):
        if self.view_mode == ViewMode.SPEAKERS:
            self._render_speakers_view()
            if self.search_text:
                self.perform_search()

    def on_speakers_changed(self, speakers: list[str]):
        self.has_speakers = bool(speakers)
        if hasattr(self, "view_mode_tool_button"):
            self.view_mode_tool_button.on_speakers_changed(speakers)
        self._refresh_speaker_filter()
        self._rebuild_speakers_panel()

        if self.view_mode == ViewMode.SPEAKERS:
            if not self.has_speakers:
                self.view_mode = ViewMode.TIMESTAMPS
                self.reset_view()
            else:
                self._on_speaker_filter_changed()

    def _set_plain_text_display(self, text: str):
        self.text_display_box.setPlainText(text)

        plain_format = QTextCharFormat()
        plain_format.setFontWeight(QFont.Weight.Normal)
        plain_format.setForeground(
            self.text_display_box.palette().color(QPalette.ColorRole.Text)
        )

        cursor = QTextCursor(self.text_display_box.document())
        cursor.select(QTextCursor.SelectionType.Document)
        cursor.setCharFormat(plain_format)
        cursor.clearSelection()
        cursor.movePosition(QTextCursor.MoveOperation.Start)
        self.text_display_box.setTextCursor(cursor)
        self.text_display_box.setCurrentCharFormat(plain_format)

    def reset_view(self):
        if hasattr(self, "media_splitter"):
            self.load_splitter_sizes()

        if self.view_mode == ViewMode.TIMESTAMPS:
            self.speaker_filter_frame.hide()
            self.text_display_box.hide()
            self.table_widget.show()
            self.media_splitter.show()
            if self.current_media_player:
                self.current_media_player.show()
            if hasattr(self, "speakers_panel"):
                self.speakers_panel.setVisible(self.has_speakers)
            if self.playback_controls_visible:
                self.loop_controls_frame.show()
        elif self.view_mode == ViewMode.TEXT:
            self.speaker_filter_frame.hide()
            segments = self.transcription_service.get_transcription_segments(
                transcription_id=self.transcription.id_as_uuid
            )

            combined_text = ""
            previous_end_time = None
            paragraph_split_time = int(os.getenv("BUZZ_PARAGRAPH_SPLIT_TIME", "2000"))

            for segment in segments:
                if (
                    previous_end_time is not None
                    and (segment.start_time - previous_end_time) >= paragraph_split_time
                ):
                    combined_text += "\n\n"
                text = segment.text.strip()
                if segment.speaker.strip():
                    text = f"{segment.speaker.strip()}: {text}"
                combined_text += text + " "
                previous_end_time = segment.end_time

            self._set_plain_text_display(combined_text.strip())
            self.text_display_box.show()
            self.table_widget.hide()
            self.media_splitter.hide()
            if self.current_media_player:
                self.current_media_player.hide()
            self.loop_controls_frame.hide()
            self.current_segment_frame.hide()
        elif self.view_mode == ViewMode.SPEAKERS:
            self.speaker_filter_frame.show()
            self._refresh_speaker_filter()
            self._render_speakers_view()
            self.text_display_box.show()
            self.table_widget.hide()
            self.media_splitter.hide()
            if self.current_media_player:
                self.current_media_player.hide()
            self.loop_controls_frame.hide()
            self.current_segment_frame.hide()
        else:
            self.speaker_filter_frame.hide()
            segments = self.transcription_service.get_transcription_segments(
                transcription_id=self.transcription.id_as_uuid
            )
            self._set_plain_text_display(
                " ".join(
                    (
                        f"{segment.speaker.strip()}: {segment.translation.strip()}"
                        if segment.speaker.strip()
                        else segment.translation.strip()
                    )
                    for segment in segments
                )
            )
            self.text_display_box.show()
            self.table_widget.hide()
            self.media_splitter.hide()
            if self.current_media_player:
                self.current_media_player.hide()
            self.loop_controls_frame.hide()
            self.current_segment_frame.hide()

        if self.search_text:
            self.perform_search(highlight=self.view_mode != ViewMode.TIMESTAMPS)
        else:
            self._apply_inline_filters()
            self._sync_text_search_count()

    def on_view_mode_changed(self, view_mode: ViewMode) -> None:
        if view_mode == ViewMode.SPEAKERS and not self.has_speakers:
            return
        self.view_mode = view_mode
        self.reset_view()

    def _on_segment_data_changed(self, top_left, bottom_right):
        if not self.has_translations and (
            top_left.column() <= Column.TRANSLATION.value <= bottom_right.column()
        ):
            model = self.table_widget.model()
            if any(
                (model.record(row).value("translation") or "").strip()
                for row in range(top_left.row(), bottom_right.row() + 1)
            ):
                self.has_translations = True
                self.view_mode_tool_button.on_translation_available()
                self.export_transcription_menu.on_translation_available()

        if self.search_text and any(
            top_left.column() <= column.value <= bottom_right.column()
            for column in (Column.TEXT, Column.TRANSLATION, Column.SPEAKER)
        ):
            # QSqlTableModel can emit dataChanged before committing the edit.
            self._segment_search_refresh_timer.start(0)

    def _refresh_segment_search(self):
        if self.search_text:
            if self.view_mode == ViewMode.TIMESTAMPS:
                self.perform_search(highlight=False)
            else:
                self.reset_view()

    def on_segment_selected(self, segment: QSqlRecord):
        self.currently_selected_segment = segment

        segment_text = segment.value("text")
        speaker = (segment.value("speaker") or "").strip()
        if speaker:
            segment_text = f"{speaker}: {segment_text}"
        self.current_segment_text.setText(segment_text)

        row = self.table_widget.find_segment_row_by_id(segment.value("id"))
        if row != -1:
            self._active_segment_row = row
            self.table_widget.set_active_segment_row(row, is_playing=self._is_playing)

        start_time_ms = segment.value("start_time")
        end_time_ms = segment.value("end_time")

        if not self.current_media_player:
            return

        position_ms = self.current_media_player.position_ms
        self._update_segment_loop_range(segment)
        if (
            position_ms < start_time_ms or position_ms > end_time_ms
        ):
            if not self.segment_looping_enabled:
                self.current_media_player.set_position(start_time_ms)
            self._sync_position_ui(start_time_ms, active_row_override=row)

    def _update_segment_loop_range(self, segment: QSqlRecord):
        if self.segment_looping_enabled and self.current_media_player:
            self.current_media_player.is_looping = False
            self.current_media_player.set_range(
                (segment.value("start_time"), segment.value("end_time"))
            )

    def on_timestamp_being_edited(self, row: int, column: int, new_value_ms: int):
        if (
            not self.segment_looping_enabled
            or self.currently_selected_segment is None
            or self.current_media_player is None
        ):
            return

        segments = self.table_widget.segments()
        if row >= len(segments):
            return

        edited_segment = segments[row]
        if edited_segment.value("id") != self.currently_selected_segment.value("id"):
            return

        if column == Column.START.value:
            end_time = edited_segment.value("end_time")
            self.current_media_player.set_range((new_value_ms, end_time))
        elif column == Column.END.value:
            start_time = edited_segment.value("start_time")
            self.current_media_player.set_range((start_time, new_value_ms))

    def on_audio_player_position_ms_changed(self, position_ms: int) -> None:
        selected = self.currently_selected_segment
        if self.segment_looping_enabled and selected is not None:
            # Audio output can still report the preceding segment just after a seek.
            row = self.table_widget.find_segment_row_by_id(selected.value("id"))
            self._sync_position_ui(position_ms, active_row_override=row)
            text = selected.value("text")
            if self.current_segment_text.text() != text:
                self.current_segment_text.setText(text)
            return

        self._sync_position_ui(position_ms)

        current_segment_index = self.table_widget.find_segment_index_at(position_ms)
        if current_segment_index == -1:
            return

        current_segment = self.table_widget.segments()[current_segment_index]
        current_text = current_segment.value("text")
        if self.current_segment_text.text() != current_text:
            self.current_segment_text.setText(current_text)

        if self.follow_audio_enabled:
            self.table_widget.highlight_and_scroll_to_row(current_segment_index)
        elif selected is not None:
            selected_row = self.table_widget.find_segment_row_by_id(selected.value("id"))
            if selected_row != -1:
                self.table_widget.highlight_and_scroll_to_row(selected_row)

    def resize_current_segment_frame(self):
        text = self.current_segment_text.text()
        if not text:
            self.current_segment_frame.setMaximumHeight(0)
            self.current_segment_frame.setMinimumHeight(0)
            return

        line_height = self.current_segment_text.fontMetrics().lineSpacing()
        max_visible_lines = 3
        text_height = int(line_height * max_visible_lines * 1.25)
        total_height = text_height + 8

        self.current_segment_frame.setMaximumHeight(total_height)
        self.current_segment_frame.setMinimumHeight(total_height)
        self.current_segment_scroll_area.setMinimumHeight(text_height)
        self.current_segment_scroll_area.setMaximumHeight(text_height)
        self.current_segment_text.setMinimumHeight(text_height)

    def load_preferences(self):
        self.settings.settings.beginGroup("file_transcriber")
        preferences = FileTranscriptionPreferences.load(settings=self.settings.settings)
        self.settings.settings.endGroup()
        return preferences

    def save_preferences(self):
        preferences = FileTranscriptionPreferences.from_transcription_options(
            transcription_options=self.transcription_options,
            file_transcription_options=self.file_transcription_options,
        )
        self.settings.settings.beginGroup("file_transcriber")
        preferences.save(settings=self.settings.settings)
        self.settings.settings.endGroup()

    def open_advanced_settings(self):
        self.transcription_options_dialog.show()

    def on_transcription_options_changed(
        self, transcription_options: TranscriptionOptions
    ):
        self.transcription_options = transcription_options

    def has_translation_settings(self) -> bool:
        return bool(
            self.transcription_options.llm_model
            and self.transcription_options.llm_prompt
        )

    def on_translate_button_clicked(self):
        if len(self.openai_access_token) == 0:
            QMessageBox.information(
                self,
                _("API Key Required"),
                _("Please enter OpenAI API Key in preferences"),
            )
            return

        self.translation_requested = True
        self.transcription_options_dialog.show()
        self.transcription_options_dialog.raise_()
        self.transcription_options_dialog.activateWindow()

    def on_translation_settings_accepted(self):
        if not self.translation_requested:
            return
        self.translation_requested = False
        self.run_translation()

    def on_translation_settings_rejected(self):
        self.translation_requested = False

    def run_translation(self):
        if not self.has_translation_settings():
            logging.warning(
                "Translation not started, AI model or instructions for AI are not set"
            )
            return

        self.save_preferences()

        segments = self.table_widget.segments()
        logging.debug(
            f"Queueing {len(segments)} segments for translation "
            f"with model {self.transcription_options.llm_model}"
        )
        for segment in segments:
            self.translator.enqueue(segment.value("text"), segment.value("id"))

    def on_resize_button_clicked(self):
        self.transcription_resizer_dialog = TranscriptionResizerWidget(
            transcription=self.transcription,
            transcription_service=self.transcription_service,
            transcriptions_updated_signal=self.transcriptions_updated_signal,
        )
        self.transcription_resizer_dialog.transcriptions_updated.connect(
            self._on_dialog_saved
        )
        self.transcription_resizer_dialog.show()

    def _activate_existing_dialog(self, dialog: QWidget):
        QApplication.beep()
        if dialog.isMinimized():
            dialog.setWindowState(
                dialog.windowState() & ~Qt.WindowState.WindowMinimized
                | Qt.WindowState.WindowActive
            )
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def on_speaker_identification_button_clicked(self):
        if not (platform.system() == "Darwin" and platform.machine() == "x86_64"):
            running_instance = SpeakerIdentificationWidget.get_active_running_instance()
            if (
                running_instance is not None
                and running_instance is not self.speaker_identification_dialog
            ):
                self._activate_existing_dialog(running_instance)
                return

            if (
                self.speaker_identification_dialog is not None
                and not sip.isdeleted(self.speaker_identification_dialog)
                and self.speaker_identification_dialog.isVisible()
            ):
                self._activate_existing_dialog(self.speaker_identification_dialog)
                return

            self.speaker_identification_dialog = SpeakerIdentificationWidget(
                transcription=self.transcription,
                transcription_service=self.transcription_service,
                transcriptions_updated_signal=self.transcriptions_updated_signal,
                decoded_samples=self._decoded_samples,
                decoding_audio=self._decoding_audio,
            )

            self.speaker_identification_dialog.identification_started.connect(
                self._update_speaker_identification_button_state
            )
            self.speaker_identification_dialog.identification_finished_signal.connect(
                self._update_speaker_identification_button_state
            )
            self.speaker_identification_dialog.transcriptions_updated.connect(
                self._on_dialog_saved
            )
            self.speaker_identification_dialog.show()
            self._update_speaker_identification_button_state()

    def _setup_speaker_identification_monitoring(self):
        self._update_speaker_identification_button_state()

    def _update_speaker_identification_button_state(self):
        if self.speaker_identification_button is None:
            return
        running_instance = SpeakerIdentificationWidget.get_active_running_instance()
        is_another_running = (
            running_instance is not None
            and running_instance is not self.speaker_identification_dialog
        )
        self.speaker_identification_button.setEnabled(not is_another_running)
        if is_another_running:
            self.speaker_identification_button.setToolTip(
                _("Speaker identification is already in progress in another window")
            )
        else:
            self.speaker_identification_button.setToolTip("")

    def on_loop_toggle_changed(self, enabled: bool):
        self.segment_looping_enabled = enabled
        self.settings.settings.setValue(
            "transcription_viewer/segment_looping_enabled", enabled
        )
        if enabled:
            if self.currently_selected_segment is not None:
                segments = self.table_widget.segments()
                for i, segment in enumerate(segments):
                    if segment.value("id") == self.currently_selected_segment.value("id"):
                        self.table_widget.highlight_and_scroll_to_row(i)
                        start_time_ms = self.currently_selected_segment.value("start_time")
                        end_time_ms = self.currently_selected_segment.value("end_time")
                        if self.current_media_player:
                            self.current_media_player.set_range((start_time_ms, end_time_ms))
                            current_pos = self.current_media_player.position_ms
                            if self.current_media_player.is_playing() and (
                                current_pos < start_time_ms or current_pos > end_time_ms
                            ):
                                self.current_media_player.set_position(start_time_ms)
                                break
        else:
            if self.current_media_player:
                self.current_media_player.clear_range()

    def on_follow_audio_toggle_changed(self, enabled: bool):
        self.follow_audio_enabled = enabled
        self.settings.settings.setValue(
            "transcription_viewer/follow_audio_enabled", enabled
        )
        if enabled:
            self.auto_scroll_to_current_position()
        else:
            if self.currently_selected_segment is not None:
                segments = self.table_widget.segments()
                for i, segment in enumerate(segments):
                    if segment.value("id") == self.currently_selected_segment.value("id"):
                        self.table_widget.highlight_and_scroll_to_row(i)
                        break

    def on_scroll_to_current_button_clicked(self):
        if not self.current_media_player:
            return
        current_pos = self.current_media_player.position_ms
        segments = self.table_widget.segments()
        if not segments:
            return

        current_segment_index = 0
        current_segment = segments[0]
        for i, segment in enumerate(segments):
            if segment.value("start_time") <= current_pos < segment.value("end_time"):
                current_segment_index = i
                current_segment = segment
                break

        if (
            self.currently_selected_segment
            and self.currently_selected_segment.value("id") == current_segment.value("id")
        ):
            self.highlight_table_match(0)
        if self.currently_selected_segment is None:
            self.highlight_table_match(0)
        if current_segment_index == 0 and len(segments) > 1:
            self.highlight_table_match(1)

        self.highlight_table_match(current_segment_index)
        self.current_media_player.set_position(current_pos)

    def auto_scroll_to_current_position(self):
        try:
            if self.view_mode != ViewMode.TIMESTAMPS:
                return
            if not self.current_media_player:
                return
            current_pos = self.current_media_player.position_ms
            segments = self.table_widget.segments()
            current_segment = next(
                (
                    segment
                    for segment in segments
                    if segment.value("start_time") <= current_pos < segment.value("end_time")
                ),
                None,
            )
            if current_segment is not None:
                for i, segment in enumerate(segments):
                    if segment.value("id") == current_segment.value("id"):
                        self.table_widget.highlight_and_scroll_to_row(i)
                        break
        except Exception:
            pass

    def event(self, event):
        result = super().event(event)
        if event.type() == QEvent.Type.LayoutRequest and self.layout() is not None:
            minimum_width = max(
                self.MINIMUM_WIDTH, self.layout().minimumSize().width()
            )
            if minimum_width != self.minimumWidth():
                self.setMinimumWidth(minimum_width)
        return result

    def resizeEvent(self, event):
        if not self._embedded:
            self.save_geometry()
        self.save_splitter_sizes()
        super().resizeEvent(event)

    def _mark_modified(self, *_args) -> None:
        self.modified = True

    def _on_dialog_saved(self, transcription_id: UUID) -> None:
        if transcription_id == self.transcription.id_as_uuid:
            self.modified = True
        self.close()

    def _commit_open_editor(self) -> None:
        if self.table_widget.state() != QAbstractItemView.State.EditingState:
            return
        for editor in self.table_widget.viewport().findChildren(
            QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly
        ):
            self.table_widget.commitData(editor)
            self.table_widget.closeEditor(
                editor, QAbstractItemDelegate.EndEditHint.NoHint
            )

    def closeEvent(self, event):
        self._commit_open_editor()
        self._segment_search_refresh_timer.stop()
        if not self._embedded:
            self.save_geometry()
        self.save_splitter_sizes()
        self.hide()

        for loader in (
            getattr(self, "_audio_loader_connected", None),
            getattr(self, "_video_loader_connected", None),
        ):
            if loader is not None and not sip.isdeleted(loader):
                try:
                    loader.done.disconnect(self._on_audio_samples_ready)
                except Exception:
                    pass

        self.audio_player.close()
        if self.video_player:
            self.video_player.close()

        if self.transcription_resizer_dialog:
            self.transcription_resizer_dialog.close()

        if self.speaker_identification_dialog:
            self.speaker_identification_dialog.close()

        self.translator.stop()
        self.translation_thread.quit()

        if self.translation_thread.isRunning():
            if not self.translation_thread.wait(10_000):
                logging.warning(
                    "Translation thread did not finish gracefully, terminating"
                )
                self.translation_thread.terminate()
                if not self.translation_thread.wait(1_000):
                    logging.error("Translation thread could not be terminated")

        if not self._viewer_closed_emitted:
            self._viewer_closed_emitted = True
            self.viewer_closed.emit(self.transcription.id_as_uuid, self.modified)

        super().closeEvent(event)

    def save_geometry(self):
        self.settings.begin_group(Settings.Key.TRANSCRIPTION_VIEWER)
        self.settings.settings.setValue("geometry", self.saveGeometry())
        self.settings.end_group()

    def load_geometry(self):
        self.settings.begin_group(Settings.Key.TRANSCRIPTION_VIEWER)
        geometry = self.settings.settings.value("geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)
        else:
            self.resize(1056, 760)
        self.settings.end_group()

    def save_splitter_sizes(self, *, save_video: bool = False):
        if not hasattr(self, "media_splitter"):
            return
        is_video = self.current_media_player == self.video_player
        if is_video and not save_video:
            return
        sizes = self.media_splitter.sizes()
        self.settings.begin_group(Settings.Key.TRANSCRIPTION_VIEWER)
        if is_video:
            self.settings.settings.setValue(self.VIDEO_SPLITTER_SIZES_KEY, sizes)
        else:
            self.settings.settings.setValue("audio_splitter_sizes", sizes)
        self.settings.end_group()

    def load_splitter_sizes(self):
        if not hasattr(self, "media_splitter"):
            return
        self.settings.begin_group(Settings.Key.TRANSCRIPTION_VIEWER)
        if self.current_media_player == self.video_player:
            sizes = self.settings.settings.value(self.VIDEO_SPLITTER_SIZES_KEY)
            if sizes is None:
                legacy_sizes = self.settings.settings.value("video_splitter_sizes")
                sizes = [800, 200]
                if (
                    legacy_sizes
                    and len(legacy_sizes) == 2
                    and int(legacy_sizes[1]) > 0
                ):
                    sizes = legacy_sizes
                self.settings.settings.setValue(self.VIDEO_SPLITTER_SIZES_KEY, sizes)
        else:
            sizes = self.settings.settings.value("audio_splitter_sizes")
            if sizes is None:
                sizes = [950, 0]
        self.settings.end_group()

        if sizes:
            sizes = [int(s) for s in sizes]
            if not self.is_video and len(sizes) == 2:
                table_size, player_size = sizes
                max_h = self.media_player_stack.maximumHeight()
                capped_player_size = min(player_size, max_h, self.AUDIO_PLAYER_MAX_HEIGHT)
                sizes = [
                    table_size + player_size - capped_player_size,
                    capped_player_size,
                ]
            self.media_splitter.setSizes(sizes)

    def on_splitter_moved(self, pos: int, index: int):
        if self.current_media_player == self.video_player:
            self.save_splitter_sizes(save_video=True)
        else:
            QTimer.singleShot(100, self.save_splitter_sizes)
