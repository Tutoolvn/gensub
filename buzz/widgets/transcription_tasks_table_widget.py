import enum
import os
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional, List
from uuid import UUID

from PyQt6 import QtGui
from PyQt6.QtCore import QEvent, QSignalBlocker, QTimer, Qt
from PyQt6.QtCore import pyqtSignal, QModelIndex
from PyQt6.QtSql import QSqlTableModel, QSqlRecord
from PyQt6.QtGui import QFontMetrics, QKeySequence
from PyQt6.QtWidgets import (
    QApplication,
    QWidget,
    QMenu,
    QHeaderView,
    QTableView,
    QAbstractItemView,
    QStyledItemDelegate,
)

from buzz import metadata_cache
from buzz.db.entity.transcription import Transcription
from buzz.locale import _
from buzz.settings.settings import Settings
from buzz.transcriber.transcriber import FileTranscriptionTask, Task, TASK_LABEL_TRANSLATIONS
from buzz.widgets.record_delegate import RecordDelegate
from buzz.widgets.transcription_record import TranscriptionRecord


class Column(enum.Enum):
    ID = 0
    ERROR_MESSAGE = 1
    EXPORT_FORMATS = 2
    FILE = 3
    OUTPUT_FOLDER = 4
    PROGRESS = 5
    LANGUAGE = 6
    MODEL_TYPE = 7
    SOURCE = 8
    STATUS = 9
    TASK = 10
    TIME_ENDED = 11
    TIME_QUEUED = 12
    TIME_STARTED = 13
    URL = 14
    WHISPER_MODEL_SIZE = 15
    HUGGING_FACE_MODEL_ID = 16
    WORD_LEVEL_TIMINGS = 17
    EXTRACT_SPEECH = 18
    NAME = 19
    NOTES = 20


@dataclass
class ColDef:
    id: str
    header: str
    column: Column
    width: Optional[int] = None
    delegate: Optional[QStyledItemDelegate] = None
    hidden_toggleable: bool = True


def format_record_status_text(record: QSqlRecord) -> str:
    try:
        status = FileTranscriptionTask.Status(record.value("status"))
    except ValueError:
        return ""
    match status:
        case FileTranscriptionTask.Status.IN_PROGRESS:
            in_progress_label = _("In Progress")
            progress = record.value("progress")
            started_at = record.value("time_started")
            if started_at and progress and progress > 0 and progress < 1:
                try:
                    started_dt = datetime.fromisoformat(started_at)
                    elapsed = datetime.now() - started_dt
                    elapsed_s = elapsed.total_seconds()
                    if elapsed_s > 2:
                        remaining_s = (1 - progress) * elapsed_s / progress
                        eta_str = TranscriptionTasksTableWidget.format_timedelta(
                            timedelta(seconds=remaining_s)
                        )
                        eta_label = _("ETA")
                        return f"{in_progress_label} ({progress:.0%}) — {eta_label}: {eta_str}"
                except (ValueError, OSError):
                    pass
            return f"{in_progress_label} ({progress:.0%})"
        case FileTranscriptionTask.Status.COMPLETED:
            status = _("Completed")
            started_at = record.value("time_started")
            completed_at = record.value("time_ended")
            if started_at and completed_at:
                status += f" ({TranscriptionTasksTableWidget.format_timedelta(datetime.fromisoformat(completed_at) - datetime.fromisoformat(started_at))})"
            return status
        case FileTranscriptionTask.Status.FAILED:
            failed_label = _("Failed")
            return f'{failed_label} ({record.value("error_message")})'
        case FileTranscriptionTask.Status.CANCELED:
            return _("Canceled")
        case FileTranscriptionTask.Status.QUEUED:
            return _("Queued")
        case FileTranscriptionTask.Status.SKIPPED:
            return _("Skipped")


task_labels_by_value = {task.value: label for task, label in TASK_LABEL_TRANSLATIONS.items()}

