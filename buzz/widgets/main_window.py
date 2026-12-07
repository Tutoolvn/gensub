import logging
import os
from typing import List, Optional, Set, Tuple
from uuid import UUID

from PyQt6 import QtGui, sip
from PyQt6.QtCore import (
    QModelIndex,
    QObject,
    QPoint,
    Qt,
    QThread,
    QThreadPool,
    pyqtSignal,
    pyqtSlot,
)
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtSql import QSqlQuery
from PyQt6.QtWidgets import (
    QDialog,
    QFileDialog,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QMainWindow,
    QMessageBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from buzz.db.entity.transcription import Transcription
from buzz.db.service.transcription_service import TranscriptionService
from buzz.file_transcriber_queue_worker import FileTranscriberQueueWorker
from buzz.locale import _
from buzz.model_loader import ModelType
from buzz.paths import resolve_document_portal_path
from buzz.plugins.manager import PluginManager
from buzz.plugins.post_processing import FnRunnable
from buzz.settings.settings import Settings
from buzz.settings.shortcuts import Shortcuts
from buzz.sleep_inhibitor import SleepInhibitor
from buzz.store.keyring_store import Key, set_password
from buzz.transcriber.transcriber import (
    SUPPORTED_AUDIO_FORMATS,
    SUPPORTED_EXTENSIONS,
    FileTranscriptionOptions,
    FileTranscriptionTask,
    Segment,
    TranscriptionOptions,
)
from buzz.update_checker import UpdateChecker, UpdateInfo
from buzz.widgets.empty_state_widget import EmptyStateWidget
from buzz.widgets.jobs_page_widget import JobsPageWidget
from buzz.widgets.main_window_toolbar import MainWindowToolbar
from buzz.widgets.menu_bar import MenuBar
from buzz.widgets.preferences_dialog.models.preferences import Preferences
from buzz.widgets.sidebar_widget import SidebarWidget
from buzz.widgets.system_tray import SystemTray
from buzz.widgets.theme import (
    DIALOG_SCRIM_COLOR,
    DIALOG_SHADOW_COLOR,
    DISPLAY_APP_NAME,
    app_icon,
    ensure_widget_theme,
)
from buzz.widgets.transcriber.file_transcriber_widget import FileTranscriberWidget
from buzz.widgets.transcriber.speaker_identification_options_widget import (
    SpeakerIdentificationOptions,
)
from buzz.widgets.transcription_task_folder_watcher import (
    TranscriptionTaskFolderWatcher,
)
from buzz.widgets.transcription_tasks_table_widget import (
    TranscriptionTasksTableWidget,
)
from buzz.widgets.transcription_viewer.export_transcription_menu import (
    ExportTranscriptionMenu,
)
from buzz.widgets.transcription_viewer.transcription_viewer_widget import (
    TranscriptionViewerWidget,
)
from buzz.widgets.update_dialog import UpdateDialog


def find_media_files_in_folder(folder: str) -> List[str]:
    file_paths = []
    for dirpath, _dirs, filenames in os.walk(folder):
        for filename in sorted(filenames):
            if os.path.splitext(filename)[1].lower() in SUPPORTED_EXTENSIONS:
                file_paths.append(os.path.join(dirpath, filename))
    return file_paths


class _DummyTranslationSignal(QObject):
    translation = pyqtSignal(str, int)


class ModalDialogOverlay(QDialog):
    """Translucent backdrop hosting FileTranscriberWidget centered over MainWindow (Screen 3)."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(24, 24, 24, 24)
        self._layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._dialog: Optional[QWidget] = None
        self.hide()

    def present(self, dialog: QWidget) -> None:
        self.clear()
        self._dialog = dialog
        dialog.setParent(self)

        shadow = QGraphicsDropShadowEffect(dialog)
        shadow.setBlurRadius(48)
        shadow.setOffset(0, 16)
        shadow.setColor(QColor(*DIALOG_SHADOW_COLOR))
        dialog.setGraphicsEffect(shadow)

        self._layout.addWidget(dialog, 0, Qt.AlignmentFlag.AlignCenter)
        self.follow_parent_geometry()
        self.show()
        self.raise_()
        self.activateWindow()
        dialog.show()
        dialog.setFocus()

    def follow_parent_geometry(self) -> None:
        parent = self.parentWidget()
        self.setGeometry(parent.rect().translated(parent.mapToGlobal(QPoint())))

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(event.rect(), QColor(*DIALOG_SCRIM_COLOR))

    def clear(self) -> None:
        if self._dialog is not None:
            self._dialog.close()

    def dismiss(self) -> None:
        if self._dialog is not None:
            dlg = self._dialog
            self._dialog = None
            if not sip.isdeleted(dlg):
                self._layout.removeWidget(dlg)
                dlg.hide()
                dlg.deleteLater()
        self.hide()

    def reject(self) -> None:
        self.clear()
        super().reject()

    def closeEvent(self, event) -> None:
        self.clear()
        super().closeEvent(event)

    def mousePressEvent(self, event) -> None:
        if self._dialog is not None and not sip.isdeleted(self._dialog):
            if not self._dialog.geometry().contains(event.position().toPoint()):
                self._dialog.close()
                event.accept()
                return
        super().mousePressEvent(event)


class MainWindow(QMainWindow):
    table_widget: TranscriptionTasksTableWidget
    transcriptions_updated = pyqtSignal(UUID)

    def __init__(self, transcription_service: TranscriptionService):
        super().__init__(flags=Qt.WindowType.Window)
        ensure_widget_theme(self)

        self.setWindowTitle(DISPLAY_APP_NAME)
        self.setWindowIcon(app_icon())
        self.setAcceptDrops(True)

        self.settings = Settings()
        self.sleep_inhibitor = SleepInhibitor(
            enabled=self.settings.value(
                Settings.Key.PREVENT_SLEEP_WHILE_TRANSCRIBING,
                True,
            )
        )

        self.shortcuts = Shortcuts(settings=self.settings)

        self.quit_on_complete = False
        self._quitting = False
        self.pending_quit_task_uids: Set[UUID] = set()
        self.transcription_service = transcription_service
        self._user_selected_page: Optional[str] = None
        self._open_viewers: List[TranscriptionViewerWidget] = []

        self.plugin_manager = PluginManager(self.transcription_service, self.settings)
        try:
            self.plugin_manager.initialize()
        except Exception as exc:
            logging.error(f"Failed to initialize plugins: {exc}", exc_info=True)

        self._update_info: Optional[UpdateInfo] = None

        # Keep legacy toolbar for shortcuts, actions & tests, hidden in Gen✓Sub UI
        self.toolbar = MainWindowToolbar(shortcuts=self.shortcuts, parent=self)
        self.toolbar.new_transcription_action_triggered.connect(
            self.on_new_transcription_action_triggered
        )
        self.toolbar.new_url_transcription_action_triggered.connect(
            self.on_new_url_transcription_action_triggered
        )
        self.toolbar.open_transcript_action_triggered.connect(
            self.open_transcript_viewer
        )
        self.toolbar.clear_history_action_triggered.connect(
            self.on_clear_history_action_triggered
        )
        self.toolbar.stop_transcription_action_triggered.connect(
            self.on_stop_transcription_action_triggered
        )
        self.addToolBar(self.toolbar)
        self.toolbar.update_action_triggered.connect(self.on_update_action_triggered)
        self.toolbar.setVisible(False)
        self.setUnifiedTitleAndToolBarOnMac(True)

        self.preferences = self.load_preferences(settings=self.settings)
        self.menu_bar = MenuBar(
            shortcuts=self.shortcuts,
            preferences=self.preferences,
            plugin_manager=self.plugin_manager,
            parent=self,
        )
        self.menu_bar.import_action_triggered.connect(
            self.on_new_transcription_action_triggered
        )
        self.menu_bar.import_url_action_triggered.connect(
            self.on_new_url_transcription_action_triggered
        )
        self.menu_bar.import_folder_action_triggered.connect(
            self.on_import_folder_action_triggered
        )
        self.menu_bar.shortcuts_changed.connect(self.on_shortcuts_changed)
        self.menu_bar.openai_api_key_changed.connect(
            self.on_openai_access_token_changed
        )
        self.menu_bar.preferences_changed.connect(self.on_preferences_changed)
        self.setMenuBar(self.menu_bar)
        self.menu_bar.setVisible(False)

        # Register key actions on MainWindow so shortcuts remain active while menubar/toolbar are hidden
        self.addActions(
            [
                self.menu_bar.import_action,
                self.menu_bar.import_url_action,
                self.menu_bar.preferences_action,
                self.toolbar.record_action,
                self.toolbar.stop_transcription_action,
                self.toolbar.clear_history_action,
            ]
        )

        # Workspace shell: left 224px sidebar + right stacked pages
        self.workspace_widget = QWidget(self)
        self.workspace_widget.setObjectName("gensubWorkspace")
        workspace_layout = QHBoxLayout(self.workspace_widget)
        workspace_layout.setContentsMargins(0, 0, 0, 0)
        workspace_layout.setSpacing(0)

        self.sidebar = SidebarWidget(self.workspace_widget)
        self.sidebar.home_clicked.connect(self.show_home_page)
        self.sidebar.jobs_clicked.connect(self.show_jobs_page)
        self.sidebar.import_folder_requested.connect(
            self.on_import_folder_action_triggered
        )
        self.sidebar.preferences_requested.connect(
            self.menu_bar.on_preferences_action_triggered
        )
        self.sidebar.plugins_requested.connect(
            self.menu_bar.on_plugins_action_triggered
        )
        self.sidebar.about_requested.connect(self.menu_bar.on_about_action_triggered)
        self.sidebar.help_requested.connect(self.menu_bar.on_help_action_triggered)
        self.sidebar.support_requested.connect(self.menu_bar.on_support_action_triggered)
        self.sidebar.update_action.triggered.connect(self.on_update_action_triggered)
        workspace_layout.addWidget(self.sidebar)

        self.table_widget = TranscriptionTasksTableWidget(self)
        self.table_widget.transcription_service = self.transcription_service
        self.table_widget.doubleClicked.connect(self.on_table_double_clicked)
        self.table_widget.return_clicked.connect(self.open_transcript_viewer)
        self.table_widget.delete_requested.connect(
            self.on_clear_history_action_triggered
        )
        self.table_widget.stop_requested.connect(
            self.on_stop_transcription_action_triggered
        )
        self.table_widget.open_row_requested.connect(self.open_transcription_viewer)
        self.table_widget.export_row_requested.connect(self.on_export_row_requested)
        self.table_widget.delete_row_requested.connect(self.on_delete_row_requested)
        self.table_widget.selectionModel().selectionChanged.connect(
            self.on_table_selection_changed
        )
        self.transcriptions_updated.connect(self.on_transcriptions_updated)

        self.empty_state_widget = EmptyStateWidget(self.workspace_widget)
        self.empty_state_widget.new_transcription_clicked.connect(
            self.on_new_transcription_action_triggered
        )
        self.empty_state_widget.record_clicked.connect(
            self.toolbar.on_record_action_triggered
        )
        self.empty_state_widget.url_transcription_clicked.connect(
            self.on_new_url_transcription_action_triggered
        )

        self.jobs_page = JobsPageWidget(self.table_widget, self.workspace_widget)
        self.jobs_page.new_transcription_clicked.connect(
            self.on_new_transcription_action_triggered
        )
        self.jobs_page.record_clicked.connect(
            self.toolbar.on_record_action_triggered
        )
        self.jobs_page.total_count_changed.connect(self.sidebar.set_jobs_count)

        self.viewer_host = QWidget(self.workspace_widget)
        self.viewer_host.setObjectName("reviewPage")
        self.viewer_host_layout = QVBoxLayout(self.viewer_host)
        self.viewer_host_layout.setContentsMargins(0, 0, 0, 0)
        self.viewer_host_layout.setSpacing(0)

        self.stacked_widget = QStackedWidget(self.workspace_widget)
        self.stacked_widget.addWidget(self.empty_state_widget)
        self.stacked_widget.addWidget(self.jobs_page)
        self.stacked_widget.addWidget(self.viewer_host)
        workspace_layout.addWidget(self.stacked_widget, 1)

        self.setCentralWidget(self.workspace_widget)

        self.dialog_overlay = ModalDialogOverlay(self)

        self.table_widget.model().rowsInserted.connect(
            lambda *_: self.update_empty_state()
        )
        self.table_widget.model().rowsRemoved.connect(
            lambda *_: self.update_empty_state()
        )
        self.table_widget.model().modelReset.connect(self.update_empty_state)
        self.update_empty_state()

        # Start transcriber thread
        self.transcriber_thread = QThread()
        self.transcriber_worker = FileTranscriberQueueWorker()
        self.transcriber_worker.plugin_manager = self.plugin_manager
        self.transcriber_worker.moveToThread(self.transcriber_thread)

        self.transcriber_worker.task_started.connect(self.on_task_started)
        self.transcriber_worker.task_progress.connect(self.on_task_progress)
        self.transcriber_worker.task_download_progress.connect(
            self.on_task_download_progress
        )
        self.transcriber_worker.task_error.connect(self.on_task_error)
        self.transcriber_worker.task_completed.connect(self.on_task_completed)
        self.transcriber_worker.queue_busy_changed.connect(
            self.on_queue_busy_changed,
            Qt.ConnectionType.QueuedConnection,
        )
        self.transcriber_worker.completed.connect(self.transcriber_thread.quit)
        self.transcriber_thread.started.connect(self.transcriber_worker.run)
        self.transcriber_thread.start()

        self.load_geometry()

        self.folder_watcher = TranscriptionTaskFolderWatcher(
            tasks={},
            preferences=self.preferences.folder_watch,
        )
        self.folder_watcher.task_found.connect(self.on_folder_watch_task_found)
        self.folder_watcher.task_settled.connect(self.on_folder_watch_task_settled)
        self.folder_watcher.task_discarded.connect(
            self.on_folder_watch_task_discarded
        )
        self.folder_watcher.find_tasks()

        self.transcription_viewer_widget: Optional[TranscriptionViewerWidget] = None

        self._init_update_checker()
        self._maybe_show_cuda_prompt()

        self.system_tray = SystemTray(self, self.settings)
        self.menu_bar.quit_action_triggered.connect(lambda: self.system_tray.quit())

    def show_home_page(self) -> None:
        self._close_embedded_viewer(switch_to_jobs=False)
        self._user_selected_page = "home"
        self.stacked_widget.setCurrentWidget(self.empty_state_widget)
        self.sidebar.set_active_page("home")
        if self.sidebar.jobs_button.hasFocus():
            self.empty_state_widget.setFocus(Qt.FocusReason.OtherFocusReason)
        self.setWindowTitle(DISPLAY_APP_NAME)

    def show_jobs_page(self) -> None:
        self._close_embedded_viewer(switch_to_jobs=False)
        self._user_selected_page = "jobs"
        self.jobs_page.refresh_filters()
        self.stacked_widget.setCurrentWidget(self.jobs_page)
        self.sidebar.set_active_page("jobs")
        if self.sidebar.home_button.hasFocus():
            self.table_widget.setFocus(Qt.FocusReason.OtherFocusReason)
        self.setWindowTitle(DISPLAY_APP_NAME)

    def _close_embedded_viewer(self, switch_to_jobs: bool = True) -> None:
        viewer = self.transcription_viewer_widget
        if viewer is not None and not sip.isdeleted(viewer):
            self.viewer_host_layout.removeWidget(viewer)
            viewer.close()
        self.transcription_viewer_widget = None
        if switch_to_jobs:
            self.jobs_page.refresh_filters()
            row_count = (
                self.table_widget.model().rowCount()
                if self.table_widget.model() is not None
                else 0
            )
            if row_count > 0:
                self.stacked_widget.setCurrentWidget(self.jobs_page)
                self.sidebar.set_active_page("jobs")
            else:
                self.stacked_widget.setCurrentWidget(self.empty_state_widget)
                self.sidebar.set_active_page("home")
            self.setWindowTitle(DISPLAY_APP_NAME)

    def close_current_page(self) -> bool:
        if self.stacked_widget.currentWidget() is not self.viewer_host:
            return False
        self._close_embedded_viewer()
        return True

    def on_export_row_requested(
        self, transcription: Transcription, global_pos: QPoint
    ) -> None:
        segments = self.transcription_service.get_transcription_segments(
            transcription_id=transcription.id_as_uuid
        )
        has_translations = any((s.translation or "").strip() for s in segments)
        dummy_signal = _DummyTranslationSignal(self)
        menu = ExportTranscriptionMenu(
            transcription=transcription,
            transcription_service=self.transcription_service,
            has_translation=has_translations,
            translation=dummy_signal.translation,
            parent=self,
        )
        menu.exec(global_pos)

    def on_delete_row_requested(self, transcription: Transcription) -> None:
        model = self.table_widget.model()
        if model is None:
            return
        for row in range(model.rowCount()):
            if model.record(row).value("id") == transcription.id:
                self.table_widget.clearSelection()
                self.table_widget.selectRow(row)
                self.on_clear_history_action_triggered()
                return

    def on_preferences_changed(self, preferences: Preferences):
        self.preferences = preferences
        self.save_preferences(preferences)
        self._refresh_sidebar_processing_notice()
        self.system_tray.update_preferences()
        self.sleep_inhibitor.set_enabled(
            self.settings.value(
                Settings.Key.PREVENT_SLEEP_WHILE_TRANSCRIBING,
                True,
            )
        )
        self.folder_watcher.set_preferences(preferences.folder_watch)
        self.folder_watcher.find_tasks()

    @pyqtSlot(bool)
    def on_queue_busy_changed(self, busy: bool):
        self.sleep_inhibitor.set_busy(busy)

    def save_preferences(self, preferences: Preferences):
        self.settings.settings.beginGroup("preferences")
        preferences.save(self.settings.settings)
        self.settings.settings.endGroup()

    def load_preferences(self, settings: Settings):
        settings.settings.beginGroup("preferences")
        preferences = Preferences.load(settings.settings)
        settings.settings.endGroup()
        return preferences

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dropEvent(self, event):
        file_paths = []
        for url in event.mimeData().urls():
            path = resolve_document_portal_path(url.toLocalFile())
            if os.path.isdir(path):
                file_paths.extend(find_media_files_in_folder(path))
            elif path:
                file_paths.append(path)

        if len(file_paths) == 0:
            event.ignore()
            return

        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        self.open_file_transcriber_widget(file_paths=file_paths)

    def on_file_transcriber_triggered(
        self,
        options: Tuple[
            TranscriptionOptions,
            FileTranscriptionOptions,
            str,
            SpeakerIdentificationOptions,
        ],
    ):
        (
            transcription_options,
            file_transcription_options,
            model_path,
            speaker_options,
        ) = options
        speaker_task_options = dict(
            identify_speakers=speaker_options.identify_speakers,
            speaker_diarizer=speaker_options.speaker_diarizer,
            speaker_count=speaker_options.speaker_count,
            merge_speaker_sentences=speaker_options.merge_speaker_sentences,
        )

        if file_transcription_options.file_paths is not None:
            for file_path in file_transcription_options.file_paths:
                task = FileTranscriptionTask(
                    transcription_options=transcription_options,
                    file_transcription_options=file_transcription_options,
                    model_path=model_path,
                    file_path=file_path,
                    source=FileTranscriptionTask.Source.FILE_IMPORT,
                    **speaker_task_options,
                )
                self.add_task(task)
        else:
            task = FileTranscriptionTask(
                transcription_options=transcription_options,
                file_transcription_options=file_transcription_options,
                model_path=model_path,
                url=file_transcription_options.url,
                source=FileTranscriptionTask.Source.URL_IMPORT,
                **speaker_task_options,
            )
            self.add_task(task)

    def on_clear_history_action_triggered(self):
        selected_rows = self.table_widget.selectionModel().selectedRows()
        if len(selected_rows) == 0:
            return

        selected_transcriptions = [
            self.table_widget.transcription(row) for row in selected_rows
        ]
        selected_transcription_ids = [
            transcription.id_as_uuid for transcription in selected_transcriptions
        ]
        active_transcription_ids = [
            transcription.id_as_uuid
            for transcription in selected_transcriptions
            if transcription.status_as_status
            in (
                FileTranscriptionTask.Status.QUEUED,
                FileTranscriptionTask.Status.IN_PROGRESS,
            )
        ]

        question_box = QMessageBox()
        question_box.setWindowTitle(_("Delete selected items"))
        question_box.setIcon(QMessageBox.Icon.Question)
        if len(active_transcription_ids) > 0:
            question_box.setText(
                _(
                    "Are you sure you want to delete the selected transcription(s)? "
                    "Running or queued tasks will be canceled. "
                    "This action cannot be undone."
                ),
            )
        else:
            question_box.setText(
                _(
                    "Are you sure you want to delete the selected transcription(s)? "
                    "This action cannot be undone."
                ),
            )
        question_box.setStandardButtons(
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        question_box.button(QMessageBox.StandardButton.Yes).setText(_("Ok"))
        question_box.button(QMessageBox.StandardButton.No).setText(_("Cancel"))

        reply = question_box.exec()

        if reply == QMessageBox.StandardButton.Yes:
            for transcription_id in active_transcription_ids:
                self.transcriber_worker.cancel_task(transcription_id)
            self.table_widget.delete_transcriptions(selected_transcription_ids)
            self.jobs_page.refresh_filters()
            self.update_empty_state()

    def on_stop_transcription_action_triggered(self):
        selected_transcriptions = self.table_widget.selected_transcriptions()
        for transcription in selected_transcriptions:
            if transcription.status_as_status not in (
                FileTranscriptionTask.Status.QUEUED,
                FileTranscriptionTask.Status.IN_PROGRESS,
            ):
                continue
            transcription_id = transcription.id_as_uuid
            self.transcriber_worker.cancel_task(transcription_id)
            self.transcription_service.update_transcription_as_canceled(
                transcription_id
            )
            self._refresh_task_status(transcription_id)
            self.on_table_selection_changed()

    def on_new_transcription_action_triggered(self):
        last_folder = self.settings.value(Settings.Key.LAST_IMPORT_FOLDER, "")
        names = (_("Media files"), _("Audio files"), _("Video files"), _("All files"))
        filters = ";;".join(
            f"{name} ({file_filter.partition(' (')[2]}"
            for name, file_filter in zip(
                names, SUPPORTED_AUDIO_FORMATS.split(";;"), strict=True
            )
        )

        (file_paths, __) = QFileDialog.getOpenFileNames(
            self, _("Select audio file"), last_folder, filters
        )
        if len(file_paths) == 0:
            return
        file_paths = [resolve_document_portal_path(path) for path in file_paths]

        self.settings.set_value(
            Settings.Key.LAST_IMPORT_FOLDER, os.path.dirname(file_paths[0])
        )

        self.open_file_transcriber_widget(file_paths)

    def on_new_url_transcription_action_triggered(self):
        from buzz.widgets.import_url_dialog import ImportURLDialog

        url = ImportURLDialog.prompt(parent=self)
        if url is not None:
            self.open_file_transcriber_widget(url=url)

    def on_import_folder_action_triggered(self):
        last_folder = self.settings.value(Settings.Key.LAST_IMPORT_FOLDER, "")
        folder = QFileDialog.getExistingDirectory(
            self, _("Select folder"), last_folder
        )
        if not folder:
            return
        folder = resolve_document_portal_path(folder)
        self.settings.set_value(Settings.Key.LAST_IMPORT_FOLDER, folder)
        file_paths = find_media_files_in_folder(folder)
        if not file_paths:
            return
        self.open_file_transcriber_widget(file_paths)

    def open_file_transcriber_widget(
        self,
        file_paths: Optional[List[str]] = None,
        url: Optional[str] = None,
        duration_ms: Optional[int] = None,
    ):
        self.dialog_overlay.clear()
        file_transcriber_window = FileTranscriberWidget(
            file_paths=file_paths,
            url=url,
            parent=self.dialog_overlay,
            flags=Qt.WindowType.Widget,
            embedded_dialog=True,
            duration_ms=duration_ms,
        )
        file_transcriber_window.triggered.connect(self.on_file_transcriber_triggered)
        file_transcriber_window.openai_access_token_changed.connect(
            self.on_openai_access_token_changed
        )
        if isinstance(file_transcriber_window, QWidget):
            file_transcriber_window.closed.connect(self.dialog_overlay.dismiss)
            self.dialog_overlay.present(file_transcriber_window)
            file_transcriber_window.reset_transcriber_controls()
        else:
            file_transcriber_window.show()
        return file_transcriber_window

    def _refresh_sidebar_processing_notice(self) -> None:
        api_model = ModelType.OPEN_AI_WHISPER_API
        query = QSqlQuery(self.table_widget.model().database())
        query.prepare(
            "SELECT 1 FROM transcription WHERE model_type = ? AND status IN (?, ?) LIMIT 1"
        )
        query.addBindValue(api_model.value)
        query.addBindValue(FileTranscriptionTask.Status.QUEUED.value)
        query.addBindValue(FileTranscriptionTask.Status.IN_PROGRESS.value)
        if query.exec():
            # A running task keeps the client it started with, so the configured URL
            # may no longer name its server: say only that audio goes to an API.
            notice = (
                _("Audio will be sent to the configured API server.")
                if query.next()
                else ""
            )
            self.sidebar.set_api_processing_notice(notice)
        else:
            logging.warning(
                "Could not check API transcription tasks: %s", query.lastError().text()
            )

    @staticmethod
    def on_openai_access_token_changed(access_token: str):
        try:
            set_password(Key.OPENAI_API_KEY, access_token)
        except Exception as exc:
            logging.error("Unable to write to keyring: %s", exc)
            QMessageBox.critical(
                None, _("Error"), _("Unable to save OpenAI API key to keyring")
            )

    def open_transcript_viewer(self):
        transcriptions = self.table_widget.selected_transcriptions()
        for index, transcription in enumerate(transcriptions):
            self.open_transcription_viewer(transcription, embedded=index == 0)

    def on_table_selection_changed(self):
        self.toolbar.set_open_transcript_action_enabled(
            self.should_enable_open_transcript_action()
        )
        self.toolbar.set_stop_transcription_action_enabled(
            self.should_enable_stop_transcription_action()
        )
        self.toolbar.set_clear_history_action_enabled(
            self.should_enable_clear_history_action()
        )

    def should_enable_open_transcript_action(self):
        selected_transcriptions = self.table_widget.selected_transcriptions()
        if len(selected_transcriptions) == 0:
            return False
        return all(
            MainWindow.can_open_transcript(transcription)
            for transcription in selected_transcriptions
        )

    @staticmethod
    def can_open_transcript(transcription: Transcription) -> bool:
        return FileTranscriptionTask.Status(transcription.status) in (
            FileTranscriptionTask.Status.COMPLETED,
            FileTranscriptionTask.Status.SKIPPED,
        )

    def should_enable_stop_transcription_action(self):
        return self.selected_tasks_have_status(
            [
                FileTranscriptionTask.Status.IN_PROGRESS,
                FileTranscriptionTask.Status.QUEUED,
            ]
        )

    def should_enable_clear_history_action(self):
        return len(self.table_widget.selected_transcriptions()) > 0

    def selected_tasks_have_status(self, statuses: List[FileTranscriptionTask.Status]):
        transcriptions = self.table_widget.selected_transcriptions()
        if len(transcriptions) == 0:
            return False
        return all(
            transcription.status_as_status in statuses
            for transcription in transcriptions
        )

    def on_table_double_clicked(self, index: QModelIndex):
        transcription = self.table_widget.transcription(index)
        if not MainWindow.can_open_transcript(transcription):
            return
        self.open_transcription_viewer(transcription)

    def open_transcription_viewer(
        self, transcription: Transcription, duration_ms: Optional[int] = None,
        *, embedded: bool = True,
    ):
        if embedded:
            self._close_embedded_viewer(switch_to_jobs=False)

        viewer = TranscriptionViewerWidget(
            transcription=transcription,
            transcription_service=self.transcription_service,
            shortcuts=self.shortcuts,
            parent=self.viewer_host if embedded else self,
            flags=Qt.WindowType.Widget if embedded else Qt.WindowType.Window,
            transcriptions_updated_signal=self.transcriptions_updated,
            embedded=embedded,
            duration_ms=duration_ms,
        )
        viewer.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        viewer.viewer_closed.connect(
            lambda tid, mod, v=viewer: self._handle_viewer_closed(v, tid, mod)
        )
        self._open_viewers.append(viewer)
        if not embedded:
            viewer.show()
            return viewer

        viewer.back_requested.connect(self._close_embedded_viewer)
        self.transcription_viewer_widget = viewer

        self.viewer_host_layout.addWidget(viewer)
        viewer.show()
        self.stacked_widget.setCurrentWidget(self.viewer_host)
        self.sidebar.set_active_page("viewer")
        viewer.back_button.setFocus(Qt.FocusReason.OtherFocusReason)
        self.setWindowTitle(f"{DISPLAY_APP_NAME} · {_('View Transcript')}")
        return viewer

    def _handle_viewer_closed(
        self,
        viewer: TranscriptionViewerWidget,
        transcription_id: UUID,
        modified: bool,
    ) -> None:
        if viewer in self._open_viewers:
            self._open_viewers.remove(viewer)
        if self.transcription_viewer_widget is viewer:
            self.transcription_viewer_widget = None
            if not self._quitting and self.stacked_widget.currentWidget() is self.viewer_host:
                self.jobs_page.refresh_filters()
                self.stacked_widget.setCurrentWidget(self.jobs_page)
                self.sidebar.set_active_page("jobs")
                self.setWindowTitle(DISPLAY_APP_NAME)
        self.on_transcription_viewer_closed(transcription_id, modified)

    def on_transcription_viewer_closed(self, transcription_id: UUID, modified: bool):
        """Run the plugins' on_viewer_closed hook for the closed transcript."""
        if not self.plugin_manager.has_enabled_post_hooks():
            return
        transcription = self.transcription_service.get_transcription(transcription_id)
        if transcription is None:
            return

        if self._quitting:
            self.plugin_manager.run_on_viewer_closed(transcription, modified)
            return
        runnable = FnRunnable(
            lambda: self.plugin_manager.run_on_viewer_closed(transcription, modified)
        )
        runnable.signals.finished.connect(
            lambda: self.table_widget.refresh_row(transcription_id)
        )
        QThreadPool.globalInstance().start(runnable)

    def add_task(self, task: FileTranscriptionTask):
        self.transcription_service.create_transcription(task)
        self._user_selected_page = None
        self.table_widget.refresh_all()
        self.jobs_page.refresh_filters()
        self.update_empty_state()
        self.transcriber_worker.add_task(task)

    def on_folder_watch_task_found(self, task: FileTranscriptionTask):
        self.transcription_service.create_transcription(task)
        self.table_widget.refresh_all()
        self.jobs_page.refresh_filters()

    def on_folder_watch_task_settled(self, task: FileTranscriptionTask):
        if self.transcription_service.is_transcription_queued(task.uid):
            self.transcriber_worker.add_task(task)

    def on_folder_watch_task_discarded(self, task: FileTranscriptionTask):
        self.transcription_service.update_transcription_as_canceled(task.uid)
        self._refresh_task_status(task.uid)

    def update_empty_state(self):
        self._refresh_sidebar_processing_notice()
        row_count = (
            self.table_widget.model().rowCount()
            if self.table_widget.model() is not None
            else 0
        )
        self.sidebar.set_jobs_count(row_count)

        if self.stacked_widget.currentWidget() is self.viewer_host:
            return

        if row_count == 0:
            self._user_selected_page = None
            self.stacked_widget.setCurrentWidget(self.empty_state_widget)
            self.sidebar.set_active_page("home")
        elif self._user_selected_page == "home":
            self.stacked_widget.setCurrentWidget(self.empty_state_widget)
            self.sidebar.set_active_page("home")
        else:
            self.stacked_widget.setCurrentWidget(self.jobs_page)
            self.sidebar.set_active_page("jobs")

    def on_transcriptions_updated(self):
        self.table_widget.refresh_all()
        self.jobs_page.refresh_filters()
        self.update_empty_state()

    def on_task_started(self, task: FileTranscriptionTask):
        self.transcription_service.update_transcription_as_started(task.uid)
        self.table_widget.refresh_row(task.uid)
        self.jobs_page.refresh_filters()

    def on_task_progress(self, task: FileTranscriptionTask, progress: float):
        self.transcription_service.update_transcription_progress(task.uid, progress)
        self.table_widget.refresh_row(task.uid, invalidate_duration=False)

    def on_task_download_progress(
        self, task: FileTranscriptionTask, fraction_downloaded: float
    ):
        pass

    def on_task_completed(self, task: FileTranscriptionTask, segments: List[Segment]):
        if self.transcription_service.is_transcription_deleted_or_canceled(task.uid):
            logging.debug(f"Ignoring result of deleted or canceled task {task.uid}")
            self.delete_metadata_if_transcription_deleted(task)
            self.quit_if_all_tasks_done(task)
            return

        try:
            self.save_completed_task(task, segments)
        except Exception as e:
            self.on_task_save_failed(task, str(e))

        self.quit_if_all_tasks_done(task)

    def save_completed_task(self, task: FileTranscriptionTask, segments: List[Segment]):
        if task.status == FileTranscriptionTask.Status.SKIPPED:
            self.transcription_service.update_transcription_as_skipped(task.uid, segments)
            self._refresh_task_status(task.uid)
            return

        if task.source == FileTranscriptionTask.Source.URL_IMPORT and task.file_path:
            audio_path = task.original_file_path or task.file_path
            logging.debug(f"Updating transcription file path: {audio_path}")
            basename = os.path.basename(audio_path)
            name = task.display_name or os.path.splitext(basename)[0]
            self.transcription_service.update_transcription_file_and_name(
                task.uid, audio_path, name
            )

        if task.source == FileTranscriptionTask.Source.FOLDER_WATCH and task.file_path:
            logging.debug(f"Updating transcription file path: {task.file_path}")
            self.transcription_service.update_transcription_file_and_name(
                task.uid, task.file_path
            )

        run_async = (
            self.plugin_manager.has_enabled_post_hooks() and not self.quit_on_complete
        )
        if run_async:
            runnable = FnRunnable(
                lambda: self.plugin_manager.process_completed(task, segments)
            )
            runnable.signals.finished.connect(
                lambda: self._refresh_task_status(task.uid)
            )
            runnable.signals.error.connect(
                lambda e: self.on_task_save_failed(task, e)
            )
            QThreadPool.globalInstance().start(runnable)
        elif self.plugin_manager.has_enabled_post_hooks():
            self.plugin_manager.process_completed(task, segments)
            self._refresh_task_status(task.uid)
        else:
            self.transcription_service.update_transcription_as_completed(
                task.uid, segments
            )
            self._refresh_task_status(task.uid)

    def _refresh_task_status(self, task_id: UUID) -> None:
        self.table_widget.refresh_row(task_id)
        self.jobs_page.refresh_filters()
        self._refresh_sidebar_processing_notice()

    def on_task_save_failed(self, task: FileTranscriptionTask, error: str):
        logging.error(f"Failed to save result of task {task.uid}: {error}")
        if self.transcription_service.is_transcription_deleted_or_canceled(task.uid):
            return
        self.transcription_service.update_transcription_as_failed(task.uid, error)
        self._refresh_task_status(task.uid)

    def quit_if_all_tasks_done(self, task: FileTranscriptionTask):
        if not self.quit_on_complete:
            return
        self.pending_quit_task_uids.discard(task.uid)
        if len(self.pending_quit_task_uids) > 0:
            return
        self.system_tray.quit()

    def delete_metadata_if_transcription_deleted(self, task: FileTranscriptionTask):
        if self.transcription_service.is_transcription_deleted(task.uid):
            self.transcription_service.delete_transcription_metadata(task.uid)

    def on_task_error(self, task: FileTranscriptionTask, error: str):
        if not self.transcription_service.is_transcription_deleted_or_canceled(task.uid):
            self.transcription_service.update_transcription_as_failed(task.uid, error)
            self._refresh_task_status(task.uid)
        else:
            self.delete_metadata_if_transcription_deleted(task)

        self.quit_if_all_tasks_done(task)

    def on_shortcuts_changed(self):
        self.menu_bar.reset_shortcuts()
        self.toolbar.reset_shortcuts()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "dialog_overlay") and self.dialog_overlay.isVisible():
            self.dialog_overlay.follow_parent_geometry()
        self.save_geometry()

    def moveEvent(self, event):
        super().moveEvent(event)
        if hasattr(self, "dialog_overlay") and self.dialog_overlay.isVisible():
            self.dialog_overlay.follow_parent_geometry()

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        self._quitting = True
        self.dialog_overlay.clear()
        self.system_tray.shutdown()
        self.save_geometry()
        self.settings.settings.sync()
        self.sleep_inhibitor.close()

        if self.folder_watcher:
            try:
                self.folder_watcher.task_found.disconnect()
                self.folder_watcher.task_settled.disconnect()
                self.folder_watcher.task_discarded.disconnect()
                if len(self.folder_watcher.directories()) > 0:
                    self.folder_watcher.removePaths(self.folder_watcher.directories())
            except Exception as e:
                logging.warning(f"Error cleaning up folder watcher: {e}")

        try:
            self.transcriber_worker.task_started.disconnect()
            self.transcriber_worker.task_progress.disconnect()
            self.transcriber_worker.task_download_progress.disconnect()
            self.transcriber_worker.task_error.disconnect()
            self.transcriber_worker.task_completed.disconnect()
        except Exception as e:
            logging.warning(f"Error disconnecting signals: {e}")

        self.transcriber_worker.stop()
        self.transcriber_thread.quit()

        if self.transcriber_thread.isRunning():
            if not self.transcriber_thread.wait(10000):
                logging.warning(
                    "Transcriber thread did not finish within 10s timeout, terminating"
                )
                self.transcriber_thread.terminate()
                if not self.transcriber_thread.wait(2000):
                    logging.error("Transcriber thread could not be terminated")

        for viewer in list(self._open_viewers) + self.findChildren(
            TranscriptionViewerWidget
        ):
            if not sip.isdeleted(viewer):
                viewer.close()
                sip.delete(viewer)
        self._open_viewers.clear()
        self.transcription_viewer_widget = None

        try:
            from buzz.widgets.application import Application

            app = Application.instance()
            if app and hasattr(app, "close_database"):
                app.close_database()
        except Exception as e:
            logging.warning(f"Error closing database: {e}")

        logging.debug("MainWindow closeEvent completed")
        super().closeEvent(event)

    def save_geometry(self):
        self.settings.begin_group(Settings.Key.MAIN_WINDOW)
        self.settings.settings.setValue("geometry", self.saveGeometry())
        self.settings.end_group()

    def load_geometry(self):
        self.settings.begin_group(Settings.Key.MAIN_WINDOW)
        geometry = self.settings.settings.value("geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)
        else:
            self.setBaseSize(1280, 800)
            self.resize(1280, 800)
        self.settings.end_group()

    def _init_update_checker(self):
        self.update_checker = UpdateChecker(settings=self.settings, parent=self)
        self.update_checker.update_available.connect(self._on_update_available)
        if os.getenv("BUZZ_DISABLE_UPDATE_CHECK"):
            logging.debug(
                "Startup update check disabled via BUZZ_DISABLE_UPDATE_CHECK"
            )
            return
        self.update_checker.check_for_updates()

    def _on_update_available(self, update_info: UpdateInfo):
        self._update_info = update_info
        self.toolbar.set_update_available(True)
        self.sidebar.update_action.setVisible(True)

    def _maybe_show_cuda_prompt(self):
        from buzz import cuda_manager

        is_nvidia_gpu_present = cuda_manager.is_nvidia_gpu_present()
        logging.debug(f"Nvidia GPU detected: {is_nvidia_gpu_present}")

        if not is_nvidia_gpu_present:
            return
        if not cuda_manager.should_offer_cuda_prompt():
            return
        if self.settings.value(Settings.Key.CUDA_PROMPT_SHOWN, False):
            return
        if cuda_manager.is_cuda_torch_installed():
            logging.debug("CUDA torch already available; not offering the install")
            return
        self.settings.set_value(Settings.Key.CUDA_PROMPT_SHOWN, True)

        from PyQt6.QtCore import QTimer
        from buzz.widgets.cuda_installer_widget import CudaInstallerDialog

        def _show():
            dialog = CudaInstallerDialog(self)
            dialog.show()
            dialog.raise_()
            dialog.activateWindow()

        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(_show)
        timer.start(500)

    def on_update_action_triggered(self):
        if self._update_info is None:
            return
        dialog = UpdateDialog(update_info=self._update_info, parent=self)
        dialog.exec()
