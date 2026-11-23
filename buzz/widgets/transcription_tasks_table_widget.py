from __future__ import annotations

import enum
import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, List, Optional
from uuid import UUID

from PyQt6 import QtGui
from PyQt6.QtCore import (
    QEvent,
    QItemSelection,
    QItemSelectionModel,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QPoint,
    QRect,
    QRectF,
    QRunnable,
    QSignalBlocker,
    Qt,
    QThreadPool,
    QTimer,
    pyqtSignal,
    pyqtSlot,
)
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QKeySequence, QPainter, QPen
from PyQt6.QtSql import QSqlRecord, QSqlTableModel
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QHeaderView,
    QMenu,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableView,
    QToolTip,
    QWidget,
)

from buzz import metadata_cache
from buzz.db.entity.transcription import Transcription
from buzz.locale import _
from buzz.model_loader import TranscriptionModel, WhisperModelSize
from buzz.settings.settings import Settings
from buzz.transcriber.file_transcriber import is_video_file
from buzz.transcriber.transcriber import (
    TASK_LABEL_TRANSLATIONS,
    FileTranscriptionTask,
    Task,
    get_language_names,
)
from buzz.widgets.record_delegate import RecordDelegate
from buzz.widgets.theme import (
    COLORS,
    ensure_widget_theme,
    format_duration_short,
    format_model_size_label,
    probe_media_duration_ms,
    short_model_display_name,
    svg_pixmap,
)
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
    default_visible: bool = True


def _display_name_for_record(record: QSqlRecord) -> str:
    return record.value("name") or (
        os.path.basename(record.value("file"))
        if record.value("file")
        else record.value("url") or ""
    )


def _format_model_for_record(record: QSqlRecord) -> str:
    if not record.value("model_type"):
        return ""
    model = TranscriptionRecord.model(record)
    if isinstance(model, TranscriptionModel):
        return short_model_display_name(
            model.model_type,
            model.whisper_model_size,
            model.hugging_face_model_id,
        )
    return str(model)


def _format_language_for_record(record: QSqlRecord) -> str:
    lang = (record.value("language") or "").strip()
    if not lang:
        return _("Auto-detect")
    names = get_language_names()
    return names.get(lang, lang)


def format_record_status_text(record: QSqlRecord) -> str:
    try:
        status = FileTranscriptionTask.Status(record.value("status"))
    except ValueError:
        return ""
    match status:
        case FileTranscriptionTask.Status.IN_PROGRESS:
            in_progress_label = _("In Progress")
            progress = record.value("progress") or 0.0
            started_at = record.value("time_started")
            if started_at and progress and 0 < progress < 1:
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
            status_text = _("Completed")
            started_at = record.value("time_started")
            completed_at = record.value("time_ended")
            if started_at and completed_at:
                status_text += f" ({TranscriptionTasksTableWidget.format_timedelta(datetime.fromisoformat(completed_at) - datetime.fromisoformat(started_at))})"
            return status_text
        case FileTranscriptionTask.Status.FAILED:
            failed_label = _("Failed")
            return f'{failed_label} ({record.value("error_message")})'
        case FileTranscriptionTask.Status.CANCELED:
            return _("Canceled")
        case FileTranscriptionTask.Status.QUEUED:
            return _("Queued")
        case FileTranscriptionTask.Status.SKIPPED:
            return _("Skipped")


def _paint_row_background_and_divider(
    painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex
) -> None:
    record = index.model().record(index.row())
    status = record.value("status") or ""
    if option.state & QStyle.StateFlag.State_Selected:
        bg = QColor(COLORS["active_segment_bg"])
    elif status == FileTranscriptionTask.Status.IN_PROGRESS.value:
        bg = QColor(COLORS["active_row"])
    else:
        bg = QColor(COLORS["white"])
    painter.fillRect(option.rect, bg)
    if index.row() > 0:
        painter.setPen(QPen(QColor(COLORS["row_line"]), 1))
        painter.drawLine(option.rect.topLeft(), option.rect.topRight())


class FileCellDelegate(RecordDelegate):
    """Renders file/video tile icon + file name + media type subtitle (Screen 2)."""

    def __init__(self):
        super().__init__(text_getter=_display_name_for_record)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        _paint_row_background_and_divider(painter, option, index)

        record = index.model().record(index.row())
        name = self.callback(record)
        file_path = record.value("file") or ""
        url = record.value("url") or ""
        is_video = bool(file_path and is_video_file(file_path))
        is_link = not file_path and bool(url)

        rect = option.rect
        left = rect.left() + 19
        tile_size = 40
        tile_y = rect.top() + (rect.height() - tile_size) // 2
        tile_rect = QRectF(left, tile_y, tile_size, tile_size)

        if is_video:
            tile_bg = QColor(COLORS["video_tile_bg"])
            icon_pm = svg_pixmap("video", COLORS["orange"], 20)
            subtitle = _("Video")
        elif is_link:
            tile_bg = QColor(COLORS["mint"])
            icon_pm = svg_pixmap("link", COLORS["green"], 20)
            subtitle = _("Link")
        else:
            tile_bg = QColor(COLORS["mint"])
            icon_pm = svg_pixmap("wave", COLORS["green"], 20)
            subtitle = _("Audio")

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(tile_bg)
        painter.drawRoundedRect(tile_rect, 10.0, 10.0)
        painter.drawPixmap(int(tile_rect.left() + 10), int(tile_rect.top() + 10), icon_pm)

        text_left = int(tile_rect.right()) + 11
        text_width = max(20, rect.right() - text_left - 8)

        title_font = QFont(option.font)
        title_font.setPixelSize(14)
        title_font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(title_font)
        painter.setPen(QColor(COLORS["ink"]))
        title_fm = QFontMetrics(title_font)
        elided_name = title_fm.elidedText(name, Qt.TextElideMode.ElideMiddle, text_width)

        sub_font = QFont(option.font)
        sub_font.setPixelSize(12)
        sub_font.setWeight(QFont.Weight.Normal)
        sub_fm = QFontMetrics(sub_font)

        total_h = title_fm.height() + 4 + sub_fm.height()
        text_y = rect.top() + (rect.height() - total_h) // 2

        painter.drawText(
            QRect(text_left, text_y, text_width, title_fm.height()),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            elided_name,
        )

        painter.setFont(sub_font)
        painter.setPen(QColor(COLORS["muted"]))
        painter.drawText(
            QRect(text_left, text_y + title_fm.height() + 4, text_width, sub_fm.height()),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            subtitle,
        )

        painter.restore()


