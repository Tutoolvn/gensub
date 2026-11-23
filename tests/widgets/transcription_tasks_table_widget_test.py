from datetime import timedelta
from threading import Event, get_ident
from typing import List
from unittest.mock import Mock, patch, MagicMock
from uuid import UUID, uuid4

import pytest
from PyQt6.QtCore import Qt, QEvent
from PyQt6.QtGui import QFont, QKeyEvent
from PyQt6.QtSql import QSqlDatabase, QSqlQuery, QSqlRecord, QSqlTableModel
from PyQt6.QtWidgets import QApplication, QMenu

from buzz import metadata_cache
from buzz.db.db import _setup_db
from buzz.locale import _
from buzz.widgets.jobs_page_widget import JobsPageWidget
from buzz.widgets.transcription_tasks_table_widget import (
    TranscriptionTasksTableWidget,
    TranscriptionTasksTableHeaderView,
    MediaDurationProbe,
    format_record_status_text,
    Column,
    column_definitions,
)
from buzz.transcriber.transcriber import Task


@pytest.fixture(autouse=True)
def mock_dependencies(monkeypatch):
    monkeypatch.setattr(
        "buzz.widgets.transcription_record.TranscriptionRecord.model",
        lambda record: "MockedModel",
    )

    mock_settings = Mock()
    settings_store = {}
    current_group = [""]

    def begin_group(group):
        current_group[0] = group + "/"

    def end_group():
        current_group[0] = ""

    def set_value(k, v):
        settings_store[current_group[0] + k] = v

    def get_value(k, default=None):
        return settings_store.get(current_group[0] + k, default)

    def remove(key):
        prefix = current_group[0] + key
        for stored_key in list(settings_store):
            if stored_key.startswith(prefix):
                del settings_store[stored_key]

    mock_settings.settings = Mock()
    mock_settings.settings.setValue.side_effect = set_value
    mock_settings.settings.value.side_effect = get_value
    mock_settings.settings.remove.side_effect = remove
    mock_settings.begin_group.side_effect = begin_group
    mock_settings.end_group.side_effect = end_group
    mock_settings.Key = Mock(
        TRANSCRIPTION_TASKS_TABLE_COLUMN_VISIBILITY="visibility",
        TRANSCRIPTION_TASKS_TABLE_COLUMN_ORDER="order",
        TRANSCRIPTION_TASKS_TABLE_COLUMN_WIDTHS="widths",
        TRANSCRIPTION_TASKS_TABLE_SORT_STATE="sort-state",
    )
    monkeypatch.setattr(
        "buzz.widgets.transcription_tasks_table_widget.Settings",
        Mock(return_value=mock_settings, Key=mock_settings.Key),
    )


@pytest.fixture
def db(tmp_path):
    db = _setup_db(str(tmp_path / "transcriptions.sqlite"))
    query = QSqlQuery(db)
    query.exec(
        "INSERT INTO transcription (id, file, url, status, time_queued, task, model_type, name, notes) VALUES "
        "('1', '/a/b/c.mp3', '', 'queued', '2023-01-01T00:00:00', 'transcribe', 'Whisper', 'Test Audio File', 'This is a test transcription'),"
        "('2', '', 'http://example.com/d.wav', 'queued', '2023-01-02T00:00:00', 'transcribe', 'Whisper', 'URL Audio', 'URL-based transcription')"
    )
    yield db
    db.close()
    for conn_name in QSqlDatabase.connectionNames():
        QSqlDatabase.removeDatabase(conn_name)


def mock_record(values):
    record = MagicMock(spec=QSqlRecord)
    record.value.side_effect = lambda key: values.get(key)
    return record


@pytest.mark.parametrize(
    "delta, expected", [
        (timedelta(seconds=5), _("{seconds} sec").format(seconds=5)),
        (timedelta(seconds=65), _("{minutes} min {seconds} sec").format(minutes=1, seconds=5)),
        (timedelta(days=1), _("{hours} hr {minutes} min {seconds} sec").format(hours=24, minutes=0, seconds=0)),
    ]
)
def test_format_timedelta(delta, expected):
    assert TranscriptionTasksTableWidget.format_timedelta(delta) == expected


def test_format_record_status_text_logic():
    assert (
        format_record_status_text(mock_record({"status": "in_progress", "progress": 0.5}))
        == f'{_("In Progress")} (50%)'
    )
    assert (
        format_record_status_text(
            mock_record(
                {
                    "status": "completed",
                    "time_started": "2023-01-01T10:00:00",
                    "time_ended": "2023-01-01T10:05:30",
                }
            )
        )
        == f'{_("Completed")} ({_("{minutes} min {seconds} sec").format(minutes=5, seconds=30)})'
    )


def test_column_delegates_text_getters():
    delegates = {definition.column: definition.delegate for definition in column_definitions}
    assert delegates[Column.MODEL_TYPE].callback(mock_record({"model_type": "Whisper"})) == "MockedModel"
    assert delegates[Column.TASK].callback(mock_record({"task": Task.TRANSLATE.value})) == _("Translate to English")


@pytest.fixture
def widget(qtbot, db):
    w = TranscriptionTasksTableWidget()
    qtbot.addWidget(w)
    w.model().select()
    assert w.model().rowCount() == 2
    return w