column_definitions = [
    ColDef(
        id="file_name",
        header=_("File Name / URL"),
        column=Column.FILE,
        width=280,
        delegate=RecordDelegate(
            text_getter=lambda record: record.value("name") or (
                os.path.basename(record.value("file")) if record.value("file")
                else record.value("url") or ""
            )
        ),
        hidden_toggleable=False,
    ),
    ColDef(
        id="model",
        header=_("Model"),
        column=Column.MODEL_TYPE,
        width=280,
        delegate=RecordDelegate(
            text_getter=lambda record: str(TranscriptionRecord.model(record))
            if record.value("model_type") else ""
        ),
    ),
    ColDef(
        id="task",
        header=_("Task"),
        column=Column.TASK,
        width=170,
        delegate=RecordDelegate(
            text_getter=lambda record: task_labels_by_value.get(record.value("task"), "")
        ),
    ),
    ColDef(
        id="status",
        header=_("Status"),
        column=Column.STATUS,
        width=280,
        delegate=RecordDelegate(text_getter=format_record_status_text),
        hidden_toggleable=True,
    ),

    ColDef(
        id="date_completed",
        header=_("Date Completed"),
        column=Column.TIME_ENDED,
        width=200,
        delegate=RecordDelegate(
            text_getter=lambda record: datetime.fromisoformat(
                record.value("time_ended")
            ).strftime("%Y-%m-%d %H:%M:%S")
            if record.value("time_ended")
            else ""
        ),
    ),    ColDef(
        id="date_added",
        header=_("Date Added"),
        column=Column.TIME_QUEUED,
        width=180,
        delegate=RecordDelegate(
            text_getter=lambda record: datetime.fromisoformat(
                record.value("time_queued")
            ).strftime("%Y-%m-%d %H:%M:%S") if record.value("time_queued") else ""
        ),
    ),
    ColDef(
        id="notes",
        header=_("Notes"),
        column=Column.NOTES,
        width=250,
        delegate=RecordDelegate(
            text_getter=lambda record: record.value("notes") or ""
        ),
        hidden_toggleable=True,
    ),
]

class TranscriptionTasksTableHeaderView(QHeaderView):
    def __init__(self, orientation, parent=None):
        super().__init__(orientation, parent)

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        
        # Add reset column order option
        menu.addAction(_("Reset Column Order")).triggered.connect(self.parent().reset_column_order)
        menu.addSeparator()
        
        # Add column visibility toggles
        for definition in column_definitions:
            if definition.hidden_toggleable:
                action = menu.addAction(definition.header)
                action.setCheckable(True)
                action.setChecked(not self.parent().isColumnHidden(definition.column.value))
                action.toggled.connect(
                    lambda checked, column_index=definition.column.value: self.on_column_checked(
                        column_index, checked
                    )
                )
        menu.exec(event.globalPos())

    def on_column_checked(self, column_index: int, checked: bool):
        table = self.parent()
        table.setColumnHidden(column_index, not checked)
        table.save_column_order()
        table.save_column_visibility()
        table.reload_column_order_from_settings()