class StyledTextRecordDelegate(RecordDelegate):
    """Paints clean single-line text with consistent row background and horizontal divider."""

    def __init__(self, text_getter: Callable[[QSqlRecord], str], muted: bool = False):
        super().__init__(text_getter=text_getter)
        self._muted = muted

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex):
        painter.save()
        _paint_row_background_and_divider(painter, option, index)

        record = index.model().record(index.row())
        text = self.callback(record)

        font = QFont(option.font)
        font.setPixelSize(14)
        painter.setFont(font)
        painter.setPen(QColor(COLORS["muted"] if self._muted else COLORS["ink"]))

        text_rect = option.rect.adjusted(10, 0, -10, 0)
        fm = QFontMetrics(font)
        elided = fm.elidedText(text, Qt.TextElideMode.ElideRight, max(10, text_rect.width()))
        painter.drawText(
            text_rect,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            elided,
        )
        painter.restore()


class MediaDurationProbeSignals(QObject):
    finished = pyqtSignal(str, str, object, object)


class MediaDurationProbe(QRunnable):
    def __init__(self, transcription_id: str, file_path: str, database_path: str):
        super().__init__()
        self.transcription_id = transcription_id
        self.file_path = file_path
        self.database_path = database_path
        self.token = object()
        self.signals = MediaDurationProbeSignals()

    def run(self):
        duration = probe_media_duration_ms(self.file_path) if self.file_path else None
        if duration is None or duration <= 0:
            duration = self._duration_from_segments()
        self.signals.finished.emit(
            self.transcription_id, self.file_path, self.token, duration
        )

    def _duration_from_segments(self) -> Optional[int]:
        if not self.database_path or self.database_path == ":memory:":
            return None
        try:
            database_uri = Path(self.database_path).absolute().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(database_uri, uri=True)) as connection:
                (duration,) = connection.execute(
                    "SELECT MAX(end_time) FROM transcription_segment WHERE transcription_id = ?",
                    (self.transcription_id,),
                ).fetchone()
                return duration or None
        except sqlite3.Error:
            return None