def test_jobs_filter_fetches_renamed_files_from_later_sqlite_pages(widget, db, qtbot):
    query = QSqlQuery(db)
    assert query.exec(
        "WITH RECURSIVE history(n) AS (VALUES(1) UNION ALL SELECT n + 1 FROM history WHERE n < 600) "
        "INSERT INTO transcription (id, file, status, time_queued, task, model_type, name) "
        "SELECT printf('old-%d', n), '/archive/original-' || n || '.wav', 'completed', "
        "datetime('2000-01-02', printf('-%d seconds', n)), "
        "'transcribe', 'Whisper', printf('Renamed %d', n) FROM history"
    ), query.lastError().text()
    model = widget.model()
    model.select()
    assert model.canFetchMore()
    assert model.rowCount() < 602
    assert all(model.record(row).value("id") != "old-600" for row in range(model.rowCount()))

    page = JobsPageWidget(widget)
    qtbot.addWidget(page)
    assert model.rowCount() == 602
    assert page.filter_buttons["done"]._count == 600
    target_row = next(
        row for row in range(model.rowCount()) if model.record(row).value("id") == "old-600"
    )
    page.set_filter("done")
    for title in ("original-600.wav", "renamed 600"):
        page.search_box.setText(title)
        assert not widget.isRowHidden(target_row)
        assert sum(not widget.isRowHidden(row) for row in range(model.rowCount())) == 1


def test_duration_cell_waits_for_probe_off_the_gui_thread(widget, qtbot, monkeypatch):
    started, release = Event(), Event()
    worker_threads = []

    def probe(file_path):
        assert file_path == "/a/b/c.mp3"
        worker_threads.append(get_ident())
        started.set()
        release.wait(2)
        return 90_000

    monkeypatch.setattr("buzz.widgets.transcription_tasks_table_widget.probe_media_duration_ms", probe)
    model = widget.model()
    row = next(row for row in range(model.rowCount()) if model.record(row).value("id") == "1")
    cell = model.index(row, Column.TIME_STARTED.value)
    try:
        assert widget.duration_text_for_cell(cell) == "—"
        qtbot.waitUntil(started.is_set)
        assert worker_threads[0] != get_ident()
        assert widget.duration_text_for_cell(cell) == "—"
    finally:
        release.set()
    with patch.object(widget, "update", wraps=widget.update) as update:
        qtbot.waitUntil(lambda: widget.duration_text_for_cell(cell) == "01:30")
        update.assert_called_once_with(cell)
    assert len(worker_threads) == 1


def test_duration_cell_reads_segment_end_time_off_the_gui_thread(widget, db, qtbot, monkeypatch):
    query = QSqlQuery(db)
    assert query.exec(
        "INSERT INTO transcription_segment (transcription_id, start_time, end_time, text) "
        "VALUES ('1', 0, 126000, 'First'), ('1', 0, 35000, 'Second'), ('2', 0, 490000, 'Other')"
    ), query.lastError().text()
    started, release = Event(), Event()
    worker_threads = []
    read_duration = MediaDurationProbe._duration_from_segments

    def read(probe):
        worker_threads.append(get_ident())
        started.set()
        release.wait(2)
        return read_duration(probe)

    monkeypatch.setattr(MediaDurationProbe, "_duration_from_segments", read)
    model = widget.model()
    row = next(row for row in range(model.rowCount()) if model.record(row).value("id") == "1")
    cell = model.index(row, Column.TIME_STARTED.value)
    try:
        assert widget.duration_text_for_cell(cell) == "—"
        qtbot.waitUntil(started.is_set)
        assert len(worker_threads) == 1
        assert worker_threads[0] != get_ident()
        assert widget.duration_text_for_cell(cell) == "—"
    finally:
        release.set()
    with patch.object(widget, "update", wraps=widget.update) as update:
        qtbot.waitUntil(lambda: widget.duration_text_for_cell(cell) == "02:06")
        update.assert_called_once_with(cell)


