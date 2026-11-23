from __future__ import annotations

import html
import os
from typing import List, Optional, Tuple

from PyQt6 import QtGui
from PyQt6.QtCore import QSize, Qt, QThreadPool, QUrl, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from buzz.dialogs import show_model_download_error_dialog
from buzz.locale import _
from buzz.model_loader import ModelDownloader, ModelType, WhisperModelSize
from buzz.paths import file_path_as_title
from buzz.settings.settings import Settings
from buzz.store.keyring_store import Key, get_password
from buzz.transcriber.file_transcriber import is_video_file
from buzz.transcriber.transcriber import (
    FileTranscriptionOptions,
    TranscriptionOptions,
)
from buzz.widgets.model_download_progress_dialog import ModelDownloadProgressDialog
from buzz.widgets.preferences_dialog.models.file_transcription_preferences import (
    FileTranscriptionPreferences,
)
from buzz.widgets.theme import (
    COLORS,
    app_icon,
    ensure_widget_theme,
    format_duration_short,
    probe_media_duration_ms,
    svg_icon,
    svg_pixmap,
)
from buzz.widgets.transcriber.file_transcription_form_widget import (
    FileTranscriptionFormWidget,
)
from buzz.widgets.transcriber.speaker_identification_options_widget import (
    SpeakerIdentificationOptions,
    SpeakerIdentificationOptionsWidget,
    is_speaker_identification_available,
)


def load_file_transcription_preferences(settings: Settings) -> FileTranscriptionPreferences:
    settings.settings.beginGroup("file_transcriber")
    try:
        return FileTranscriptionPreferences.load(settings.settings)
    finally:
        settings.end_group()


def api_processing_notice(model_type: ModelType, settings: Settings) -> str:
    if model_type != ModelType.OPEN_AI_WHISPER_API:
        return ""
    base_url = (
        settings.value(Settings.Key.CUSTOM_OPENAI_BASE_URL, "")
        or os.getenv("OPENAI_BASE_URL")
        or "https://api.openai.com/v1"
    )
    url = QUrl(base_url)
    host = url.host()
    if not host:
        return _("Audio will be sent to the configured API server.")
    if ":" in host:
        host = f"[{host}]"
    if url.port() != -1:
        host = f"{host}:{url.port()}"
    return _("Audio will be sent to {server}.").format(server=host)


class FileNameLabel(QLabel):
    def __init__(self, name: str, full_path: str, parent: QWidget):
        super().__init__(parent)
        self.name = name
        self.setObjectName("chosenFileName")
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setText(name)
        tooltip = html.escape(full_path).replace("\n", "<br>")
        self.setToolTip(f"<qt>{tooltip}</qt>")
        self.setAccessibleName(name)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.setText(
            self.fontMetrics().elidedText(
                self.name, Qt.TextElideMode.ElideMiddle, self.contentsRect().width()
            )
        )