class DurationCellDelegate(QStyledItemDelegate):
    def __init__(self, table: "TranscriptionTasksTableWidget"):
        super().__init__(table)
        self.table = table

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex):
        painter.save()
        _paint_row_background_and_divider(painter, option, index)

        text = self.table.duration_text_for_cell(index)

        font = QFont(option.font)
        font.setPixelSize(14)
        painter.setFont(font)
        painter.setPen(QColor(COLORS["ink"]))
        painter.drawText(
            option.rect.adjusted(10, 0, -10, 0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            text,
        )
        painter.restore()


class StatusCellDelegate(RecordDelegate):
    """Renders progress bar + %, Completed badge, Failed badge + reason, etc. (Screen 2)."""

    def __init__(self):
        super().__init__(text_getter=format_record_status_text)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        _paint_row_background_and_divider(painter, option, index)

        record = index.model().record(index.row())
        raw_status = record.value("status") or ""
        try:
            status = FileTranscriptionTask.Status(raw_status)
        except ValueError:
            painter.restore()
            return

        rect = option.rect.adjusted(10, 0, -10, 0)
        badge_font = QFont(option.font)
        badge_font.setPixelSize(12)
        badge_font.setWeight(QFont.Weight.DemiBold)
        badge_fm = QFontMetrics(badge_font)

        if status == FileTranscriptionTask.Status.IN_PROGRESS:
            progress = float(record.value("progress") or 0.0)
            progress = max(0.0, min(1.0, progress))
            pct_text = f"{int(round(progress * 100))}%"
            label_text = _("Transcribing")

            bar_w = min(150, max(90, rect.width()))
            total_h = badge_fm.height() + 7 + 6
            top = rect.top() + (rect.height() - total_h) // 2

            wave_pm = svg_pixmap("wave", COLORS["green"], 15)
            painter.drawPixmap(rect.left(), top + (badge_fm.height() - 15) // 2, wave_pm)

            painter.setFont(badge_font)
            painter.setPen(QColor(COLORS["green"]))
            pct_w = badge_fm.horizontalAdvance(pct_text)
            lbl_max_w = max(20, bar_w - 20 - pct_w - 6)
            elided_lbl = badge_fm.elidedText(label_text, Qt.TextElideMode.ElideRight, lbl_max_w)
            painter.drawText(
                QRect(rect.left() + 20, top, lbl_max_w, badge_fm.height()),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                elided_lbl,
            )
            painter.drawText(
                QRect(rect.left() + bar_w - pct_w, top, pct_w, badge_fm.height()),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                pct_text,
            )

            track_y = top + badge_fm.height() + 7
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(COLORS["progress_track"]))
            painter.drawRoundedRect(QRectF(rect.left(), track_y, bar_w, 6.0), 3.0, 3.0)
            chunk_w = max(4.0, bar_w * progress) if progress > 0 else 0.0
            if chunk_w > 0:
                painter.setBrush(QColor(COLORS["progress_chunk"]))
                painter.drawRoundedRect(QRectF(rect.left(), track_y, chunk_w, 6.0), 3.0, 3.0)

        elif status in (
            FileTranscriptionTask.Status.COMPLETED,
            FileTranscriptionTask.Status.SKIPPED,
        ):
            label_text = (
                _("Done")
                if status == FileTranscriptionTask.Status.COMPLETED
                else _("Skipped")
            )
            self._draw_badge(
                painter,
                rect.left(),
                rect.top() + (rect.height() - 26) // 2,
                label_text,
                "check",
                COLORS["green"],
                COLORS["mint"],
                badge_font,
                badge_fm,
            )

        elif status == FileTranscriptionTask.Status.FAILED:
            error_msg = (record.value("error_message") or "").strip()
            note_font = QFont(option.font)
            note_font.setPixelSize(12)
            note_fm = QFontMetrics(note_font)
            total_h = 26 + (4 + note_fm.height() if error_msg else 0)
            top = rect.top() + (rect.height() - total_h) // 2

            self._draw_badge(
                painter,
                rect.left(),
                top,
                _("Error"),
                "alert",
                COLORS["danger"],
                COLORS["danger_bg"],
                badge_font,
                badge_fm,
            )
            if error_msg:
                painter.setFont(note_font)
                painter.setPen(QColor(COLORS["muted"]))
                elided_err = note_fm.elidedText(
                    error_msg, Qt.TextElideMode.ElideRight, max(20, rect.width())
                )
                painter.drawText(
                    QRect(rect.left(), top + 30, rect.width(), note_fm.height()),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    elided_err,
                )

        else:
            label_text = (
                _("Queued")
                if status == FileTranscriptionTask.Status.QUEUED
                else _("Canceled")
            )
            self._draw_badge(
                painter,
                rect.left(),
                rect.top() + (rect.height() - 26) // 2,
                label_text,
                "clock" if status == FileTranscriptionTask.Status.QUEUED else "close",
                COLORS["muted"],
                COLORS["inactive_badge_bg"],
                badge_font,
                badge_fm,
            )

        painter.restore()

    @staticmethod
    def _draw_badge(
        painter: QPainter,
        x: int,
        y: int,
        text: str,
        icon_name: str,
        fg: str,
        bg: str,
        font: QFont,
        fm: QFontMetrics,
    ) -> None:
        icon_size = 15
        pad_x = 8
        gap = 6
        text_w = fm.horizontalAdvance(text)
        badge_w = pad_x + icon_size + gap + text_w + pad_x
        badge_h = 26

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(bg))
        painter.drawRoundedRect(QRectF(x, y, badge_w, badge_h), 6.0, 6.0)

        pm = svg_pixmap(icon_name, fg, icon_size)
        painter.drawPixmap(x + pad_x, y + (badge_h - icon_size) // 2, pm)

        painter.setFont(font)
        painter.setPen(QColor(fg))
        painter.drawText(
            QRect(x + pad_x + icon_size + gap, y, text_w + 2, badge_h),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            text,
        )


class RowActionsDelegate(QStyledItemDelegate):
    """Paints View / Export / Delete icon buttons on each row and handles click & hover."""

    BUTTON_SIZE = 38
    BUTTON_GAP = 2

    def __init__(self, table: "TranscriptionTasksTableWidget"):
        super().__init__(table)
        self._table = table
        self._hovered_row = -1
        self._hovered_action: Optional[str] = None

    def set_hover(self, row: int, action: Optional[str]) -> None:
        if self._hovered_row != row or self._hovered_action != action:
            self._hovered_row = row
            self._hovered_action = action
            self._table.viewport().update()

    @classmethod
    def button_rects(cls, cell_rect: QRect) -> dict[str, QRect]:
        size = cls.BUTTON_SIZE
        gap = cls.BUTTON_GAP
        right = cell_rect.right() - 14
        top = cell_rect.top() + (cell_rect.height() - size) // 2

        delete_rect = QRect(right - size, top, size, size)
        export_rect = QRect(delete_rect.left() - gap - size, top, size, size)
        view_rect = QRect(export_rect.left() - gap - size, top, size, size)
        return {"view": view_rect, "export": export_rect, "delete": delete_rect}

    def action_at(self, cell_rect: QRect, pos: QPoint) -> Optional[str]:
        for name, rect in self.button_rects(cell_rect).items():
            if rect.contains(pos):
                return name
        return None

    @staticmethod
    def _can_open_record(record: QSqlRecord) -> bool:
        return record.value("status") in (
            FileTranscriptionTask.Status.COMPLETED.value,
            FileTranscriptionTask.Status.SKIPPED.value,
        )

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        _paint_row_background_and_divider(painter, option, index)

        record = index.model().record(index.row())
        can_open = self._can_open_record(record)
        rects = self.button_rects(option.rect)

        specs = (
            ("view", "eye", can_open, False),
            ("export", "download", can_open, False),
            ("delete", "trash", True, True),
        )
        for key, icon_name, enabled, is_danger in specs:
            btn_rect = rects[key]
            hovered = (
                enabled
                and self._hovered_row == index.row()
                and self._hovered_action == key
            )
            if hovered:
                if is_danger:
                    painter.setBrush(QColor(COLORS["danger_bg"]))
                    painter.setPen(QPen(QColor(COLORS["danger_border"]), 1))
                else:
                    painter.setBrush(QColor(COLORS["mint"]))
                    painter.setPen(QPen(QColor(COLORS["action_hover_border"]), 1))
                painter.drawRoundedRect(QRectF(btn_rect).adjusted(0.5, 0.5, -0.5, -0.5), 8.0, 8.0)

            if not enabled:
                icon_color = COLORS["disabled_icon"]
            elif hovered and is_danger:
                icon_color = COLORS["danger"]
            else:
                icon_color = COLORS["green"]

            pm = svg_pixmap(icon_name, icon_color, 18)
            painter.drawPixmap(
                btn_rect.left() + (btn_rect.width() - 18) // 2,
                btn_rect.top() + (btn_rect.height() - 18) // 2,
                pm,
            )

        painter.restore()

    def editorEvent(self, event, model, option, index) -> bool:
        if (
            event.type() == QEvent.Type.MouseButtonRelease
            and event.button() == Qt.MouseButton.LeftButton
        ):
            pos = event.position().toPoint()
            action = self.action_at(option.rect, pos)
            if action is None:
                return False
            record = model.record(index.row())
            can_open = self._can_open_record(record)
            transcription = Transcription.from_record(record)
            if action == "view" and can_open:
                self._table.open_row_requested.emit(transcription)
                return True
            if action == "export" and can_open:
                btn_rect = self.button_rects(option.rect)["export"]
                global_pos = self._table.viewport().mapToGlobal(btn_rect.bottomLeft())
                self._table.export_row_requested.emit(transcription, global_pos)
                return True
            if action == "delete":
                self._table.delete_row_requested.emit(transcription)
                return True
            return True
        return False


task_labels_by_value = {task.value: label for task, label in TASK_LABEL_TRANSLATIONS.items()}

column_definitions = [
    ColDef(
        id="file_name",
        header=_("File Name / URL"),
        column=Column.FILE,
        width=300,
        delegate=FileCellDelegate(),
        hidden_toggleable=False,
        default_visible=True,
    ),
    ColDef(
        id="duration",
        header=_("Duration"),
        column=Column.TIME_STARTED,
        width=100,
        hidden_toggleable=True,
        default_visible=True,
    ),
    ColDef(
        id="model",
        header=_("Model"),
        column=Column.MODEL_TYPE,
        width=150,
        delegate=StyledTextRecordDelegate(text_getter=_format_model_for_record, muted=True),
        hidden_toggleable=True,
        default_visible=True,
    ),
    ColDef(
        id="language",
        header=_("Language"),
        column=Column.LANGUAGE,
        width=120,
        delegate=StyledTextRecordDelegate(text_getter=_format_language_for_record, muted=True),
        hidden_toggleable=True,
        default_visible=True,
    ),
    ColDef(
        id="status",
        header=_("Status"),
        column=Column.STATUS,
        width=170,
        delegate=StatusCellDelegate(),
        hidden_toggleable=True,
        default_visible=True,
    ),
    ColDef(
        id="actions",
        header=_("Actions"),
        column=Column.OUTPUT_FOLDER,
        width=160,
        delegate=None,
        hidden_toggleable=False,
        default_visible=True,
    ),
    ColDef(
        id="task",
        header=_("Task"),
        column=Column.TASK,
        width=150,
        delegate=StyledTextRecordDelegate(
            text_getter=lambda record: task_labels_by_value.get(record.value("task"), "")
        ),
        hidden_toggleable=True,
        default_visible=False,
    ),
    ColDef(
        id="date_completed",
        header=_("Date Completed"),
        column=Column.TIME_ENDED,
        width=180,
        delegate=StyledTextRecordDelegate(
            text_getter=lambda record: datetime.fromisoformat(
                record.value("time_ended")
            ).strftime("%Y-%m-%d %H:%M:%S")
            if record.value("time_ended")
            else ""
        ),
        hidden_toggleable=True,
        default_visible=False,
    ),
    ColDef(
        id="date_added",
        header=_("Date Added"),
        column=Column.TIME_QUEUED,
        width=180,
        delegate=StyledTextRecordDelegate(
            text_getter=lambda record: datetime.fromisoformat(
                record.value("time_queued")
            ).strftime("%Y-%m-%d %H:%M:%S")
            if record.value("time_queued")
            else ""
        ),
        hidden_toggleable=True,
        default_visible=False,
    ),
    ColDef(
        id="notes",
        header=_("Notes"),
        column=Column.NOTES,
        width=220,
        delegate=StyledTextRecordDelegate(
            text_getter=lambda record: record.value("notes") or ""
        ),
        hidden_toggleable=True,
        default_visible=False,
    ),
]


class TranscriptionTasksTableHeaderView(QHeaderView):
    def __init__(self, orientation, parent=None):
        super().__init__(orientation, parent)
        self.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self._apply_header_font()

    def _apply_header_font(self) -> None:
        parent = self.parent()
        base_font = parent.font() if isinstance(parent, QWidget) else self.font()
        font = QFont(base_font)
        if base_font.pointSize() >= 16:
            font.setPointSize(base_font.pointSize())
            self.setMinimumHeight(max(44, QFontMetrics(font).height() + 16))
            self.setMaximumHeight(16777215)
        else:
            font.setPixelSize(13)
            self.setFixedHeight(44)
        font.setWeight(QFont.Weight.DemiBold)
        self.setFont(font)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange:
            parent = self.parent()
            if isinstance(parent, QWidget) and parent.font().pointSize() >= 16:
                self.setMinimumHeight(max(44, self.fontMetrics().height() + 16))
                self.setMaximumHeight(16777215)

    def contextMenuEvent(self, event):
        menu = QMenu(self)

        # Add reset column order option
        menu.addAction(_("Reset Column Order")).triggered.connect(
            self.parent().reset_column_order
        )
        menu.addSeparator()

        # Add column visibility toggles
        for definition in column_definitions:
            if definition.hidden_toggleable:
                action = menu.addAction(definition.header)
                action.setCheckable(True)
                action.setChecked(
                    not self.parent().isColumnHidden(definition.column.value)
                )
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
    open_row_requested = pyqtSignal(object)
    export_row_requested = pyqtSignal(object, QPoint)
    delete_row_requested = pyqtSignal(object)
    stop_requested = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        ensure_widget_theme(self)
        self.setObjectName("jobsTable")

        self.transcription_service = None
        self._saved_column_widths = {}
        self._fitting_columns = False
        self._duration_overrides: dict[str, int] = {}
        self._duration_cache: dict[str, tuple[str, Optional[int]]] = {}
        self._pending_durations: dict[
            tuple[str, str], tuple[object, set[QPersistentModelIndex]]
        ] = {}
        self._state_filter = "all"
        self._search_query = ""

        self.setHorizontalHeader(
            TranscriptionTasksTableHeaderView(Qt.Orientation.Horizontal, self)
        )

        self._model = QSqlTableModel()
        self._model.setTable("transcription")
        self._model.setEditStrategy(QSqlTableModel.EditStrategy.OnManualSubmit)
        self._model.setSort(Column.TIME_QUEUED.value, Qt.SortOrder.DescendingOrder)

        self.setModel(self._model)

        for i in range(self.model().columnCount()):
            self.hideColumn(i)

        self.settings = Settings()
        self.duration_delegate = DurationCellDelegate(self)
        self.actions_delegate = RowActionsDelegate(self)

        # Set up column headers and delegates
        for definition in column_definitions:
            header_label = (
                _("File name") if definition.column == Column.FILE else definition.header
            )
            self.model().setHeaderData(
                definition.column.value,
                Qt.Orientation.Horizontal,
                header_label,
            )
            if definition.column == Column.OUTPUT_FOLDER:
                self.model().setHeaderData(
                    definition.column.value,
                    Qt.Orientation.Horizontal,
                    int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                    Qt.ItemDataRole.TextAlignmentRole,
                )
                self.setItemDelegateForColumn(
                    definition.column.value, self.actions_delegate
                )
            elif definition.column == Column.TIME_STARTED:
                self.setItemDelegateForColumn(
                    definition.column.value, self.duration_delegate
                )
            elif definition.delegate is not None:
                self.setItemDelegateForColumn(
                    definition.column.value, definition.delegate
                )

        # Load column visibility
        self.load_column_visibility()

        self.model().select()
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setShowGrid(False)
        self.setFrameShape(QTableView.Shape.NoFrame)
        self.verticalHeader().hide()
        self.setAlternatingRowColors(False)
        self.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.verticalHeader().setDefaultSectionSize(83)
        self.setMouseTracking(True)

        # Enable column sorting and moving
        self.horizontalHeader().setSortIndicator(
            Column.TIME_QUEUED.value, Qt.SortOrder.DescendingOrder
        )
        self.setSortingEnabled(True)
        self.horizontalHeader().setSectionsMovable(True)
        self.horizontalHeader().setSectionsClickable(True)
        self.horizontalHeader().setSortIndicatorShown(True)
        self.horizontalHeader().setHighlightSections(False)

        # Connect signals for column resize and move
        self.horizontalHeader().sectionResized.connect(self.on_column_resized)
        self.horizontalHeader().sectionMoved.connect(self.on_column_moved)
        self.horizontalHeader().sortIndicatorChanged.connect(
            self.on_sort_indicator_changed
        )

        self.reload_column_order_from_settings()
        self.load_sort_state()

    def set_duration_override(self, transcription_id: str, duration_ms: int) -> None:
        self._duration_overrides[str(transcription_id)] = duration_ms
        self.viewport().update()

    def duration_text_for_cell(self, index: QModelIndex) -> str:
        record = self.model().record(index.row())
        rec_id = str(record.value("id") or "")
        if rec_id in self._duration_overrides:
            return format_duration_short(self._duration_overrides[rec_id])
        if not rec_id:
            return "—"
        file_path = record.value("file") or ""
        cached = self._duration_cache.get(rec_id)
        if cached is not None and cached[0] == file_path:
            return format_duration_short(cached[1])

        key = (rec_id, file_path)
        if key not in self._pending_durations:
            database_path = self.model().database().databaseName()
            probe = MediaDurationProbe(rec_id, file_path, database_path)
            self._pending_durations[key] = (probe.token, set())
            probe.signals.finished.connect(
                self._on_duration_probed, Qt.ConnectionType.QueuedConnection
            )
            QThreadPool.globalInstance().start(probe, -1)
        self._pending_durations[key][1].add(QPersistentModelIndex(index))
        return "—"

    @pyqtSlot(str, str, object, object)
    def _on_duration_probed(
        self, rec_id: str, file_path: str, token: object, duration_ms: Optional[int]
    ):
        key = (rec_id, file_path)
        pending = self._pending_durations.get(key)
        if pending is None or pending[0] is not token:
            return
        _, indexes = self._pending_durations.pop(key)
        model = self.model()
        cells = []
        for index in indexes:
            if not index.isValid():
                continue
            record = model.record(index.row())
            if record.value("id") == rec_id and (record.value("file") or "") == file_path:
                cells.append(QModelIndex(index))
        if not cells:
            return
        self._duration_cache[rec_id] = (file_path, duration_ms)
        for index in cells:
            self.update(index)

    @staticmethod
    def _state_bucket(raw_status: str) -> str:
        if raw_status in (
            FileTranscriptionTask.Status.IN_PROGRESS.value,
            FileTranscriptionTask.Status.QUEUED.value,
        ):
            return "running"
        if raw_status in (
            FileTranscriptionTask.Status.COMPLETED.value,
            FileTranscriptionTask.Status.SKIPPED.value,
        ):
            return "done"
        if raw_status in (
            FileTranscriptionTask.Status.FAILED.value,
            FileTranscriptionTask.Status.CANCELED.value,
        ):
            return "failed"
        return "all"

    def apply_view_filter(
        self,
        state_filter: Optional[str] = None,
        query: Optional[str] = None,
    ) -> tuple[int, dict[str, int]]:
        if state_filter is not None:
            self._state_filter = state_filter
        if query is not None:
            self._search_query = query.strip().casefold()

        counts = {"all": 0, "running": 0, "done": 0, "failed": 0}
        shown = 0
        model = self.model()
        if model is None:
            return 0, counts
        while model.canFetchMore():
            model.fetchMore()

        selection_model = self.selectionModel()
        selected_rows = {index.row(): index for index in selection_model.selectedRows()}
        hidden_selection = QItemSelection()
        for row in range(model.rowCount()):
            record = model.record(row)
            bucket = self._state_bucket(record.value("status") or "")
            counts["all"] += 1
            if bucket != "all":
                counts[bucket] += 1

            matches_state = self._state_filter == "all" or bucket == self._state_filter
            name = _display_name_for_record(record).casefold()
            file_path = record.value("file")
            original_name = os.path.basename(file_path) if file_path else record.value("url") or ""
            matches_query = self._search_query in name or self._search_query in original_name.casefold()
            visible = matches_state and matches_query
            self.setRowHidden(row, not visible)
            if visible:
                shown += 1
            elif row in selected_rows:
                index = selected_rows[row]
                hidden_selection.select(index, index)

        if not hidden_selection.isEmpty():
            selection_model.select(
                hidden_selection,
                QItemSelectionModel.SelectionFlag.Deselect | QItemSelectionModel.SelectionFlag.Rows,
            )

        return shown, counts

    def viewportEvent(self, event):
        if event.type() == QEvent.Type.ToolTip:
            pos = event.pos()
            index = self.indexAt(pos)
            if index.isValid() and index.column() == Column.OUTPUT_FOLDER.value:
                action = self.actions_delegate.action_at(self.visualRect(index), pos)
                tips = {
                    "view": _("Open transcript"),
                    "export": _("Export subtitles"),
                    "delete": _("Delete item"),
                }
                if action in tips:
                    QToolTip.showText(event.globalPos(), tips[action], self)
                    return True
            QToolTip.hideText()
        return super().viewportEvent(event)

    def mouseMoveEvent(self, event: QtGui.QMouseEvent) -> None:
        pos = event.position().toPoint()
        index = self.indexAt(pos)
        if index.isValid() and index.column() == Column.OUTPUT_FOLDER.value:
            action = self.actions_delegate.action_at(self.visualRect(index), pos)
            self.actions_delegate.set_hover(index.row(), action)
            record = self.model().record(index.row())
            can_open = RowActionsDelegate._can_open_record(record)
            clickable = action == "delete" or (action in ("view", "export") and can_open)
            self.viewport().setCursor(
                Qt.CursorShape.PointingHandCursor
                if clickable
                else Qt.CursorShape.ArrowCursor
            )
        else:
            self.actions_delegate.set_hover(-1, None)
            self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        self.actions_delegate.set_hover(-1, None)
        self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        super().leaveEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_column_widths()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange:
            header = self.horizontalHeader()
            if isinstance(header, TranscriptionTasksTableHeaderView):
                header._apply_header_font()
            QTimer.singleShot(0, self.fit_column_widths)

    def fit_column_widths(self):
        if self._fitting_columns:
            return

        header = self.horizontalHeader()
        metrics = QFontMetrics(self.font())
        model_font = QFont(self.font())
        model_font.setPixelSize(14)
        model_minimum = QFontMetrics(model_font).horizontalAdvance(
            format_model_size_label(WhisperModelSize.LARGEV3TURBO)
        ) + 20  # 10 px padding on each side in StyledTextRecordDelegate
        header_metrics = header.fontMetrics()
        is_large_font = self.font().pointSize() >= 16
        date_sample = "2000-01-01 00:00:00"
        cell_samples = {
            Column.TIME_STARTED: "00:00:00",
            Column.TASK: max(
                TASK_LABEL_TRANSLATIONS.values(), key=metrics.horizontalAdvance
            ),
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
            header_text = (
                _("File name") if definition.column == Column.FILE else definition.header
            )
            header_w = max(
                header_metrics.horizontalAdvance(header_text),
                header_metrics.horizontalAdvance(definition.header),
            )
            minimums[index] = header_w + 28
            if definition.column == Column.MODEL_TYPE:
                minimums[index] = max(minimums[index], model_minimum)
            if definition.column == Column.OUTPUT_FOLDER:
                minimums[index] = max(minimums[index], 144)
                widths[index] = max(minimums[index], 150)
                continue
            if definition.column == Column.FILE:
                minimums[index] = max(minimums[index], 220)
                flexible.append(definition)
                widths[index] = minimums[index]
                continue
            if definition.column == Column.STATUS:
                sample = cell_samples[Column.STATUS]
                if is_large_font:
                    minimums[index] = max(minimums[index], metrics.horizontalAdvance(sample) + 24)
                    widths[index] = minimums[index]
                else:
                    minimums[index] = max(minimums[index], 165)
                    widths[index] = minimums[index]
                    flexible.append(definition)
                continue
            if definition.column == Column.NOTES:
                minimums[index] = max(minimums[index], metrics.horizontalAdvance("M" * 9))
            sample = cell_samples.get(definition.column)
            if sample is None:
                flexible.append(definition)
                widths[index] = minimums[index]
            else:
                widest_word = max(map(metrics.horizontalAdvance, sample.split()))
                minimums[index] = max(minimums[index], widest_word + 12)
                widths[index] = max(minimums[index], metrics.horizontalAdvance(sample) + 16)

        preferred_total = sum(widths.values())
        available = self.viewport().width()
        if available <= 0:
            return
        if available < preferred_total:
            minimum_total = sum(minimums.values())
            extra = max(0, available - minimum_total)
            for index, minimum in minimums.items():
                expansion = widths[index] - minimum
                widths[index] = minimum + extra * expansion // max(
                    1, preferred_total - minimum_total
                )
        elif flexible:
            total_weight = sum(definition.width or 100 for definition in flexible)
            for definition in flexible:
                share = (available - preferred_total) * (definition.width or 100) // max(1, total_weight)
                widths[definition.column.value] += share

        self._fitting_columns = True
        try:
            for index, width in widths.items():
                self.setColumnWidth(index, width)
        finally:
            self._fitting_columns = False

    def contextMenuEvent(self, event):
        menu = QMenu(self)

        selected_rows = self.selectionModel().selectedRows()
        if selected_rows:
            transcriptions = [self.transcription(row) for row in selected_rows]
            if all(
                t.status
                in (
                    FileTranscriptionTask.Status.COMPLETED.value,
                    FileTranscriptionTask.Status.SKIPPED.value,
                )
                for t in transcriptions
            ):
                open_action = menu.addAction(_("Open Transcript"))
                open_action.triggered.connect(self.return_clicked.emit)
                menu.addSeparator()

            if any(
                t.status in ("in_progress", "queued") for t in transcriptions
            ):
                cancel_action = menu.addAction(_("Cancel Transcription"))
                cancel_action.triggered.connect(self.stop_requested.emit)
                menu.addSeparator()

            if any(
                t.status in ["failed", "canceled", "skipped"] for t in transcriptions
            ):
                restart_action = menu.addAction(_("Restart Transcription"))
                restart_action.triggered.connect(self.on_restart_transcription_action)
                menu.addSeparator()

            rename_action = menu.addAction(_("Rename"))
            rename_action.triggered.connect(self.on_rename_action)

            notes_action = menu.addAction(_("Add/Edit Notes"))
            notes_action.triggered.connect(self.on_notes_action)

            menu.addSeparator()
            delete_action = menu.addAction(_("Delete selected items"))
            delete_action.triggered.connect(self.delete_requested.emit)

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

    def on_column_moved(
        self, logical_index: int, old_visual_index: int, new_visual_index: int
    ):
        """Handle column move events"""
        self.save_column_order()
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
        self.settings.begin_group(
            Settings.Key.TRANSCRIPTION_TASKS_TABLE_COLUMN_VISIBILITY
        )
        for definition in column_definitions:
            visible = definition.default_visible
            if definition.hidden_toggleable:
                default_str = "true" if definition.default_visible else "false"
                value = self.settings.settings.value(definition.id, default_str)
                visible = str(value).lower() in {"true", "1", "yes"}

            self.setColumnHidden(definition.column.value, not visible)
        self.settings.end_group()

        self.horizontalHeader().update()
        self.viewport().update()
        self.updateGeometry()

    def load_column_order(self):
        """Load saved column order from settings"""
        self.settings.begin_group(Settings.Key.TRANSCRIPTION_TASKS_TABLE_COLUMN_ORDER)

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
            for logical_index, visual_position in sorted(
                column_positions.items(), key=lambda item: item[1]
            ):
                if 0 <= visual_position < header.count():
                    header.moveSection(header.visualIndex(logical_index), visual_position)

    def reset_column_order(self):
        """Reset column order to default"""
        self.sortByColumn(Column.TIME_QUEUED.value, Qt.SortOrder.DescendingOrder)

        for key in (
            Settings.Key.TRANSCRIPTION_TASKS_TABLE_COLUMN_ORDER,
            Settings.Key.TRANSCRIPTION_TASKS_TABLE_COLUMN_WIDTHS,
            Settings.Key.TRANSCRIPTION_TASKS_TABLE_COLUMN_VISIBILITY,
            Settings.Key.TRANSCRIPTION_TASKS_TABLE_SORT_STATE,
        ):
            self.settings.begin_group(key)
            self.settings.settings.remove("")
            self.settings.end_group()

        self.reload_column_order_from_settings()
        self.save_sort_state()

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
            file_name = self.model().data(
                self.model().index(row_index, Column.FILE.value)
            )
            url = self.model().data(self.model().index(row_index, Column.URL.value))
            selected_text += f"{file_name}{url}\n"

        selected_text = selected_text.rstrip("\n")
        QApplication.clipboard().setText(selected_text)

    def mouseDoubleClickEvent(self, event: QtGui.QMouseEvent) -> None:
        index = self.indexAt(event.pos())
        if index.isValid() and index.column() == Column.OUTPUT_FOLDER.value:
            event.accept()
            return
        if index.isValid() and index.column() == Column.NOTES.value:
            self.on_double_click(index)
            event.accept()
        else:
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
                if not model.canFetchMore():
                    break
                model.fetchMore()
                continue
            row_id = model.record(row).value("id")
            if row_id in remaining_ids:
                remaining_ids.discard(row_id)
                removed_ids.append(row_id)
                model.removeRow(row)
            row += 1
        if model.submitAll():
            for id in removed_ids:
                metadata_cache.delete_metadata(id)
                self._duration_cache.pop(id, None)

    def transcription(self, index: QModelIndex) -> Transcription:
        return Transcription.from_record(self.model().record(index.row()))

    def refresh_all(self):
        self._duration_cache.clear()
        self.model().select()

    def refresh_row(self, id: UUID, *, invalidate_duration: bool = True):
        rec_id = str(id)
        if invalidate_duration:
            self._duration_cache.pop(rec_id, None)
            for key in tuple(self._pending_durations):
                if key[0] == rec_id:
                    del self._pending_durations[key]
        for i in range(self.model().rowCount()):
            record = self.model().record(i)
            if record.value("id") == rec_id:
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
            return _("{minutes} min {seconds} sec").format(
                minutes=minutes, seconds=seconds
            )
        return _("{seconds} sec").format(seconds=seconds)

    def on_rename_action(self):
        selected_rows = self.selectionModel().selectedRows()
        if not selected_rows:
            return

        transcription = self.transcription(selected_rows[0])
        current_name = transcription.name or (
            transcription.url
            if transcription.url
            else os.path.basename(transcription.file)
            if transcription.file
            else ""
        )

        from PyQt6.QtWidgets import QInputDialog

        new_name, ok = QInputDialog.getText(
            self,
            _("Rename Transcription"),
            _("Enter new name:"),
            text=current_name,
        )

        if ok and new_name.strip():
            self.transcription_service.update_transcription_name(
                UUID(transcription.id),
                new_name.strip(),
            )
            self.refresh_all()

    def on_notes_action(self):
        selected_rows = self.selectionModel().selectedRows()
        if not selected_rows:
            return

        transcription = self.transcription(selected_rows[0])

        from PyQt6.QtWidgets import QInputDialog

        current_notes = transcription.notes or ""
        new_notes, ok = QInputDialog.getMultiLineText(
            self,
            _("Notes"),
            _("Enter some relevant notes for this transcription:"),
            text=current_notes,
        )

        if ok:
            self.transcription_service.update_transcription_notes(
                UUID(transcription.id),
                new_notes,
            )
            self.refresh_all()

    def on_restart_transcription_action(self):
        """Restart the selected failed, canceled or skipped transcriptions"""
        selected = self.selected_transcriptions()
        if not selected:
            return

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
                _("Only failed, canceled, or skipped transcriptions can be restarted."),
            )
            return

        for transcription in restartable:
            try:
                self.transcription_service.reset_transcription_for_restart(
                    UUID(transcription.id)
                )
                self._restart_transcription_task(transcription)
            except Exception as e:
                from PyQt6.QtWidgets import QMessageBox

                QMessageBox.warning(
                    self,
                    _("Error"),
                    _("Failed to restart transcription: {}").format(str(e)),
                )
        self.refresh_all()

    def _restart_transcription_task(self, transcription):
        """Create a new FileTranscriptionTask and add it to the queue worker"""
        from buzz.model_loader import ModelType, TranscriptionModel, WhisperModelSize
        from buzz.transcriber.transcriber import (
            FileTranscriptionOptions,
            FileTranscriptionTask,
            OutputFormat,
            Task,
            TranscriptionOptions,
        )

        whisper_model_size = None
        if transcription.whisper_model_size:
            try:
                whisper_model_size = WhisperModelSize(transcription.whisper_model_size)
            except ValueError:
                whisper_model_size = WhisperModelSize.TINY

        transcription_options = TranscriptionOptions(
            language=transcription.language if transcription.language else None,
            task=Task(transcription.task) if transcription.task else Task.TRANSCRIBE,
            model=TranscriptionModel(
                model_type=ModelType(transcription.model_type)
                if transcription.model_type
                else ModelType.WHISPER,
                whisper_model_size=whisper_model_size,
                hugging_face_model_id=transcription.hugging_face_model_id,
            ),
            word_level_timings=transcription.word_level_timings == 1,
            extract_speech=transcription.extract_speech == 1,
            use_default_model=bool(transcription.use_default_model),
            use_default_language=bool(transcription.use_default_language),
            initial_prompt="",
            openai_access_token="",
            enable_llm_translation=False,
            llm_prompt="",
            llm_model="",
        )

        output_formats = set()
        if transcription.export_formats:
            for format_str in transcription.export_formats.split(","):
                try:
                    output_formats.add(OutputFormat(format_str.strip()))
                except ValueError:
                    pass

        file_transcription_options = FileTranscriptionOptions(
            url=transcription.url if transcription.url else None,
            output_formats=output_formats,
        )

        model_path = transcription_options.model.get_local_model_path()
        if model_path is None:
            from buzz.model_loader import ModelDownloader

            ModelDownloader(model=transcription_options.model).run()
            model_path = transcription_options.model.get_local_model_path()

        if model_path is None:
            from PyQt6.QtWidgets import QMessageBox

            QMessageBox.warning(
                self,
                _("Error"),
                _(
                    "Could not restart transcription: model not available and could not be downloaded."
                ),
            )
            return

        task = FileTranscriptionTask(
            transcription_options=transcription_options,
            file_transcription_options=file_transcription_options,
            model_path=model_path,
            file_path=transcription.file if transcription.file else None,
            url=transcription.url if transcription.url else None,
            output_directory=transcription.output_folder
            if transcription.output_folder
            else None,
            source=FileTranscriptionTask.Source(transcription.source)
            if transcription.source
            else FileTranscriptionTask.Source.FILE_IMPORT,
            uid=UUID(transcription.id),
        )

        main_window = self.parent()
        while main_window and not hasattr(main_window, "transcriber_worker"):
            main_window = main_window.parent()

        if main_window and hasattr(main_window, "transcriber_worker"):
            main_window.transcriber_worker.add_task(task)
        else:
            from PyQt6.QtWidgets import QMessageBox

            QMessageBox.warning(
                self,
                _("Error"),
                _("Could not restart transcription: transcriber worker not found."),
            )
