import platform
from typing import Optional, List

from PyQt6.QtCore import pyqtSignal, QLocale, QSignalBlocker, Qt
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from buzz.locale import _
from buzz.settings.settings import Settings
from buzz.widgets.icon import INFO_ICON_PATH
from buzz.model_loader import (
    ModelType, TranscriptionModel, WhisperModelSize, model_root_dir, is_mms_model,
    map_language_from_mms, map_language_to_mms,
)
from buzz.settings.whisper_cpp_custom_models import get_custom_models
from buzz.transcriber.transcriber import TranscriptionOptions, Task
from buzz.widgets.model_type_combo_box import ModelTypeComboBox
from buzz.widgets.openai_api_key_line_edit import OpenAIAPIKeyLineEdit
from buzz.widgets.transcriber.advanced_settings_button import AdvancedSettingsButton
from buzz.widgets.transcriber.advanced_settings_dialog import AdvancedSettingsDialog
from buzz.widgets.transcriber.hugging_face_search_line_edit import (
    HuggingFaceSearchLineEdit,
)
from buzz.widgets.transcriber.languages_combo_box import LanguagesComboBox
from buzz.widgets.transcriber.mms_language_line_edit import MMSLanguageLineEdit
from buzz.widgets.transcriber.tasks_combo_box import TasksComboBox


