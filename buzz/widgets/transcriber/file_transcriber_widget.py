import html
from typing import Optional, List, Tuple

from PyQt6 import QtGui
from PyQt6.QtCore import pyqtSignal, Qt, QThreadPool
from PyQt6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QPushButton,
    QGroupBox,
    QMessageBox,
    QLabel,
    QFrame,
    QSizePolicy,
)

from buzz.dialogs import show_model_download_error_dialog
from buzz.locale import _
from buzz.model_loader import ModelDownloader, WhisperModelSize, ModelType
from buzz.paths import file_path_as_title
from buzz.settings.settings import Settings
from buzz.store.keyring_store import get_password, Key
from buzz.transcriber.transcriber import (
    FileTranscriptionOptions,
    TranscriptionOptions,
)
from buzz.widgets.icon import Icon, ADD_ICON_PATH, URL_ICON_PATH
from buzz.widgets.model_download_progress_dialog import ModelDownloadProgressDialog
from buzz.widgets.preferences_dialog.models.file_transcription_preferences import (
    FileTranscriptionPreferences,
)
from buzz.widgets.transcriber.file_transcription_form_widget import (
    FileTranscriptionFormWidget,
)
from buzz.widgets.transcriber.speaker_identification_options_widget import (
    SpeakerIdentificationOptions,
    SpeakerIdentificationOptionsWidget,
    is_speaker_identification_available,
)


class FileNameLabel(QLabel):
    def __init__(self, name: str, full_path: str, parent: QWidget):
        super().__init__(parent)
        self.name = name
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setStyleSheet("font-weight: 600;")
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setText(name)
        tooltip = html.escape(full_path).replace("\n", "<br>")
        self.setToolTip(f"<qt>{tooltip}</qt>")
        self.setAccessibleName(name)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.setText(self.fontMetrics().elidedText(
            self.name, Qt.TextElideMode.ElideMiddle, self.contentsRect().width()
        ))


class FileTranscriberWidget(QWidget):
    model_download_progress_dialog: Optional[ModelDownloadProgressDialog] = None
    model_loader: Optional[ModelDownloader] = None
    file_transcription_options: FileTranscriptionOptions
    transcription_options: TranscriptionOptions
    # (TranscriptionOptions, FileTranscriptionOptions, str, SpeakerIdentificationOptions)
    triggered = pyqtSignal(tuple)
    openai_access_token_changed = pyqtSignal(str)
    settings = Settings()

    def __init__(
        self,
        file_paths: Optional[List[str]] = None,
        url: Optional[str] = None,
        parent: Optional[QWidget] = None,
        flags: Qt.WindowType = Qt.WindowType.Widget,
    ) -> None:
        super().__init__(parent, flags)

        self.url = url
        self.file_paths = file_paths

        self.setWindowTitle(self.get_title())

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

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        # File info banner
        file_frame = QFrame(self)
        file_frame.setObjectName("file_info_frame")
        file_frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        file_frame.setStyleSheet("""
            QFrame#file_info_frame {
                background-color: palette(button);
                border: 1px solid palette(mid);
                border-radius: 6px;
                padding: 4px 8px;
            }
        """)
        file_layout = QHBoxLayout(file_frame)
        file_layout.setContentsMargins(8, 6, 8, 6)
        file_layout.setSpacing(8)

        icon_path = URL_ICON_PATH if self.url is not None else ADD_ICON_PATH
        icon_label = QLabel(file_frame)
        icon_label.setPixmap(Icon(icon_path, self).pixmap(18, 18))
        file_layout.addWidget(icon_label)

        header_label = QLabel(_("URL:") if self.url is not None else _("File:"), file_frame)
        header_label.setStyleSheet("font-weight: bold;")
        file_layout.addWidget(header_label)

        display_text, tooltip_text = self.get_title_info()
        file_name_label = FileNameLabel(display_text, tooltip_text, file_frame)
        file_layout.addWidget(file_name_label, 1)

        if self.file_paths is not None and len(self.file_paths) > 1:
            count = len(self.file_paths) - 1
            count_label = QLabel(_("(+{count} other files)").format(count=count), file_frame)
            count_label.setStyleSheet("color: palette(window-text);")
            count_label.setToolTip(file_name_label.toolTip())
            count_label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            file_layout.addWidget(count_label)

        layout.addWidget(file_frame)

        self.form_widget = FileTranscriptionFormWidget(
            transcription_options=self.transcription_options,
            file_transcription_options=self.file_transcription_options,
            parent=self,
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
                _("Speaker identification"), self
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

        layout.addWidget(self.form_widget)
        layout.addStretch(1)

        # Action bar at bottom
        self.run_button = QPushButton(_("Run"), self)
        self.run_button.setDefault(True)
        self.run_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.run_button.setMinimumHeight(38)
        self.run_button.setMinimumWidth(110)
        self.run_button.setStyleSheet("""
            QPushButton {
                background-color: #2563eb;
                color: #ffffff;
                font-weight: bold;
                border: 1px solid #1d4ed8;
                border-radius: 6px;
                padding: 6px 20px;
            }
            QPushButton:hover {
                background-color: #1d4ed8;
            }
            QPushButton:pressed {
                background-color: #1e40af;
            }
            QPushButton:focus {
                border: 2px solid palette(window-text);
                padding: 5px 19px;
            }
            QPushButton:disabled {
                background-color: palette(button);
                color: palette(button-text);
                border-color: palette(mid);
            }
        """)
        self.run_button.clicked.connect(self.on_click_run)

        self.model_requirement = QWidget(self)
        requirement_layout = QVBoxLayout(self.model_requirement)
        requirement_layout.setContentsMargins(0, 0, 0, 0)
        requirement_label = QLabel(_("Choose a model or enter its Hugging Face ID."), self)
        requirement_label.setWordWrap(True)
        requirement_layout.addWidget(requirement_label)
        self.edit_model_button = QPushButton(_("Edit model"), self)
        self.edit_model_button.clicked.connect(self.form_widget.focus_model_id)
        requirement_layout.addWidget(
            self.edit_model_button, alignment=Qt.AlignmentFlag.AlignLeft
        )

        action_layout = QHBoxLayout()
        action_layout.addWidget(self.model_requirement)
        action_layout.addStretch(1)
        action_layout.addWidget(self.run_button, alignment=Qt.AlignmentFlag.AlignBottom)
        layout.addLayout(action_layout)

        self.setLayout(layout)
        self.setMinimumWidth(500)
        self.reset_transcriber_controls()
        self.adjustSize()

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
        self.settings.settings.beginGroup("file_transcriber")
        preferences = FileTranscriptionPreferences.load(settings=self.settings.settings)
        self.settings.settings.endGroup()
        return preferences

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

        if model_path == "" and self.transcription_options.model.model_type != ModelType.OPEN_AI_WHISPER_API:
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

    def reset_transcriber_controls(self):
        model = self.transcription_options.model
        requires_model_id = model.model_type == ModelType.HUGGING_FACE or (
            model.model_type == ModelType.FASTER_WHISPER
            and model.whisper_model_size == WhisperModelSize.CUSTOM
        )
        model_id = model.hugging_face_model_id or ""
        missing_model_id = requires_model_id and not model_id.strip()
        self.model_requirement.setVisible(missing_model_id)
        self.run_button.setEnabled(not missing_model_id)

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
        super().closeEvent(event)