class TestTranscriptionTasksTableWidget:
    def test_init_and_save_column_visibility(self, widget):
        assert not widget.isColumnHidden(Column.MODEL_TYPE.value)
        widget.setColumnHidden(Column.MODEL_TYPE.value, True)
        widget.save_column_visibility()

        # Create new widget to check if visibility is loaded
        new_widget = TranscriptionTasksTableWidget()
        assert new_widget.isColumnHidden(Column.MODEL_TYPE.value)

    def test_copy_selected_fields(self, widget):
        # Due to sorting, the second row (index 1) is now the first visible row (index 0)
        widget.selectRow(0)
        widget.copy_selected_fields()
        assert QApplication.clipboard().text() == "http://example.com/d.wav"

        # Select the original first row (now index 1)
        widget.selectRow(1)
        widget.copy_selected_fields()
        assert QApplication.clipboard().text() == "/a/b/c.mp3"

    def test_key_press_event(self, widget):
        with patch.object(widget, "copy_selected_fields") as mock_copy:
            event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
            QApplication.sendEvent(widget, event)
            mock_copy.assert_called_once()

    @staticmethod
    def _insert_transcriptions(db, count: int) -> List[UUID]:
        ids = [uuid4() for _ in range(count)]
        query = QSqlQuery(db)
        for i, id in enumerate(ids):
            query.prepare(
                "INSERT INTO transcription (id, status, time_queued) "
                "VALUES (:id, 'completed', :time_queued)"
            )
            query.bindValue(":id", str(id))
            query.bindValue(
                ":time_queued", f"2024-01-01T{i // 3600:02d}:{i // 60 % 60:02d}:{i % 60:02d}"
            )
            assert query.exec()
        return ids

    @staticmethod
    def _stored_ids(db) -> set:
        query = QSqlQuery("SELECT id FROM transcription", db)
        ids = set()
        while query.next():
            ids.add(query.value(0))
        return ids

    def test_delete_transcriptions(self, widget, db):
        ids = self._insert_transcriptions(db, 2)
        widget.model().select()
        initial_row_count = widget.model().rowCount()

        widget.delete_transcriptions([ids[0]])

        assert widget.model().rowCount() == initial_row_count - 1
        assert self._stored_ids(db) == {"1", "2", str(ids[1])}

    def test_delete_transcriptions_deletes_their_metadata(self, widget, db, metadata_dir):
        deleted_id, kept_id = self._insert_transcriptions(db, 2)
        not_in_table_id = uuid4()
        for id in (deleted_id, kept_id, not_in_table_id):
            metadata_cache.save_metadata(id, "whisper_cpp", {"id": str(id)})
        widget.model().select()

        widget.delete_transcriptions([deleted_id, not_in_table_id])

        assert metadata_cache.list_metadata(deleted_id) == []
        assert metadata_cache.list_metadata(kept_id) == ["whisper_cpp"]
        # Not deleted, as it was not in the table
        assert metadata_cache.list_metadata(not_in_table_id) == ["whisper_cpp"]

    def test_failed_delete_keeps_metadata(self, widget, db, metadata_dir):
        transcription_id = self._insert_transcriptions(db, 1)[0]
        metadata_cache.save_metadata(transcription_id, "whisper_cpp", {})
        widget.model().select()

        with patch.object(widget.model(), "submitAll", return_value=False):
            widget.delete_transcriptions([transcription_id])

        assert metadata_cache.list_metadata(transcription_id) == ["whisper_cpp"]

    def test_delete_transcriptions_not_fetched_yet(self, widget, db):
        ids = self._insert_transcriptions(db, 300)
        widget.model().select()
        # Newest first, and the model fetches only the first batch of rows
        assert widget.model().rowCount() < 302
        assert widget.model().canFetchMore()

        widget.delete_transcriptions([ids[0]])

        stored_ids = self._stored_ids(db)
        assert str(ids[0]) not in stored_ids
        assert len(stored_ids) == 301

    def test_selected_transcriptions(self, widget):
        # Due to sorting, the second row (index 1) is now the first visible row (index 0)
        widget.selectRow(0)
        transcriptions = widget.selected_transcriptions()
        assert len(transcriptions) == 1
        assert transcriptions[0].id == "2"

    def test_refresh_row(self, widget, db):
        with patch.object(widget.model(), "selectRow") as mock_select_row:
            uid = UUID("403d20b3-85a8-4dc8-adf5-78933f978631")
            query = QSqlQuery(db)
            query.exec(f"UPDATE transcription SET id = '{uid}' WHERE id = '1'")
            widget.refresh_all()
            widget.refresh_row(uid)
            assert mock_select_row.called

    def test_context_menus(self, widget, monkeypatch):
        mock_menu = Mock(spec=QMenu)
        monkeypatch.setattr("buzz.widgets.transcription_tasks_table_widget.QMenu", Mock(return_value=mock_menu))

        widget.horizontalHeader().contextMenuEvent(Mock())
        assert mock_menu.addAction.call_count > 0

        menu_add_action_call_count = mock_menu.addAction.call_count
        # Select a row so the widget context menu will add actions
        widget.selectRow(0)
        widget.contextMenuEvent(Mock())
        assert mock_menu.addAction.call_count > menu_add_action_call_count

    def test_new_column_definitions(self):
        """Test that new NAME and NOTES columns are properly defined"""
        # Check that NOTES column is defined
        notes_column_def = next((col for col in column_definitions if col.column == Column.NOTES), None)
        assert notes_column_def is not None
        assert notes_column_def.id == "notes"
        assert notes_column_def.header == _("Notes")
        assert notes_column_def.hidden_toggleable == True  # Notes column should be toggleable

        # Check that FILE column has been updated to include name functionality
        file_column_def = next((col for col in column_definitions if col.column == Column.FILE), None)
        assert file_column_def is not None
        assert file_column_def.id == "file_name"
        assert file_column_def.header == _("File Name / URL")
        assert file_column_def.hidden_toggleable == False  # File column should not be toggleable

    def test_file_column_text_getter_with_name(self, widget):
        """Test that file column displays name or falls back to file/url"""
        # Test with name present
        record_with_name = mock_record({"name": "Custom Name", "url": "http://example.com", "file": "/path/file.mp3"})
        file_column_def = next((col for col in column_definitions if col.column == Column.FILE), None)
        text = file_column_def.delegate.callback(record_with_name)
        assert text == "Custom Name"

        # Test fallback to file basename when no name (file takes priority over URL)
        record_file_fallback = mock_record({"name": None, "url": "http://example.com/audio.mp3", "file": "/path/file.mp3"})
        text = file_column_def.delegate.callback(record_file_fallback)
        assert text == "file.mp3"

        # Test fallback to URL when no name and no file
        record_url_fallback = mock_record({"name": None, "url": "http://example.com/audio.mp3", "file": ""})
        text = file_column_def.delegate.callback(record_url_fallback)
        assert text == "http://example.com/audio.mp3"

    def test_notes_column_text_getter(self, widget):
        """Test that notes column displays notes or empty string"""
        notes_column_def = next((col for col in column_definitions if col.column == Column.NOTES), None)
        
        # Test with notes present
        record_with_notes = mock_record({"notes": "Important transcription notes"})
        text = notes_column_def.delegate.callback(record_with_notes)
        assert text == "Important transcription notes"

        # Test with no notes
        record_no_notes = mock_record({"notes": None})
        text = notes_column_def.delegate.callback(record_no_notes)
        assert text == ""

    def test_column_visibility_management(self, widget):
        model_col = Column.MODEL_TYPE.value
        notes = Column.NOTES.value
        assert not widget.isColumnHidden(model_col)
        assert widget.isColumnHidden(notes)
        index = widget.model().index(0, notes)
        assert widget.model().data(index) == "URL-based transcription"
        widget.reload_column_order_from_settings()
        assert not widget.isColumnHidden(model_col)
        assert widget.isColumnHidden(notes)

        widget.horizontalHeader().on_column_checked(model_col, False)
        widget.horizontalHeader().on_column_checked(notes, True)
        assert widget.isColumnHidden(model_col)
        assert not widget.isColumnHidden(notes)
        new_widget = TranscriptionTasksTableWidget()
        assert new_widget.isColumnHidden(model_col)
        assert not new_widget.isColumnHidden(notes)
        new_widget.reload_column_order_from_settings()
        assert new_widget.isColumnHidden(model_col)
        assert not new_widget.isColumnHidden(notes)
        new_widget.reset_column_order()
        assert not new_widget.isColumnHidden(model_col)
        assert new_widget.isColumnHidden(notes)
        reopened = TranscriptionTasksTableWidget()
        assert not reopened.isColumnHidden(model_col)
        assert reopened.isColumnHidden(notes)

    def test_default_columns_fit_viewport(self, widget, qtbot):
        widget.resize(1280, 800)
        widget.show()
        header = widget.horizontalHeader()
        assert header.length() <= widget.viewport().width()
        for definition in column_definitions:
            if not definition.default_visible:
                continue
            index = definition.column.value
            assert widget.columnWidth(index) >= header.fontMetrics().horizontalAdvance(definition.header) + 20

        original_width = header.length()
        widget.resize(1000, 800)
        qtbot.waitUntil(lambda: header.length() < original_width)

        widget.resize(360, 800)
        qtbot.waitUntil(lambda: widget.horizontalScrollBar().maximum() > 0)
        actions = widget.model().index(0, Column.OUTPUT_FOLDER.value)
        widget.scrollTo(actions)
        assert widget.viewport().rect().contains(widget.visualRect(actions))

    def test_filter_clears_selection_only_on_hidden_rows(self, widget):
        widget.selectAll()
        assert len(widget.selected_transcriptions()) == 2

        shown, counts = widget.apply_view_filter(query="test audio")

        assert shown == 1
        assert counts["all"] == 2
        assert [item.name for item in widget.selected_transcriptions()] == ["Test Audio File"]

        widget.apply_view_filter(query="")
        assert len(widget.selected_transcriptions()) == 1

    def test_column_width_management(self, widget):
        """Test column width save/load functionality"""
        # Test saving column widths
        widget.setColumnWidth(Column.FILE.value, 500)
        widget.save_column_widths()
        
        # Create new widget to test loading
        new_widget = TranscriptionTasksTableWidget()
        # Width should be loaded from settings (mocked to return 500)
        assert new_widget.columnWidth(Column.FILE.value) == 500

    def test_font_change_refits_columns_at_fixed_window_size(self, widget, qtbot):
        widget.resize(1280, 800)
        widget.show()
        header = widget.horizontalHeader()
        status = Column.STATUS.value
        old_width = widget.columnWidth(status)
        font = QFont(widget.font())
        font.setPointSize(32)
        widget.setFont(font)
        qtbot.waitUntil(lambda: widget.columnWidth(status) > old_width)
        assert (widget.width(), widget.height()) == (1280, 800)
        for definition in column_definitions:
            if widget.isColumnHidden(definition.column.value):
                continue
            minimum = header.fontMetrics().horizontalAdvance(definition.header) + 24
            assert widget.columnWidth(definition.column.value) >= minimum

    def test_column_order_management(self, widget, qtbot):
        def order(table):
            header = table.horizontalHeader()
            return [header.logicalIndex(i) for i in range(len(column_definitions))]

        default = [definition.column.value for definition in column_definitions]
        assert order(widget) == default
        widget.horizontalHeader().moveSection(1, 0)
        custom = order(widget)
        assert custom != default
        new_widget = TranscriptionTasksTableWidget()
        qtbot.add_widget(new_widget)
        assert order(new_widget) == custom

        widget.reset_column_order()
        assert order(widget) == default
        reopened = TranscriptionTasksTableWidget()
        qtbot.add_widget(reopened)
        assert order(reopened) == default

    def test_context_menu_rename_action(self, widget, monkeypatch):
        """Test rename action in context menu"""
        # Mock the transcription service
        mock_service = Mock()
        widget.transcription_service = mock_service
        
        # Mock the transcription method to return a proper transcription object
        mock_transcription = Mock()
        mock_transcription.id = "12345678-1234-5678-1234-567812345678"  # Valid UUID
        mock_transcription.name = "Old Name"
        mock_transcription.url = "http://example.com"
        mock_transcription.file = "/path/file.mp3"
        monkeypatch.setattr(widget, "transcription", Mock(return_value=mock_transcription))
        
        # Mock QInputDialog
        mock_dialog = Mock()
        mock_dialog.getText.return_value = ("New Name", True)
        monkeypatch.setattr("PyQt6.QtWidgets.QInputDialog", mock_dialog)
        
        # Select a row
        widget.selectRow(0)
        
        # Call rename action
        widget.on_rename_action()
        
        # Verify service was called
        mock_service.update_transcription_name.assert_called_once()
        mock_dialog.getText.assert_called_once()

    def test_context_menu_notes_action(self, widget, monkeypatch):
        """Test notes action in context menu"""
        # Mock the transcription service
        mock_service = Mock()
        widget.transcription_service = mock_service
        
        # Mock the transcription method to return a proper transcription object
        mock_transcription = Mock()
        mock_transcription.id = "12345678-1234-5678-1234-567812345678"  # Valid UUID
        mock_transcription.notes = "Old notes"
        monkeypatch.setattr(widget, "transcription", Mock(return_value=mock_transcription))
        
        # Mock QInputDialog
        mock_dialog = Mock()
        mock_dialog.getMultiLineText.return_value = ("New notes", True)
        monkeypatch.setattr("PyQt6.QtWidgets.QInputDialog", mock_dialog)
        
        # Select a row
        widget.selectRow(0)
        
        # Call notes action
        widget.on_notes_action()
        
        # Verify service was called
        mock_service.update_transcription_notes.assert_called_once()
        mock_dialog.getMultiLineText.assert_called_once()

    def test_context_menu_restart_action_success(self, widget, monkeypatch):
        """Test restart action for failed/canceled transcriptions"""
        # Mock the transcription service
        mock_service = Mock()
        mock_service.reset_transcription_for_restart = Mock()
        widget.transcription_service = mock_service

        # Mock QMessageBox
        mock_messagebox = Mock()
        monkeypatch.setattr("PyQt6.QtWidgets.QMessageBox", mock_messagebox)

        # Mock the _restart_transcription_task method to avoid complex setup
        mock_restart = Mock()
        monkeypatch.setattr(widget, "_restart_transcription_task", mock_restart)

        # Mock the transcription record to return failed status
        mock_transcription = Mock()
        mock_transcription.status = "failed"
        mock_transcription.id = "12345678-1234-5678-1234-567812345678"  # Valid UUID
        monkeypatch.setattr(widget, "transcription", Mock(return_value=mock_transcription))

        # Select a row
        widget.selectRow(0)

        # Call restart action
        widget.on_restart_transcription_action()

        # Verify service and restart were called
        mock_service.reset_transcription_for_restart.assert_called_once()
        mock_restart.assert_called_once_with(mock_transcription)

    def test_context_menu_restart_action_wrong_status(self, widget, monkeypatch):
        """Test restart action shows error for non-failed/canceled transcriptions"""
        # Mock QMessageBox
        mock_messagebox = Mock()
        monkeypatch.setattr("PyQt6.QtWidgets.QMessageBox", mock_messagebox)
        
        # Mock the transcription record to return completed status
        mock_transcription = Mock()
        mock_transcription.status = "completed"
        monkeypatch.setattr(widget, "transcription", Mock(return_value=mock_transcription))
        
        # Select a row
        widget.selectRow(0)
        
        # Call restart action
        widget.on_restart_transcription_action()
        
        # Verify error message was shown
        mock_messagebox.information.assert_called_once()

    # --- on_restart_transcription_action edge cases ---

    def test_restart_action_no_selection_does_nothing(self, widget, monkeypatch):
        mock_service = Mock()
        widget.transcription_service = mock_service
        # No row selected
        widget.on_restart_transcription_action()
        mock_service.reset_transcription_for_restart.assert_not_called()

    def test_restart_action_canceled_status_succeeds(self, widget, monkeypatch):
        mock_service = Mock()
        widget.transcription_service = mock_service
        mock_transcription = Mock()
        mock_transcription.status = "canceled"
        mock_transcription.id = "12345678-1234-5678-1234-567812345678"
        monkeypatch.setattr(widget, "transcription", Mock(return_value=mock_transcription))
        mock_restart = Mock()
        monkeypatch.setattr(widget, "_restart_transcription_task", mock_restart)

        widget.selectRow(0)
        widget.on_restart_transcription_action()

        mock_service.reset_transcription_for_restart.assert_called_once()
        mock_restart.assert_called_once_with(mock_transcription)

    def test_restart_action_service_exception_shows_warning(self, widget, monkeypatch):
        mock_service = Mock()
        mock_service.reset_transcription_for_restart.side_effect = RuntimeError("DB error")
        widget.transcription_service = mock_service
        mock_transcription = Mock()
        mock_transcription.status = "failed"
        mock_transcription.id = "12345678-1234-5678-1234-567812345678"
        monkeypatch.setattr(widget, "transcription", Mock(return_value=mock_transcription))

        mock_messagebox = Mock()
        monkeypatch.setattr("PyQt6.QtWidgets.QMessageBox", mock_messagebox)

        widget.selectRow(0)
        widget.on_restart_transcription_action()

        mock_messagebox.warning.assert_called_once()

    # --- restarting several selected rows ---

    FILE_ROW_ID = "11111111-1111-1111-1111-111111111111"
    URL_ROW_ID = "22222222-2222-2222-2222-222222222222"

    def _select_both_rows(self, widget, db, file_row_status, url_row_status):
        """Give both rows a UUID id and a status, then select them"""
        query = QSqlQuery(db)
        query.exec(
            f"UPDATE transcription SET id = '{self.FILE_ROW_ID}', status = '{file_row_status}' WHERE id = '1'"
        )
        query.exec(
            f"UPDATE transcription SET id = '{self.URL_ROW_ID}', status = '{url_row_status}' WHERE id = '2'"
        )
        widget.refresh_all()
        widget.selectAll()
        assert len(widget.selectionModel().selectedRows()) == 2

    def test_restart_action_restarts_every_selected_row(self, widget, db, monkeypatch):
        self._select_both_rows(widget, db, "failed", "canceled")
        mock_service = Mock()
        widget.transcription_service = mock_service
        mock_restart = Mock()
        monkeypatch.setattr(widget, "_restart_transcription_task", mock_restart)

        widget.on_restart_transcription_action()

        reset_ids = [c.args[0] for c in mock_service.reset_transcription_for_restart.call_args_list]
        assert sorted(reset_ids) == [UUID(self.FILE_ROW_ID), UUID(self.URL_ROW_ID)]
        restarted_ids = [c.args[0].id for c in mock_restart.call_args_list]
        assert sorted(restarted_ids) == [self.FILE_ROW_ID, self.URL_ROW_ID]

    def test_restart_action_skips_selected_rows_that_cannot_restart(self, widget, db, monkeypatch):
        self._select_both_rows(widget, db, "failed", "completed")
        mock_service = Mock()
        widget.transcription_service = mock_service
        mock_restart = Mock()
        monkeypatch.setattr(widget, "_restart_transcription_task", mock_restart)
        mock_messagebox = Mock()
        monkeypatch.setattr("PyQt6.QtWidgets.QMessageBox", mock_messagebox)

        widget.on_restart_transcription_action()

        mock_service.reset_transcription_for_restart.assert_called_once_with(UUID(self.FILE_ROW_ID))
        assert [c.args[0].id for c in mock_restart.call_args_list] == [self.FILE_ROW_ID]
        mock_messagebox.information.assert_not_called()

    def test_restart_action_shows_message_once_if_no_selected_row_can_restart(self, widget, db, monkeypatch):
        self._select_both_rows(widget, db, "completed", "in_progress")
        mock_service = Mock()
        widget.transcription_service = mock_service
        mock_messagebox = Mock()
        monkeypatch.setattr("PyQt6.QtWidgets.QMessageBox", mock_messagebox)

        widget.on_restart_transcription_action()

        mock_service.reset_transcription_for_restart.assert_not_called()
        mock_messagebox.information.assert_called_once()

    def test_context_menu_offers_restart_if_any_selected_row_can_restart(self, widget, db, monkeypatch):
        self._select_both_rows(widget, db, "failed", "completed")
        first_selected_row = widget.selectionModel().selectedRows()[0]
        assert widget.transcription(first_selected_row).status == "completed"
        mock_menu = Mock(spec=QMenu)
        monkeypatch.setattr("buzz.widgets.transcription_tasks_table_widget.QMenu", Mock(return_value=mock_menu))

        widget.contextMenuEvent(Mock())

        labels = [c.args[0] for c in mock_menu.addAction.call_args_list]
        assert _("Restart Transcription") in labels

    # --- _restart_transcription_task ---

    def _make_transcription(self, **kwargs):
        from buzz.transcriber.transcriber import Task
        defaults = dict(
            id="12345678-1234-5678-1234-567812345678",
            status="failed",
            file="/audio/test.mp3",
            url=None,
            language="en",
            task=Task.TRANSCRIBE.value,
            model_type="Whisper",
            whisper_model_size="Tiny",
            hugging_face_model_id=None,
            word_level_timings="0",
            extract_speech="0",
            export_formats="txt",
            output_folder=None,
            source="FILE_IMPORT",
        )
        defaults.update(kwargs)
        t = Mock()
        for k, v in defaults.items():
            setattr(t, k, v)
        return t

    def test_restart_task_happy_path_adds_task(self, widget, monkeypatch):
        from buzz.transcriber.transcriber import FileTranscriptionTask
        transcription = self._make_transcription()

        mock_model_path = "/models/ggml-tiny.bin"
        mock_model = Mock()
        mock_model.get_local_model_path.return_value = mock_model_path

        mock_transcription_model_cls = Mock(return_value=mock_model)
        monkeypatch.setattr("buzz.model_loader.TranscriptionModel", mock_transcription_model_cls)

        mock_task_instance = Mock(spec=FileTranscriptionTask)
        mock_task_cls = Mock(return_value=mock_task_instance)
        monkeypatch.setattr(
            "buzz.transcriber.transcriber.FileTranscriptionTask", mock_task_cls
        )

        mock_worker = Mock()
        mock_main_window = Mock()
        mock_main_window.transcriber_worker = mock_worker
        mock_main_window.parent.return_value = None
        monkeypatch.setattr(widget, "parent", Mock(return_value=mock_main_window))

        widget._restart_transcription_task(transcription)

        mock_worker.add_task.assert_called_once_with(mock_task_instance)

    def test_restart_task_invalid_whisper_model_size_defaults_to_tiny(self, widget, monkeypatch):
        from buzz.model_loader import WhisperModelSize
        transcription = self._make_transcription(whisper_model_size="InvalidSize")

        captured = {}

        original_cls = __builtins__  # just a placeholder

        def capture_model(**kwargs):
            captured["whisper_model_size"] = kwargs.get("whisper_model_size")
            m = Mock()
            m.get_local_model_path.return_value = "/fake/path"
            return m

        monkeypatch.setattr(
            "buzz.model_loader.TranscriptionModel",
            Mock(side_effect=capture_model),
        )
        monkeypatch.setattr(
            "buzz.transcriber.transcriber.FileTranscriptionTask",
            Mock(return_value=Mock()),
        )
        mock_worker = Mock()
        mock_main_window = Mock()
        mock_main_window.transcriber_worker = mock_worker
        mock_main_window.parent.return_value = None
        monkeypatch.setattr(widget, "parent", Mock(return_value=mock_main_window))

        widget._restart_transcription_task(transcription)

        assert captured["whisper_model_size"] == WhisperModelSize.TINY

    def test_restart_task_model_not_available_downloads_it(self, widget, monkeypatch):
        from buzz.transcriber.transcriber import FileTranscriptionTask
        transcription = self._make_transcription()

        mock_model = Mock()
        mock_model.get_local_model_path.side_effect = [None, "/models/ggml-tiny.bin"]
        monkeypatch.setattr(
            "buzz.model_loader.TranscriptionModel",
            Mock(return_value=mock_model),
        )

        mock_downloader = Mock()
        mock_downloader_cls = Mock(return_value=mock_downloader)
        monkeypatch.setattr(
            "buzz.model_loader.ModelDownloader",
            mock_downloader_cls,
        )
        monkeypatch.setattr(
            "buzz.transcriber.transcriber.FileTranscriptionTask",
            Mock(return_value=Mock()),
        )
        mock_worker = Mock()
        mock_main_window = Mock()
        mock_main_window.transcriber_worker = mock_worker
        mock_main_window.parent.return_value = None
        monkeypatch.setattr(widget, "parent", Mock(return_value=mock_main_window))

        widget._restart_transcription_task(transcription)

        mock_downloader.run.assert_called_once()
        mock_worker.add_task.assert_called_once()

    def test_restart_task_model_unavailable_after_download_shows_warning(self, widget, monkeypatch):
        transcription = self._make_transcription()

        mock_model = Mock()
        mock_model.get_local_model_path.return_value = None
        monkeypatch.setattr(
            "buzz.model_loader.TranscriptionModel",
            Mock(return_value=mock_model),
        )
        monkeypatch.setattr(
            "buzz.model_loader.ModelDownloader",
            Mock(return_value=Mock()),
        )

        mock_messagebox = Mock()
        monkeypatch.setattr("PyQt6.QtWidgets.QMessageBox", mock_messagebox)

        widget._restart_transcription_task(transcription)

        mock_messagebox.warning.assert_called_once()

    def test_restart_task_no_worker_found_shows_warning(self, widget, monkeypatch):
        transcription = self._make_transcription()

        mock_model = Mock()
        mock_model.get_local_model_path.return_value = "/fake/path"
        monkeypatch.setattr(
            "buzz.model_loader.TranscriptionModel",
            Mock(return_value=mock_model),
        )
        monkeypatch.setattr(
            "buzz.transcriber.transcriber.FileTranscriptionTask",
            Mock(return_value=Mock()),
        )

        # Parent with no transcriber_worker, and no further parent
        mock_parent = Mock(spec=["parent"])  # only has parent(), not transcriber_worker
        mock_parent.parent.return_value = None
        monkeypatch.setattr(widget, "parent", Mock(return_value=mock_parent))

        mock_messagebox = Mock()
        monkeypatch.setattr("PyQt6.QtWidgets.QMessageBox", mock_messagebox)

        widget._restart_transcription_task(transcription)

        mock_messagebox.warning.assert_called_once()

    def test_restart_task_export_formats_parsed_correctly(self, widget, monkeypatch):
        from buzz.transcriber.transcriber import OutputFormat
        transcription = self._make_transcription(export_formats="txt, srt")

        captured = {}

        def capture_file_transcription_options(**kwargs):
            captured["output_formats"] = kwargs.get("output_formats")
            return Mock()

        monkeypatch.setattr(
            "buzz.transcriber.transcriber.FileTranscriptionOptions",
            Mock(side_effect=capture_file_transcription_options),
        )
        mock_model = Mock()
        mock_model.get_local_model_path.return_value = "/fake/path"
        monkeypatch.setattr(
            "buzz.model_loader.TranscriptionModel",
            Mock(return_value=mock_model),
        )
        monkeypatch.setattr(
            "buzz.transcriber.transcriber.FileTranscriptionTask",
            Mock(return_value=Mock()),
        )
        mock_worker = Mock()
        mock_main_window = Mock()
        mock_main_window.transcriber_worker = mock_worker
        mock_main_window.parent.return_value = None
        monkeypatch.setattr(widget, "parent", Mock(return_value=mock_main_window))

        widget._restart_transcription_task(transcription)

        assert OutputFormat("txt") in captured["output_formats"]
        assert OutputFormat("srt") in captured["output_formats"]

    def test_restart_task_invalid_export_format_skipped(self, widget, monkeypatch):
        transcription = self._make_transcription(export_formats="txt, INVALID_FORMAT")

        captured = {}

        def capture_file_transcription_options(**kwargs):
            captured["output_formats"] = kwargs.get("output_formats")
            return Mock()

        monkeypatch.setattr(
            "buzz.transcriber.transcriber.FileTranscriptionOptions",
            Mock(side_effect=capture_file_transcription_options),
        )
        mock_model = Mock()
        mock_model.get_local_model_path.return_value = "/fake/path"
        monkeypatch.setattr(
            "buzz.model_loader.TranscriptionModel",
            Mock(return_value=mock_model),
        )
        monkeypatch.setattr(
            "buzz.transcriber.transcriber.FileTranscriptionTask",
            Mock(return_value=Mock()),
        )
        mock_worker = Mock()
        mock_main_window = Mock()
        mock_main_window.transcriber_worker = mock_worker
        mock_main_window.parent.return_value = None
        monkeypatch.setattr(widget, "parent", Mock(return_value=mock_main_window))

        widget._restart_transcription_task(transcription)

        # Only the valid format should be present, invalid one skipped silently
        assert len(captured["output_formats"]) == 1

    @pytest.mark.parametrize("stored, expected", [(1, True), (0, False), (None, False)])
    def test_restart_task_keeps_word_level_timings_and_extract_speech(self, widget, monkeypatch, stored, expected):
        # SQLite returns the BOOLEAN columns as 1 or 0
        transcription = self._make_transcription(word_level_timings=stored, extract_speech=stored)

        mock_model = Mock()
        mock_model.get_local_model_path.return_value = "/fake/path"
        monkeypatch.setattr("buzz.model_loader.TranscriptionModel", Mock(return_value=mock_model))
        mock_task_cls = Mock(return_value=Mock())
        monkeypatch.setattr("buzz.transcriber.transcriber.FileTranscriptionTask", mock_task_cls)
        mock_main_window = Mock()
        mock_main_window.parent.return_value = None
        monkeypatch.setattr(widget, "parent", Mock(return_value=mock_main_window))

        widget._restart_transcription_task(transcription)

        options = mock_task_cls.call_args.kwargs["transcription_options"]
        assert options.word_level_timings is expected
        assert options.extract_speech is expected

    def test_restart_keeps_word_level_timings_and_extract_speech_from_database(self, widget, db, monkeypatch):
        from buzz.db.dao.transcription_dao import TranscriptionDAO
        from buzz.model_loader import TranscriptionModel
        from buzz.transcriber.transcriber import (
            FileTranscriptionOptions,
            FileTranscriptionTask,
            TranscriptionOptions,
        )

        task = FileTranscriptionTask(
            transcription_options=TranscriptionOptions(word_level_timings=True, extract_speech=True),
            file_transcription_options=FileTranscriptionOptions(),
            model_path="",
            file_path="/a/b/word-level.mp3",
        )
        dao = TranscriptionDAO(db)
        dao.create_transcription(task)
        dao.update_transcription_as_failed(task.uid, "Error")
        widget.refresh_all()
        row = next(
            row for row in range(widget.model().rowCount())
            if widget.model().record(row).value("id") == str(task.uid)
        )
        widget.selectRow(row)

        widget.transcription_service = Mock()
        monkeypatch.setattr(TranscriptionModel, "get_local_model_path", lambda self: "/fake/model")
        mock_worker = Mock()
        monkeypatch.setattr(widget, "parent", Mock(return_value=Mock(transcriber_worker=mock_worker)))

        widget.on_restart_transcription_action()

        options = mock_worker.add_task.call_args.args[0].transcription_options
        assert options.word_level_timings is True
        assert options.extract_speech is True

    def test_column_resize_event(self, widget):
        """Test column resize event handling"""
        # Mock the save_column_widths method
        with patch.object(widget, 'save_column_widths') as mock_save:
            # Simulate column resize
            widget.on_column_resized(0, 100, 200)
            mock_save.assert_called_once()

    def test_column_move_event(self, widget):
        """Test column move event handling"""
        # Mock the save methods
        with patch.object(widget, 'save_column_order') as mock_save_order, \
             patch.object(widget, 'load_column_visibility') as mock_load_vis:
            # Simulate column move
            widget.on_column_moved(0, 0, 1)
            mock_save_order.assert_called_once()
            mock_load_vis.assert_called_once()

    def test_reload_column_order_from_settings(self, widget):
        """Test reloading column order from settings"""
        # Mock settings to return specific values
        widget.settings.settings.value.side_effect = lambda key, default=None: {
            "file_name": "0",
            "notes": "1",
            "status": "2"
        }.get(key, default)

        # Call reload method
        widget.reload_column_order_from_settings()

        # Verify the method completes without error
        assert True  # If we get here, no exception was raised

    def test_sort_indicator_change_event(self, widget):
        """Test sort indicator change event handling"""
        with patch.object(widget, 'save_sort_state') as mock_save:
            # Simulate sort indicator change
            widget.on_sort_indicator_changed(0, Qt.SortOrder.AscendingOrder)
            mock_save.assert_called_once()

    def test_save_sort_state(self, widget):
        """Test saving sort state to settings"""
        # Set a specific sort
        widget.sortByColumn(Column.FILE.value, Qt.SortOrder.AscendingOrder)
        widget.save_sort_state()

        # Verify settings were called
        assert widget.settings.begin_group.called
        assert widget.settings.settings.setValue.called

    def test_load_sort_state(self, widget):
        """Test loading sort state from settings"""
        # Mock settings to return specific sort state
        widget.settings.settings.value.side_effect = lambda key, default=None: {
            "sort-state/column": Column.FILE.value,
            "sort-state/order": Qt.SortOrder.AscendingOrder.value
        }.get(key, default)

        # Call load method
        widget.load_sort_state()

        # Verify the method completes without error
        assert True  # If we get here, no exception was raised

    def test_reset_column_order_resets_sort(self, widget):
        """Test that reset column order also resets sort state"""
        # Change sort from default
        widget.sortByColumn(Column.FILE.value, Qt.SortOrder.AscendingOrder)

        # Reset column order
        widget.reset_column_order()

        # Verify sort is reset to default (TIME_QUEUED descending)
        header = widget.horizontalHeader()
        assert header.sortIndicatorSection() == Column.TIME_QUEUED.value
        assert header.sortIndicatorOrder() == Qt.SortOrder.DescendingOrder