class TranscriptionOptionsGroupBox(QGroupBox):
    transcription_options: TranscriptionOptions
    transcription_options_changed = pyqtSignal(TranscriptionOptions)

    def __init__(
        self,
        default_transcription_options: TranscriptionOptions = TranscriptionOptions(),
        model_types: Optional[List[ModelType]] = None,
        parent: Optional[QWidget] = None,
        show_recording_settings: bool = False,
        compact_file_mode: bool = False,
    ):
        super().__init__(title="", parent=parent)
        self.compact_file_mode = compact_file_mode
        self.settings = Settings()
        self.ui_locale = self.settings.value(Settings.Key.UI_LOCALE, QLocale().name())
        self.transcription_options = default_transcription_options
        self._using_mms = False
        self._mms_language_edited = False

        self.form_layout = QFormLayout(self)

        self.model_type_combo_box = ModelTypeComboBox(
            model_types=model_types,
            default_model=default_transcription_options.model.model_type,
            parent=self,
        )
        self.model_type_combo_box.changed.connect(self.on_model_type_changed)

        self.advanced_settings_dialog = AdvancedSettingsDialog(
            transcription_options=self.transcription_options,
            parent=self,
            show_recording_settings=show_recording_settings,
        )
        self.advanced_settings_dialog.transcription_options_changed.connect(
            self.on_transcription_options_changed
        )

        self.whisper_model_size_combo_box = QComboBox(self)
        # Items are populated in reset_visible_rows so that Whisper.cpp custom
        # models can be listed by name. Each item stores a
        # (WhisperModelSize, custom_model_id) tuple as its data.
        self.whisper_model_size_combo_box.currentIndexChanged.connect(
            self.on_whisper_model_size_changed
        )

        self.openai_access_token_edit = OpenAIAPIKeyLineEdit(
            key=default_transcription_options.openai_access_token, parent=self
        )
        self.openai_access_token_edit.key_changed.connect(
            self.on_openai_access_token_edit_changed
        )

        self.hugging_face_search_line_edit = HuggingFaceSearchLineEdit(
            default_value=default_transcription_options.model.hugging_face_model_id
        )
        self.hugging_face_search_line_edit.model_selected.connect(
            self.on_hugging_face_model_changed
        )
        self.hugging_face_search_line_edit.setVisible(False)

        self.tasks_combo_box = TasksComboBox(
            default_task=self.transcription_options.task, parent=self
        )
        self.tasks_combo_box.taskChanged.connect(self.on_task_changed)

        self.languages_combo_box = LanguagesComboBox(
            default_language=map_language_from_mms(self.transcription_options.language), parent=self
        )
        self.languages_combo_box.languageSelected.connect(self.on_language_changed)

        # MMS language input (text field for ISO 639-3 codes)
        self.mms_language_line_edit = MMSLanguageLineEdit(parent=self)
        self.mms_language_line_edit.languageChanged.connect(self.on_mms_language_changed)
        self.mms_language_line_edit.setVisible(False)

        self.advanced_settings_button = AdvancedSettingsButton(self)
        self.advanced_settings_button.clicked.connect(self.open_advanced_settings)

        self.transcribe_segment_button: Optional[QToolButton] = None
        self.translate_segment_button: Optional[QToolButton] = None
        self.task_button_group: Optional[QButtonGroup] = None

        if platform.system() == "Darwin" and platform.machine() == "arm64":
            self.whisper_model_size_layout = QHBoxLayout()
            self.whisper_model_size_layout.setContentsMargins(0, 0, 0, 0)
            self.whisper_model_size_layout.setSpacing(0)

            self.whisper_model_size_layout.addWidget(self.whisper_model_size_combo_box)

            self.load_note_tooltip_icon = QLabel()
            self.load_note_tooltip_icon.setPixmap(QIcon(INFO_ICON_PATH).pixmap(23, 23))
            self.load_note_tooltip_icon.setToolTip(
                _("First time use of a model may take up to several minutest to load."))
            self.whisper_model_size_layout.addWidget(self.load_note_tooltip_icon)
        else:
            self.load_note_tooltip_icon = None
            self.whisper_model_size_layout = None

        if self.compact_file_mode:
            self.setFlat(True)
            self.setStyleSheet("QGroupBox { border: none; margin: 0; padding: 0; background: transparent; }")

            self.languages_combo_box.setObjectName("gensubCombo")
            self.model_type_combo_box.setObjectName("gensubCombo")
            self.whisper_model_size_combo_box.setObjectName("gensubCombo")
            self.tasks_combo_box.setVisible(False)

            grid_layout = QHBoxLayout()
            grid_layout.setContentsMargins(0, 0, 0, 0)
            grid_layout.setSpacing(14)

            # Left column: Language
            lang_col = QVBoxLayout()
            lang_col.setContentsMargins(0, 0, 0, 0)
            lang_col.setSpacing(7)
            lang_label = QLabel(_("Language"), self)
            lang_label.setObjectName("fieldLabel")
            lang_col.addWidget(lang_label)
            lang_col.addWidget(self.languages_combo_box)
            lang_col.addWidget(self.mms_language_line_edit)
            grid_layout.addLayout(lang_col, 87)

            # Right column: Task segmented control
            task_col = QVBoxLayout()
            task_col.setContentsMargins(0, 0, 0, 0)
            task_col.setSpacing(7)
            task_label = QLabel(_("Task"), self)
            task_label.setObjectName("fieldLabel")
            task_col.addWidget(task_label)

            segments_frame = QFrame(self)
            segments_frame.setObjectName("taskSegments")
            segments_layout = QHBoxLayout(segments_frame)
            segments_layout.setContentsMargins(3, 3, 3, 3)
            segments_layout.setSpacing(3)

            self.task_button_group = QButtonGroup(self)
            self.task_button_group.setExclusive(True)

            self.transcribe_segment_button = QToolButton(segments_frame)
            self.transcribe_segment_button.setObjectName("segmentTab")
            self.transcribe_segment_button.setText(_("Transcribe"))
            self.transcribe_segment_button.setCheckable(True)
            self.transcribe_segment_button.setCursor(Qt.CursorShape.PointingHandCursor)
            self.transcribe_segment_button.setSizePolicy(
                QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
            )
            self.transcribe_segment_button.clicked.connect(
                lambda: self._select_task_from_segment(Task.TRANSCRIBE)
            )
            self.task_button_group.addButton(self.transcribe_segment_button)
            segments_layout.addWidget(self.transcribe_segment_button, 75)

            self.translate_segment_button = QToolButton(segments_frame)
            self.translate_segment_button.setObjectName("segmentTab")
            self.translate_segment_button.setText(_("Translate to English"))
            self.translate_segment_button.setCheckable(True)
            self.translate_segment_button.setCursor(Qt.CursorShape.PointingHandCursor)
            self.translate_segment_button.setSizePolicy(
                QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
            )
            self.translate_segment_button.clicked.connect(
                lambda: self._select_task_from_segment(Task.TRANSLATE)
            )
            self.task_button_group.addButton(self.translate_segment_button)
            segments_layout.addWidget(self.translate_segment_button, 125)

            self._sync_task_segments(self.transcription_options.task)

            task_col.addWidget(segments_frame)
            grid_layout.addLayout(task_col, 133)

            self.form_layout.setContentsMargins(0, 0, 0, 0)
            self.form_layout.setSpacing(0)
            self.form_layout.addRow(grid_layout)

            # Advanced rows placed in container widget
            self.advanced_container = QWidget(self)
            self.advanced_layout = QFormLayout(self.advanced_container)
            self.advanced_layout.setContentsMargins(0, 4, 0, 0)
            self.advanced_layout.setSpacing(8)

            self.advanced_layout.addRow(_("Model:"), self.model_type_combo_box)
            if self.whisper_model_size_layout is not None:
                self.advanced_layout.addRow("", self.whisper_model_size_layout)
            else:
                self.advanced_layout.addRow("", self.whisper_model_size_combo_box)
            self.advanced_layout.addRow("", self.hugging_face_search_line_edit)
            self.advanced_layout.addRow(_("Api Key:"), self.openai_access_token_edit)
            self.advanced_layout.addRow("", self.advanced_settings_button)
        else:
            self.advanced_container = None
            self.advanced_layout = None

            self.form_layout.addRow(_("Model:"), self.model_type_combo_box)
            if self.whisper_model_size_layout is not None:
                self.form_layout.addRow("", self.whisper_model_size_layout)
            else:
                self.form_layout.addRow("", self.whisper_model_size_combo_box)

            self.form_layout.addRow("", self.hugging_face_search_line_edit)
            self.form_layout.addRow(_("Api Key:"), self.openai_access_token_edit)
            self.form_layout.addRow(_("Task:"), self.tasks_combo_box)
            self.form_layout.addRow(_("Language:"), self.languages_combo_box)
            self.form_layout.addRow(_("Language:"), self.mms_language_line_edit)
            self.form_layout.addRow("", self.advanced_settings_button)

        self.reset_visible_rows(initial=True)
        self.setLayout(self.form_layout)

    def _select_task_from_segment(self, task: Task):
        with QSignalBlocker(self.tasks_combo_box):
            if task in self.tasks_combo_box.tasks:
                self.tasks_combo_box.setCurrentIndex(self.tasks_combo_box.tasks.index(task))
        self.on_task_changed(task)

    def _sync_task_segments(self, task: Task):
        if self.transcribe_segment_button is not None:
            self.transcribe_segment_button.setChecked(task == Task.TRANSCRIBE)
        if self.translate_segment_button is not None:
            self.translate_segment_button.setChecked(task == Task.TRANSLATE)

    def on_openai_access_token_edit_changed(self, access_token: str):
        self.transcription_options.openai_access_token = access_token
        self.transcription_options_changed.emit(self.transcription_options)

    def on_language_changed(self, language: str):
        if language == "":
            language = None

        self.transcription_options.language = language
        self.transcription_options.use_default_language = False
        self.transcription_options_changed.emit(self.transcription_options)

    def on_mms_language_changed(self, language: str):
        """Handle MMS language code changes."""
        self._mms_language_edited = True
        if language == "":
            language = "eng"  # Default to English for MMS

        self.transcription_options.language = language
        self.transcription_options.use_default_language = False
        self.transcription_options_changed.emit(self.transcription_options)

    def on_task_changed(self, task: Task):
        self.transcription_options.task = task
        self._sync_task_segments(task)
        if self.transcription_options.use_default_model:
            default_model = TranscriptionModel.default(for_translation=task == Task.TRANSLATE)
            self.transcription_options.model.whisper_model_size = default_model.whisper_model_size
            self.whisper_model_size_combo_box.blockSignals(True)
            self._select_current_whisper_model_size()
            self.whisper_model_size_combo_box.blockSignals(False)
        self.transcription_options_changed.emit(self.transcription_options)

    def open_advanced_settings(self):
        self.advanced_settings_dialog.exec()

    def on_transcription_options_changed(
        self, transcription_options: TranscriptionOptions
    ):
        self.transcription_options = transcription_options
        self.transcription_options_changed.emit(transcription_options)

    def reset_visible_rows(self, *, initial=False):
        model = self.transcription_options.model
        model_type = model.model_type
        whisper_model_size = model.whisper_model_size

        if (model_type == ModelType.HUGGING_FACE
            or (whisper_model_size == WhisperModelSize.CUSTOM
                and model_type == ModelType.FASTER_WHISPER)):
            if not initial or not model.hugging_face_model_id:
                model.hugging_face_model_id = self.settings.load_custom_model_id(model)
            self.hugging_face_search_line_edit.setText(model.hugging_face_model_id)

        target_layout = self.advanced_layout if self.compact_file_mode else self.form_layout

        target_layout.setRowVisible(
            self.hugging_face_search_line_edit,
            (model_type == ModelType.HUGGING_FACE)
            or (model_type == ModelType.FASTER_WHISPER
                and whisper_model_size == WhisperModelSize.CUSTOM),
            )

        self._populate_whisper_model_size_combo_box()

        target_layout.setRowVisible(
            self.whisper_model_size_combo_box,
            (model_type == ModelType.WHISPER)
            or (model_type == ModelType.WHISPER_CPP)
            or (model_type == ModelType.FASTER_WHISPER),
        )
        if self.whisper_model_size_layout is not None:
            target_layout.setRowVisible(
                self.whisper_model_size_layout,
                (model_type == ModelType.WHISPER)
                or (model_type == ModelType.WHISPER_CPP)
                or (model_type == ModelType.FASTER_WHISPER),
            )

        target_layout.setRowVisible(
            self.openai_access_token_edit, model_type == ModelType.OPEN_AI_WHISPER_API
        )

        # Note on Apple Silicon Macs
        if self.load_note_tooltip_icon is not None:
            self.load_note_tooltip_icon.setVisible(
                self.transcription_options.model.model_type == ModelType.WHISPER_CPP
            )

        # Update language widget visibility (MMS vs Whisper)
        self._update_language_widget_visibility(initial=initial)

    def on_model_type_changed(self, model_type: ModelType):
        self.transcription_options.model.model_type = model_type
        self.transcription_options.use_default_model = False
        if not model_type.supports_initial_prompt:
            self.transcription_options.initial_prompt = ""

        if (self.transcription_options.model.whisper_model_size == WhisperModelSize.LUMII
                and model_type != ModelType.WHISPER_CPP):
            self.transcription_options.model.whisper_model_size = WhisperModelSize.LARGEV3TURBO

        self.reset_visible_rows()
        self.transcription_options_changed.emit(self.transcription_options)

    def _populate_whisper_model_size_combo_box(self):
        """Rebuild the model-size items, listing Whisper.cpp custom models by name.

        Each item stores a (WhisperModelSize, custom_model_id) tuple. Regular
        sizes use a None id; Whisper.cpp custom models carry their registry id so
        several of them can coexist and be selected independently.
        """
        model_type = self.transcription_options.model.model_type
        combo = self.whisper_model_size_combo_box

        combo.blockSignals(True)
        combo.clear()

        for size in WhisperModelSize:
            if size in {WhisperModelSize.CUSTOM, WhisperModelSize.LUMII}:
                continue
            combo.addItem(size.value.title(), (size, None))

        # LUMII (Latvian) is only offered for Whisper.cpp in the Latvian locale.
        if model_type == ModelType.WHISPER_CPP and self.ui_locale == "lv_LV":
            combo.addItem(
                WhisperModelSize.LUMII.value.title(), (WhisperModelSize.LUMII, None)
            )

        if model_type == ModelType.FASTER_WHISPER:
            combo.addItem(
                _("Custom"), (WhisperModelSize.CUSTOM, None)
            )
        elif model_type == ModelType.WHISPER_CPP:
            for model in get_custom_models(model_root_dir):
                combo.addItem(
                    model.name or _("Custom"), (WhisperModelSize.CUSTOM, model.id)
                )

        self._select_current_whisper_model_size()
        combo.blockSignals(False)

    def _select_current_whisper_model_size(self):
        combo = self.whisper_model_size_combo_box
        model = self.transcription_options.model
        target = (model.whisper_model_size, getattr(model, "custom_model_id", None))

        for index in range(combo.count()):
            if combo.itemData(index) == target:
                combo.setCurrentIndex(index)
                return
        # Fall back to matching by size alone (e.g. a custom id that no longer
        # exists), so the selection stays valid.
        for index in range(combo.count()):
            data = combo.itemData(index)
            if data is not None and data[0] == model.whisper_model_size:
                combo.setCurrentIndex(index)
                return

    def on_whisper_model_size_changed(self, _index: int):
        data = self.whisper_model_size_combo_box.currentData()
        if data is None:
            return
        model_size, custom_model_id = data
        self.transcription_options.model.whisper_model_size = model_size
        self.transcription_options.model.custom_model_id = custom_model_id
        self.transcription_options.use_default_model = False

        self.reset_visible_rows()

        self.transcription_options_changed.emit(self.transcription_options)

    def on_hugging_face_model_changed(self, model: str):
        self.transcription_options.model.hugging_face_model_id = model
        self.transcription_options.use_default_model = False
        self.transcription_options_changed.emit(self.transcription_options)

        self.settings.save_custom_model_id(self.transcription_options.model)

        # Update language widget visibility based on whether this is an MMS model
        self._update_language_widget_visibility()

    def _update_language_widget_visibility(self, *, initial=False):
        """Update language widget visibility based on whether the selected model is MMS."""
        model_type = self.transcription_options.model.model_type
        model_id = self.transcription_options.model.hugging_face_model_id

        # Check if this is an MMS model
        is_mms = (model_type == ModelType.HUGGING_FACE and is_mms_model(model_id))

        # Show MMS language input for MMS models, show dropdown for others
        if self.compact_file_mode:
            self.mms_language_line_edit.setVisible(is_mms)
            self.languages_combo_box.setVisible(not is_mms)
        else:
            self.form_layout.setRowVisible(self.mms_language_line_edit, is_mms)
            self.form_layout.setRowVisible(self.languages_combo_box, not is_mms)

        was_mms, self._using_mms = self._using_mms, is_mms
        if is_mms:
            if not was_mms and not self._mms_language_edited:
                language = map_language_to_mms(self.transcription_options.language)
                with QSignalBlocker(self.mms_language_line_edit):
                    self.mms_language_line_edit.setText(language)
            if initial and not self.transcription_options.use_default_language:
                self._mms_language_edited = True
            language = self.mms_language_line_edit.language() or map_language_to_mms(None)
        else:
            current_index = self.languages_combo_box.currentIndex()
            language = self.languages_combo_box.languages[current_index][0] or None
        if self.transcription_options.language != language:
            self.transcription_options.language = language
            self.transcription_options_changed.emit(self.transcription_options)