class TranscriptionTasksTableWidget(QTableView):
    return_clicked = pyqtSignal()
    delete_requested = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.transcription_service = None
        self._saved_column_widths = {}
        self._fitting_columns = False

        self.setHorizontalHeader(TranscriptionTasksTableHeaderView(Qt.Orientation.Horizontal, self))

        self._model = QSqlTableModel()
        self._model.setTable("transcription")
        self._model.setEditStrategy(QSqlTableModel.EditStrategy.OnManualSubmit)
        self._model.setSort(Column.TIME_QUEUED.value, Qt.SortOrder.DescendingOrder)

        self.setModel(self._model)

        for i in range(self.model().columnCount()):
            self.hideColumn(i)

        self.settings = Settings()

        # Set up column headers and delegates
        for definition in column_definitions:
            self.model().setHeaderData(
                definition.column.value,
                Qt.Orientation.Horizontal,
                definition.header,
            )
            if definition.delegate is not None:
                self.setItemDelegateForColumn(
                    definition.column.value, definition.delegate
                )

        # Load column visibility
        self.load_column_visibility()

        self.model().select()
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.verticalHeader().hide()
        self.setAlternatingRowColors(True)
        self.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.verticalHeader().setResizeContentsPrecision(100)
        
        # Enable column sorting and moving
        self.setSortingEnabled(True)
        self.horizontalHeader().setSectionsMovable(True)
        self.horizontalHeader().setSectionsClickable(True)
        self.horizontalHeader().setSortIndicatorShown(True)

        # Connect signals for column resize and move
        self.horizontalHeader().sectionResized.connect(self.on_column_resized)
        self.horizontalHeader().sectionMoved.connect(self.on_column_moved)
        self.horizontalHeader().sortIndicatorChanged.connect(self.on_sort_indicator_changed)

        self.reload_column_order_from_settings()
        self.load_sort_state()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_column_widths()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange:
            # The header may still be inheriting the new font during this event.
            QTimer.singleShot(0, self.fit_column_widths)

    def fit_column_widths(self):
        if self._fitting_columns:
            return

        header = self.horizontalHeader()
        metrics = QFontMetrics(self.font())
        header_metrics = header.fontMetrics()
        date_sample = "2000-01-01 00:00:00"
        cell_samples = {
            Column.TASK: max(TASK_LABEL_TRANSLATIONS.values(), key=metrics.horizontalAdvance),
            Column.STATUS: f'{_("Completed")} ({self.format_timedelta(timedelta(minutes=59, seconds=59))})',
            Column.TIME_ENDED: date_sample,
            Column.TIME_QUEUED: date_sample,
        }
        minimums = {}
        widths = {}
        flexible = []
        for definition in column_definitions:
            index = definition.column.value
            if self.isColumnHidden(index):
                continue
            if definition.id in self._saved_column_widths:
                widths[index] = self._saved_column_widths[definition.id]
                minimums[index] = widths[index]
                continue
            sample = cell_samples.get(definition.column)
            # Keep room for header padding and a sort indicator on any column.
            minimums[index] = header_metrics.horizontalAdvance(definition.header) + 24
            if definition.column == Column.NOTES:
                # Notes should have room for a short line even in a narrow window.
                minimums[index] = max(minimums[index], metrics.horizontalAdvance("M" * 9))
            if sample is None:
                flexible.append(definition)
                widths[index] = minimums[index]
            else:
                widest_word = max(map(metrics.horizontalAdvance, sample.split()))
                minimums[index] = max(minimums[index], widest_word + 12)
                widths[index] = max(minimums[index], metrics.horizontalAdvance(sample) + 16)

        preferred_total = sum(widths.values())
        available = self.viewport().width()
        if available < preferred_total:
            # Let cell text wrap as space runs out, while keeping headers legible.
            minimum_total = sum(minimums.values())
            extra = max(0, available - minimum_total)
            for index, minimum in minimums.items():
                expansion = widths[index] - minimum
                widths[index] = minimum + extra * expansion // max(1, preferred_total - minimum_total)
        else:
            total_weight = sum(definition.width for definition in flexible)
            for definition in flexible:
                share = (available - preferred_total) * definition.width // total_weight
                widths[definition.column.value] += share

        self._fitting_columns = True
        try:
            for index, width in widths.items():
                self.setColumnWidth(index, width)
        finally:
            self._fitting_columns = False

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        
        # Add transcription actions if a row is selected
        selected_rows = self.selectionModel().selectedRows()
        if selected_rows:
            # Add restart/continue action if any selected task failed, was canceled or skipped
            if any(
                self.transcription(row).status in ["failed", "canceled", "skipped"]
                for row in selected_rows
            ):
                restart_action = menu.addAction(_("Restart Transcription"))
                restart_action.triggered.connect(self.on_restart_transcription_action)
                menu.addSeparator()
            
            rename_action = menu.addAction(_("Rename"))
            rename_action.triggered.connect(self.on_rename_action)
            
            notes_action = menu.addAction(_("Add/Edit Notes"))
            notes_action.triggered.connect(self.on_notes_action)
        
        menu.exec(event.globalPos())

    def save_column_visibility(self):
        self.settings.begin_group(
            Settings.Key.TRANSCRIPTION_TASKS_TABLE_COLUMN_VISIBILITY
        )
        for definition in column_definitions:
            self.settings.settings.setValue(
                definition.id, not self.isColumnHidden(definition.column.value)
            )
        self.settings.end_group()

    def on_column_resized(self, logical_index: int, old_size: int, new_size: int):
        """Handle column resize events"""
        if not self._fitting_columns and old_size > 0 and new_size > 0:
            self.save_column_widths(logical_index)

    def on_column_moved(self, logical_index: int, old_visual_index: int, new_visual_index: int):
        """Handle column move events"""
        self.save_column_order()
        # Refresh visibility after column move to ensure it's maintained
        self.load_column_visibility()

    def on_sort_indicator_changed(self, logical_index: int, order: Qt.SortOrder):
        """Handle sort indicator change events"""
        self.save_sort_state()

    def on_double_click(self, index: QModelIndex):
        """Handle double-click events - trigger notes edit for notes column"""
        if index.column() == Column.NOTES.value:
            self.on_notes_action()

    def save_column_widths(self, column_index=None):
        """Save current column widths to settings"""
        self.settings.begin_group(Settings.Key.TRANSCRIPTION_TASKS_TABLE_COLUMN_WIDTHS)
        for definition in column_definitions:
            index = definition.column.value
            if column_index is not None and index != column_index:
                continue
            if not self.isColumnHidden(index):
                width = self.columnWidth(index)
                if width > 0:
                    self._saved_column_widths[definition.id] = width
                    self.settings.settings.setValue(definition.id, width)
        self.settings.end_group()

    def save_column_order(self):
        """Save current column order to settings"""
        self.settings.begin_group(Settings.Key.TRANSCRIPTION_TASKS_TABLE_COLUMN_ORDER)
        header = self.horizontalHeader()
        for visual_index in range(header.count()):
            logical_index = header.logicalIndex(visual_index)
            # Find the column definition for this logical index
            for definition in column_definitions:
                if definition.column.value == logical_index:
                    self.settings.settings.setValue(definition.id, visual_index)
                    break
        self.settings.end_group()

    def load_column_widths(self):
        """Load saved column widths from settings"""
        self._saved_column_widths.clear()
        self.settings.begin_group(Settings.Key.TRANSCRIPTION_TASKS_TABLE_COLUMN_WIDTHS)
        for definition in column_definitions:
            width = self.settings.settings.value(definition.id)
            if width is not None:
                try:
                    self._saved_column_widths[definition.id] = int(width)
                except (TypeError, ValueError):
                    pass
        self.settings.end_group()
        self.fit_column_widths()

    def save_sort_state(self):
        """Save current sort state to settings"""
        self.settings.begin_group(Settings.Key.TRANSCRIPTION_TASKS_TABLE_SORT_STATE)
        header = self.horizontalHeader()
        self.settings.settings.setValue("column", header.sortIndicatorSection())
        self.settings.settings.setValue("order", header.sortIndicatorOrder().value)
        self.settings.end_group()

    def load_sort_state(self):
        """Load saved sort state from settings"""
        self.settings.begin_group(Settings.Key.TRANSCRIPTION_TASKS_TABLE_SORT_STATE)
        column = self.settings.settings.value("column")
        order = self.settings.settings.value("order")
        self.settings.end_group()

        if column is not None and order is not None:
            sort_order = Qt.SortOrder(int(order))
            self.sortByColumn(int(column), sort_order)

    def load_column_visibility(self):
        """Load saved column visibility from settings"""
        self.settings.begin_group(Settings.Key.TRANSCRIPTION_TASKS_TABLE_COLUMN_VISIBILITY)
        for definition in column_definitions:
            visible = True
            if definition.hidden_toggleable:
                value = self.settings.settings.value(definition.id, "true")
                visible = str(value).lower() in {"true", "1", "yes"}
            
            self.setColumnHidden(definition.column.value, not visible)
        self.settings.end_group()
        
        # Force a refresh of the table layout
        self.horizontalHeader().update()
        self.viewport().update()
        self.updateGeometry()

    def load_column_order(self):
        """Load saved column order from settings"""
        self.settings.begin_group(Settings.Key.TRANSCRIPTION_TASKS_TABLE_COLUMN_ORDER)
        
        # Create a mapping of column IDs to their saved visual positions
        column_positions = {}
        for definition in column_definitions:
            saved_position = self.settings.settings.value(definition.id)
            if saved_position is not None:
                column_positions[definition.column.value] = int(saved_position)
        
        self.settings.end_group()
        
        if not column_positions:
            column_positions = {
                definition.column.value: position
                for position, definition in enumerate(column_definitions)
            }

        header = self.horizontalHeader()
        with QSignalBlocker(header):
            for logical_index, visual_position in sorted(column_positions.items(), key=lambda item: item[1]):
                if 0 <= visual_position < header.count():
                    header.moveSection(header.visualIndex(logical_index), visual_position)
    
    def reset_column_order(self):
        """Reset column order to default"""

        # Reset sort to default (TIME_QUEUED descending)
        self.sortByColumn(Column.TIME_QUEUED.value, Qt.SortOrder.DescendingOrder)

        # Clear saved settings
        self.settings.begin_group(Settings.Key.TRANSCRIPTION_TASKS_TABLE_COLUMN_ORDER)
        self.settings.settings.remove("")
        self.settings.end_group()

        self.settings.begin_group(Settings.Key.TRANSCRIPTION_TASKS_TABLE_COLUMN_WIDTHS)
        self.settings.settings.remove("")
        self.settings.end_group()

        self.settings.begin_group(Settings.Key.TRANSCRIPTION_TASKS_TABLE_COLUMN_VISIBILITY)
        self.settings.settings.remove("")
        self.settings.end_group()

        self.settings.begin_group(Settings.Key.TRANSCRIPTION_TASKS_TABLE_SORT_STATE)
        self.settings.settings.remove("")
        self.settings.end_group()

        self.reload_column_order_from_settings()
        self.save_sort_state()

        # Force a refresh of the table layout
        self.horizontalHeader().update()
        self.viewport().update()
        self.updateGeometry()

    def reload_column_order_from_settings(self):
        """Reload column order, width, and visibility from settings"""
        self.load_column_order()
        self.load_column_visibility()
        self.load_column_widths()

    def copy_selected_fields(self):
        selected_text = ""
        for row in self.selectionModel().selectedRows():
            row_index = row.row()
            file_name = self.model().data(self.model().index(row_index, Column.FILE.value))
            url = self.model().data(self.model().index(row_index, Column.URL.value))

            selected_text += f"{file_name}{url}\n"

        selected_text = selected_text.rstrip("\n")
        QApplication.clipboard().setText(selected_text)

    def mouseDoubleClickEvent(self, event: QtGui.QMouseEvent) -> None:
        """Override double-click to prevent default behavior when clicking on notes column"""
        index = self.indexAt(event.pos())
        if index.isValid() and index.column() == Column.NOTES.value:
            # Handle our custom double-click action without triggering default behavior
            self.on_double_click(index)
            event.accept()
        else:
            # For other columns, use default behavior
            super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event: QtGui.QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Return:
            self.return_clicked.emit()

        if event.key() == Qt.Key.Key_Delete:
            if self.selectionModel().selectedRows():
                self.delete_requested.emit()
            return

        if event.matches(QKeySequence.StandardKey.Copy):
            self.copy_selected_fields()
            return

        super().keyPressEvent(event)

    def selected_transcriptions(self) -> List[Transcription]:
        selected = self.selectionModel().selectedRows()
        return [self.transcription(row) for row in selected]

    def delete_transcriptions(self, ids: List[UUID]):
        remaining_ids = {str(id) for id in ids}
        removed_ids = []
        model = self.model()
        row = 0
        while remaining_ids:
            if row == model.rowCount():
                # The model loads rows lazily, so a row may not be fetched yet
                if not model.canFetchMore():
                    break
                model.fetchMore()
                continue
            row_id = model.record(row).value("id")
            if row_id in remaining_ids:
                remaining_ids.discard(row_id)
                removed_ids.append(row_id)
                # Removed rows stay in the model until submitAll()
                model.removeRow(row)
            row += 1
        if model.submitAll():
            for id in removed_ids:
                metadata_cache.delete_metadata(id)

    def transcription(self, index: QModelIndex) -> Transcription:
        return Transcription.from_record(self.model().record(index.row()))

    def refresh_all(self):
        self.model().select()

    def refresh_row(self, id: UUID):
        for i in range(self.model().rowCount()):
            record = self.model().record(i)
            if record.value("id") == str(id):
                self.model().selectRow(i)
                return

    @staticmethod
    def format_timedelta(delta: timedelta):
        minutes, seconds = divmod(max(0, int(delta.total_seconds())), 60)
        hours, minutes = divmod(minutes, 60)
        if hours:
            return _("{hours} hr {minutes} min {seconds} sec").format(
                hours=hours, minutes=minutes, seconds=seconds
            )
        if minutes:
            return _("{minutes} min {seconds} sec").format(minutes=minutes, seconds=seconds)
        return _("{seconds} sec").format(seconds=seconds)

    def on_rename_action(self):
        selected_rows = self.selectionModel().selectedRows()
        if not selected_rows:
            return
        
        # Get the first selected transcription
        transcription = self.transcription(selected_rows[0])
        
        # Get current name or fallback to file name
        current_name = transcription.name or (
            transcription.url if transcription.url 
            else os.path.basename(transcription.file) if transcription.file 
            else ""
        )
        
        # Show input dialog
        from PyQt6.QtWidgets import QInputDialog
        new_name, ok = QInputDialog.getText(
            self, 
            _("Rename Transcription"), 
            _("Enter new name:"), 
            text=current_name
        )
        
        if ok and new_name.strip():
            # Update the transcription name
            from uuid import UUID
            self.transcription_service.update_transcription_name(
                UUID(transcription.id), 
                new_name.strip()
            )
            self.refresh_all()

    def on_notes_action(self):
        selected_rows = self.selectionModel().selectedRows()
        if not selected_rows:
            return
        
        # Get the first selected transcription
        transcription = self.transcription(selected_rows[0])
        
        # Show input dialog for notes
        from PyQt6.QtWidgets import QInputDialog
        current_notes = transcription.notes or ""
        new_notes, ok = QInputDialog.getMultiLineText(
            self, 
            _("Notes"),
            _("Enter some relevant notes for this transcription:"),
            text=current_notes
        )
        
        if ok:
            # Update the transcription notes
            from uuid import UUID
            self.transcription_service.update_transcription_notes(
                UUID(transcription.id), 
                new_notes
            )
            self.refresh_all()

    def on_restart_transcription_action(self):
        """Restart the selected failed, canceled or skipped transcriptions"""
        selected = self.selected_transcriptions()
        if not selected:
            return

        # Rows that can't be restarted are left as they are
        restartable = [
            transcription
            for transcription in selected
            if transcription.status in ["failed", "canceled", "skipped"]
        ]
        if not restartable:
            from PyQt6.QtWidgets import QMessageBox
            QMessageBox.information(
                self,
                _("Cannot Restart"),
                _("Only failed, canceled, or skipped transcriptions can be restarted.")
            )
            return

        for transcription in restartable:
            try:
                self.transcription_service.reset_transcription_for_restart(UUID(transcription.id))
                self._restart_transcription_task(transcription)
            except Exception as e:
                from PyQt6.QtWidgets import QMessageBox
                QMessageBox.warning(
                    self,
                    _("Error"),
                    _("Failed to restart transcription: {}").format(str(e))
                )
        self.refresh_all()
    
    def _restart_transcription_task(self, transcription):
        """Create a new FileTranscriptionTask and add it to the queue worker"""
        from buzz.transcriber.transcriber import (
            FileTranscriptionTask, 
            TranscriptionOptions, 
            FileTranscriptionOptions,
            Task
        )
        from buzz.model_loader import TranscriptionModel, ModelType
        from buzz.transcriber.transcriber import OutputFormat
        
        # Recreate the transcription options from the database record
        from buzz.model_loader import WhisperModelSize
        
        # Convert string whisper_model_size to enum if it exists
        whisper_model_size = None
        if transcription.whisper_model_size:
            try:
                whisper_model_size = WhisperModelSize(transcription.whisper_model_size)
            except ValueError:
                # If the stored value is invalid, use a default
                whisper_model_size = WhisperModelSize.TINY
        
        transcription_options = TranscriptionOptions(
            language=transcription.language if transcription.language else None,
            task=Task(transcription.task) if transcription.task else Task.TRANSCRIBE,
            model=TranscriptionModel(
                model_type=ModelType(transcription.model_type) if transcription.model_type else ModelType.WHISPER,
                whisper_model_size=whisper_model_size,
                hugging_face_model_id=transcription.hugging_face_model_id
            ),
            # SQLite returns these BOOLEAN columns as 1 or 0
            word_level_timings=transcription.word_level_timings == 1,
            extract_speech=transcription.extract_speech == 1,
            use_default_model=bool(transcription.use_default_model),
            use_default_language=bool(transcription.use_default_language),
            initial_prompt="",  # Not stored in database, use default
            openai_access_token="",  # Not stored in database, use default
            enable_llm_translation=False,  # Not stored in database, use default
            llm_prompt="",  # Not stored in database, use default
            llm_model=""  # Not stored in database, use default
        )
        
        # Recreate the file transcription options
        output_formats = set()
        if transcription.export_formats:
            for format_str in transcription.export_formats.split(','):
                try:
                    output_formats.add(OutputFormat(format_str.strip()))
                except ValueError:
                    pass  # Skip invalid formats
        
        file_transcription_options = FileTranscriptionOptions(
            url=transcription.url if transcription.url else None,
            output_formats=output_formats
        )
        
        # Get the model path from the transcription options
        model_path = transcription_options.model.get_local_model_path()
        if model_path is None:
            # If model is not available locally, we need to download it
            from buzz.model_loader import ModelDownloader
            ModelDownloader(model=transcription_options.model).run()
            model_path = transcription_options.model.get_local_model_path()
        
        if model_path is None:
            from PyQt6.QtWidgets import QMessageBox
            QMessageBox.warning(
                self, 
                _("Error"), 
                _("Could not restart transcription: model not available and could not be downloaded.")
            )
            return
        
        # Create the new task
        task = FileTranscriptionTask(
            transcription_options=transcription_options,
            file_transcription_options=file_transcription_options,
            model_path=model_path,
            file_path=transcription.file if transcription.file else None,
            url=transcription.url if transcription.url else None,
            output_directory=transcription.output_folder if transcription.output_folder else None,
            source=FileTranscriptionTask.Source(transcription.source) if transcription.source else FileTranscriptionTask.Source.FILE_IMPORT,
            uid=UUID(transcription.id)
        )
        
        # Add the task to the queue worker
        # We need to access the main window's transcriber worker
        # This is a bit of a hack, but it's the cleanest way given the current architecture
        main_window = self.parent()
        while main_window and not hasattr(main_window, 'transcriber_worker'):
            main_window = main_window.parent()
        
        if main_window and hasattr(main_window, 'transcriber_worker'):
            main_window.transcriber_worker.add_task(task)
        else:
            # Fallback: show error if we can't find the transcriber worker
            from PyQt6.QtWidgets import QMessageBox
            QMessageBox.warning(
                self, 
                _("Error"), 
                _("Could not restart transcription: transcriber worker not found.")
            )