class TestTranscriptionTasksTableHeaderView:
    @pytest.fixture
    def header(self, qtbot, widget):
        return widget.horizontalHeader()

    def _setup_settings_key(self, widget):
        """Set up settings.Key and restore begin_group side_effect for inline width-saving."""
        widget.settings.Key = Mock(
            TRANSCRIPTION_TASKS_TABLE_COLUMN_WIDTHS="widths"
        )
        current_group = [""]

        def begin_group(group):
            current_group[0] = str(group) + "/"

        def end_group():
            current_group[0] = ""

        widget.settings.begin_group.side_effect = begin_group
        widget.settings.end_group.side_effect = end_group

    def test_hiding_column_preserves_custom_width(self, header, widget):
        col = Column.NOTES.value
        widget.setColumnHidden(col, False)
        widget.setColumnWidth(col, 250)
        header.on_column_checked(col, False)
        assert widget.isColumnHidden(col)
        header.on_column_checked(col, True)
        assert widget.columnWidth(col) == 250

    def test_showing_column_makes_it_visible(self, header, widget):
        col = Column.NOTES.value
        widget.setColumnHidden(col, True)

        with patch.object(widget, "save_column_visibility"), \
             patch.object(widget, "save_column_widths"), \
             patch.object(widget, "save_column_order"), \
             patch.object(widget, "reload_column_order_from_settings"):
            header.on_column_checked(col, True)

        assert not widget.isColumnHidden(col)

    def test_hiding_already_hidden_column_does_not_save_zero_width(self, header, widget):
        col = Column.NOTES.value
        widget.setColumnHidden(col, True)
        self._setup_settings_key(widget)

        saved_widths = {}

        def capture_set_value(key, value):
            saved_widths[key] = value

        widget.settings.settings.setValue.side_effect = capture_set_value

        with patch.object(widget, "save_column_visibility"), \
             patch.object(widget, "save_column_widths"), \
             patch.object(widget, "save_column_order"), \
             patch.object(widget, "reload_column_order_from_settings"):
            header.on_column_checked(col, False)

        # Width of a hidden column is 0 — should not be saved
        notes_id = next(d.id for d in column_definitions if d.column == Column.NOTES)
        assert notes_id not in saved_widths

    def test_column_order_saved_on_visibility_change(self, header, widget):
        col = Column.NOTES.value
        self._setup_settings_key(widget)

        with patch.object(widget, "save_column_visibility"), \
             patch.object(widget, "save_column_widths"), \
             patch.object(widget, "save_column_order") as mock_order, \
             patch.object(widget, "reload_column_order_from_settings"):
            header.on_column_checked(col, False)

        mock_order.assert_called_once()

    def test_reload_called_after_visibility_change(self, header, widget):
        col = Column.NOTES.value

        with patch.object(widget, "save_column_visibility"), \
             patch.object(widget, "save_column_widths"), \
             patch.object(widget, "save_column_order"), \
             patch.object(widget, "reload_column_order_from_settings") as mock_reload:
            header.on_column_checked(col, True)

        mock_reload.assert_called_once()