class FileTranscriberWidget(QWidget):
    model_download_progress_dialog: Optional[ModelDownloadProgressDialog] = None
    model_loader: Optional[ModelDownloader] = None
    file_transcription_options: FileTranscriptionOptions
    transcription_options: TranscriptionOptions
    # (TranscriptionOptions, FileTranscriptionOptions, str, SpeakerIdentificationOptions)
    triggered = pyqtSignal(tuple)
    openai_access_token_changed = pyqtSignal(str)
    closed = pyqtSignal()
    settings = Settings()

    def __init__(
        self,
        file_paths: Optional[List[str]] = None,
        url: Optional[str] = None,
        parent: Optional[QWidget] = None,
        flags: Qt.WindowType = Qt.WindowType.Widget,
        embedded_dialog: bool = False,
        duration_ms: Optional[int] = None,
    ) -> None:
        super().__init__(parent, flags)
        ensure_widget_theme(self)

        self.url = url
        self.file_paths = file_paths
        self._embedded_dialog = embedded_dialog
        self._duration_ms = duration_ms

        self.setWindowTitle(self.get_title())
        self.setWindowIcon(app_icon())
        self.setProperty("_gensub_auto_adjust", not embedded_dialog)

        openai_access_token = get_password(Key.OPENAI_API_KEY)
        preferences = self.load_preferences()
        (
            self.transcription_options,
            self.file_transcription_options,
        ) = preferences.to_transcription_options(
            openai_access_token=openai_access_token,
            file_paths=self.file_paths,
            url=url,
        )

        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(0)

        self.dialog_card = QFrame(self)
        self.dialog_card.setObjectName("dialogCard")
        card_layout = QVBoxLayout(self.dialog_card)
        card_layout.setContentsMargins(0, 0, 0, 0)
        card_layout.setSpacing(0)

        # Header
        head_widget = QWidget(self.dialog_card)
        head_layout = QHBoxLayout(head_widget)
        head_layout.setContentsMargins(26, 22, 20, 17)
        head_layout.setSpacing(12)

        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(4)

        heading_text = (
            _("Transcribe from link") if self.url is not None else _("Transcribe File")
        )
        self.dialog_title_label = QLabel(heading_text, head_widget)
        self.dialog_title_label.setObjectName("dialogTitle")
        title_col.addWidget(self.dialog_title_label)

        self.dialog_subtitle_label = QLabel(
            _("Choose the language and formats you want to save."), head_widget
        )
        self.dialog_subtitle_label.setObjectName("dialogSubtitle")
        title_col.addWidget(self.dialog_subtitle_label)

        head_layout.addLayout(title_col, 1)

        self.close_button = QToolButton(head_widget)
        self.close_button.setObjectName("iconButton")
        self.close_button.setIcon(svg_icon("close", COLORS["green"], 18))
        self.close_button.setIconSize(QSize(18, 18))
        self.close_button.setToolTip(_("Close dialog"))
        self.close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_button.clicked.connect(self.close)
        head_layout.addWidget(self.close_button, 0, Qt.AlignmentFlag.AlignTop)

        card_layout.addWidget(head_widget)

        # Body
        body_widget = QWidget(self.dialog_card)
        body_layout = QVBoxLayout(body_widget)
        body_layout.setContentsMargins(26, 0, 26, 18)
        body_layout.setSpacing(0)

        # Chosen file card
        file_frame = QFrame(body_widget)
        file_frame.setObjectName("chosenFileCard")
        file_frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        file_layout = QHBoxLayout(file_frame)
        file_layout.setContentsMargins(13, 10, 13, 10)
        file_layout.setSpacing(12)

        first_path = self.file_paths[0] if self.file_paths else None
        is_video = bool(first_path and is_video_file(first_path))

        tile_label = QLabel(file_frame)
        tile_label.setFixedSize(40, 40)
        tile_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if self.url is not None:
            tile_label.setObjectName("fileTileAudio")
            tile_label.setPixmap(svg_pixmap("link", COLORS["green"], 20))
            kind_text = _("Link")
        elif is_video:
            tile_label.setObjectName("fileTileVideo")
            tile_label.setPixmap(svg_pixmap("video", COLORS["orange"], 20))
            kind_text = _("Video file")
        else:
            tile_label.setObjectName("fileTileAudio")
            tile_label.setPixmap(svg_pixmap("wave", COLORS["green"], 20))
            kind_text = _("Audio file")
        file_layout.addWidget(tile_label)

        file_info_col = QVBoxLayout()
        file_info_col.setContentsMargins(0, 0, 0, 0)
        file_info_col.setSpacing(2)

        name_row = QHBoxLayout()
        name_row.setContentsMargins(0, 0, 0, 0)
        name_row.setSpacing(6)

        display_text, tooltip_text = self.get_title_info()
        file_name_label = FileNameLabel(display_text, tooltip_text, file_frame)
        name_row.addWidget(file_name_label, 1)

        if self.file_paths is not None and len(self.file_paths) > 1:
            count = len(self.file_paths) - 1
            count_label = QLabel(
                _("(+{count} other files)").format(count=count), file_frame
            )
            count_label.setObjectName("chosenFileType")
            count_label.setToolTip(file_name_label.toolTip())
            count_label.setSizePolicy(
                QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
            )
            name_row.addWidget(count_label)

        file_info_col.addLayout(name_row)

        kind_label = QLabel(kind_text, file_frame)
        kind_label.setObjectName("chosenFileType")
        file_info_col.addWidget(kind_label)

        file_layout.addLayout(file_info_col, 1)

        # Duration display on right side of file card
        resolved_duration_ms = (
            self._duration_ms
            if self._duration_ms is not None
            else (probe_media_duration_ms(first_path) if first_path else None)
        )
        if resolved_duration_ms is not None and resolved_duration_ms > 0:
            dur_row = QHBoxLayout()
            dur_row.setContentsMargins(0, 0, 0, 0)
            dur_row.setSpacing(6)
            clock_label = QLabel(file_frame)
            clock_label.setFixedSize(16, 16)
            clock_label.setPixmap(svg_pixmap("clock", COLORS["muted"], 16))
            dur_row.addWidget(clock_label)
            duration_label = QLabel(
                format_duration_short(resolved_duration_ms), file_frame
            )
            duration_label.setObjectName("chosenFileDuration")
            dur_row.addWidget(duration_label)
            file_layout.addLayout(dur_row)

        body_layout.addWidget(file_frame)
        body_layout.addSpacing(17)

        # Main form
        self.form_widget = FileTranscriptionFormWidget(
            transcription_options=self.transcription_options,
            file_transcription_options=self.file_transcription_options,
            parent=body_widget,
        )
        self.form_widget.openai_access_token_changed.connect(
            self.openai_access_token_changed
        )
        self.form_widget.transcription_options_changed.connect(
            self.reset_transcriber_controls
        )

        self.speaker_identification_options = self.load_speaker_identification_options()
        self.speaker_identification_options_widget: Optional[
            SpeakerIdentificationOptionsWidget
        ] = None
        if is_speaker_identification_available():
            speaker_identification_group_box = QGroupBox(
                _("Speaker identification"), self.form_widget.advanced_container
            )
            speaker_identification_group_box.setObjectName(
                "SpeakerIdentificationGroupBox"
            )
            self.speaker_identification_options_widget = (
                SpeakerIdentificationOptionsWidget(
                    self.speaker_identification_options,
                    parent=speaker_identification_group_box,
                )
            )
            self.speaker_identification_options_widget.options_changed.connect(
                self.on_speaker_identification_options_changed
            )
            group_layout = QVBoxLayout(speaker_identification_group_box)
            group_layout.addWidget(self.speaker_identification_options_widget)
            self.form_widget.advanced_container_layout.addWidget(
                speaker_identification_group_box
            )
        else:
            self.speaker_identification_options.identify_speakers = False

        body_layout.addWidget(self.form_widget)

        # Missing Hugging Face / Custom model requirement notice
        self.model_requirement = QWidget(body_widget)
        requirement_layout = QHBoxLayout(self.model_requirement)
        requirement_layout.setContentsMargins(0, 12, 0, 0)
        requirement_layout.setSpacing(10)

        requirement_label = QLabel(
            _("Choose a model or enter its Hugging Face ID."), self.model_requirement
        )
        requirement_label.setWordWrap(True)
        requirement_label.setObjectName("modelRequirement")
        requirement_layout.addWidget(requirement_label, 1)

        self.edit_model_button = QToolButton(self.model_requirement)
        self.edit_model_button.setObjectName("secondaryButton")
        self.edit_model_button.setText(_("Edit model"))
        self.edit_model_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.edit_model_button.clicked.connect(self.form_widget.focus_model_id)
        requirement_layout.addWidget(self.edit_model_button)

        body_layout.addWidget(self.model_requirement)
        card_layout.addWidget(body_widget)

        # Footer
        footer_frame = QFrame(self.dialog_card)
        footer_frame.setObjectName("dialogFooter")
        footer_layout = QHBoxLayout(footer_frame)
        footer_layout.setContentsMargins(26, 13, 26, 13)
        footer_layout.setSpacing(12)

        privacy_row = QHBoxLayout()
        privacy_row.setContentsMargins(0, 0, 0, 0)
        privacy_row.setSpacing(7)

        privacy_icon = QLabel(footer_frame)
        privacy_icon.setFixedSize(16, 16)
        privacy_icon.setPixmap(svg_pixmap("shield", COLORS["muted"], 16))
        privacy_row.addWidget(privacy_icon)

        self.privacy_label = QLabel(
            _("Files will be processed on this device."), footer_frame
        )
        self.privacy_label.setObjectName("dialogPrivacyNote")
        self.privacy_label.setTextFormat(Qt.TextFormat.PlainText)
        self.privacy_label.setWordWrap(True)
        privacy_row.addWidget(self.privacy_label, 1)

        footer_layout.addLayout(privacy_row, 1)

        self.cancel_button = QToolButton(footer_frame)
        self.cancel_button.setObjectName("ghostButton")
        self.cancel_button.setText(_("Cancel"))
        self.cancel_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_button.clicked.connect(self.close)
        footer_layout.addWidget(self.cancel_button)

        self.run_button = QPushButton(
            svg_icon("play", COLORS["white"], 16),
            _("Run"),
            footer_frame,
        )
        self.run_button.setObjectName("primaryButton")
        self.run_button.setIconSize(QSize(16, 16))
        self.run_button.setDefault(True)
        self.run_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.run_button.setMinimumWidth(102)
        self.run_button.clicked.connect(self.on_click_run)
        footer_layout.addWidget(self.run_button)

        card_layout.addWidget(footer_frame)
        outer_layout.addWidget(self.dialog_card)

        self.setMinimumWidth(520)
        self.setMaximumWidth(680)
        if embedded_dialog:
            self.setFixedWidth(680)
        else:
            self.resize(640, self.sizeHint().height())

        self.reset_transcriber_controls()
        if not embedded_dialog:
            self.adjustSize()

    def keyPressEvent(self, event: QtGui.QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            event.accept()
            return
        super().keyPressEvent(event)

    def get_title_info(self) -> Tuple[str, str]:
        if self.file_paths is not None and len(self.file_paths) > 0:
            first_title = file_path_as_title(self.file_paths[0])
            tooltip = "\n".join(self.file_paths)
            return first_title, tooltip
        if self.url is not None:
            return self.url, self.url
        return "", ""

    def get_title(self) -> str:
        display, _ = self.get_title_info()
        return display

    def load_preferences(self):
        return load_file_transcription_preferences(self.settings)

    def save_preferences(self):
        self.settings.settings.beginGroup("file_transcriber")
        preferences = FileTranscriptionPreferences.from_transcription_options(
            self.transcription_options, self.file_transcription_options
        )
        preferences.save(settings=self.settings.settings)
        if self.speaker_identification_options_widget is not None:
            self.speaker_identification_options.save(self.settings.settings)
        self.settings.settings.endGroup()

    def load_speaker_identification_options(self) -> SpeakerIdentificationOptions:
        self.settings.settings.beginGroup("file_transcriber")
        options = SpeakerIdentificationOptions.load(self.settings.settings)
        self.settings.settings.endGroup()
        return options

    def on_speaker_identification_options_changed(
        self, options: SpeakerIdentificationOptions
    ):
        self.speaker_identification_options = options

    def on_click_run(self):
        try:
            self.transcription_options.validate_model_for_task()
        except ValueError as error:
            QMessageBox.warning(self, self.windowTitle(), str(error))
            return

        self.run_button.setDisabled(True)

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
        self.reset_transcriber_controls()
        self.reset_model_download()

        if (
            model_path == ""
            and self.transcription_options.model.model_type
            != ModelType.OPEN_AI_WHISPER_API
        ):
            show_model_download_error_dialog(
                self,
                _(
                    "Model path is empty. Check BUZZ_MODEL_ROOT and ensure the model is available offline"
                ),
            )
            return

        self.triggered.emit(
            (
                self.transcription_options,
                self.file_transcription_options,
                model_path,
                self.speaker_identification_options,
            )
        )
        self.close()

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

    def on_download_model_error(self, error: str):
        self.reset_model_download()
        show_model_download_error_dialog(self, error)
        self.reset_transcriber_controls()

    def reset_transcriber_controls(self, *_args):
        model = self.transcription_options.model
        requires_model_id = model.model_type == ModelType.HUGGING_FACE or (
            model.model_type == ModelType.FASTER_WHISPER
            and model.whisper_model_size == WhisperModelSize.CUSTOM
        )
        model_id = model.hugging_face_model_id or ""
        missing_model_id = requires_model_id and not model_id.strip()
        self.model_requirement.setVisible(missing_model_id)
        self.run_button.setEnabled(not missing_model_id)

        notice = api_processing_notice(model.model_type, self.settings)
        self.privacy_label.setText(
            notice or _("Files will be processed on this device.")
        )

    def on_cancel_model_progress_dialog(self):
        self.reset_transcriber_controls()
        if self.model_loader is not None:
            self.model_loader.cancel()
        self.reset_model_download()

    def reset_model_download(self):
        if self.model_download_progress_dialog is not None:
            self.model_download_progress_dialog.close()
            self.model_download_progress_dialog = None

    def on_word_level_timings_changed(self, value: int):
        self.transcription_options.word_level_timings = (
            value == Qt.CheckState.Checked.value
        )

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        if self.model_loader is not None:
            self.model_loader.cancel()
        self.save_preferences()
        self.closed.emit()
        super().closeEvent(event)
