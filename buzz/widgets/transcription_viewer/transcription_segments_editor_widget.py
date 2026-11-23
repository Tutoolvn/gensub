import enum
import json
import logging
from dataclasses import dataclass
from typing import Optional
from uuid import UUID

from PyQt6.QtCore import (
    QEvent,
    QItemSelection,
    QItemSelectionModel,
    QModelIndex,
    QPoint,
    QRect,
    QRectF,
    QRegularExpression,
    QSize,
    Qt,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRegularExpressionValidator,
    QTextOption,
)
from PyQt6.QtSql import QSqlRecord, QSqlTableModel
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QHeaderView,
    QInputDialog,
    QLineEdit,
    QMenu,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableView,
    QTextEdit,
    QWidget,
)

from buzz.locale import _
from buzz.speaker_transcript import SPEAKER_COLORS
from buzz.transcriber.file_transcriber import to_timestamp
from buzz.translator import Translator
from buzz.widgets.theme import (
    COLORS,
    SPEAKER_BADGE_STYLES,
    format_timestamp_hms,
    svg_pixmap,
)


class Column(enum.Enum):
    ID = 0
    END = enum.auto()
    START = enum.auto()
    TEXT = enum.auto()
    TRANSLATION = enum.auto()
    TRANSCRIPTION_ID = enum.auto()
    SPEAKER = enum.auto()
    METADATA = enum.auto()


@dataclass
class ColDef:
    id: str
    header: str
    column: Column
    delegate: Optional[QStyledItemDelegate] = None


def parse_timestamp(timestamp_str: str) -> Optional[int]:
    """Parse timestamp string (HH:MM:SS.mmm) to milliseconds"""
    try:
        parts = timestamp_str.strip().split(":")

        if len(parts) == 3:
            hours = int(parts[0])
            minutes = int(parts[1])
            seconds_parts = parts[2].split(".")
        elif len(parts) == 2:
            hours = 0
            minutes = int(parts[0])
            seconds_parts = parts[1].split(".")
        elif len(parts) == 1:
            hours = 0
            minutes = 0
            seconds_parts = parts[0].split(".")
        else:
            return None

        seconds = int(seconds_parts[0])
        fraction = seconds_parts[1] if len(seconds_parts) > 1 else "0"
        milliseconds = int(fraction[:3].ljust(3, "0"))

        total_ms = hours * 3600 * 1000 + minutes * 60 * 1000 + seconds * 1000 + milliseconds
        return total_ms
    except (ValueError, IndexError):
        return None


class TimeStampLineEdit(QLineEdit):
    """Custom QLineEdit for timestamp editing with keyboard shortcuts"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._milliseconds = 0

        regex = QRegularExpression(r"^[0-9:.]*$")
        validator = QRegularExpressionValidator(regex, self)
        self.setValidator(validator)

    def set_milliseconds(self, ms: int):
        self._milliseconds = ms
        self.setText(to_timestamp(ms))

    def get_milliseconds(self) -> int:
        parsed = parse_timestamp(self.text())
        if parsed is not None:
            return parsed
        return self._milliseconds

    def keyPressEvent(self, event):
        if event.text() == "+":
            self._milliseconds += 500
            self.setText(to_timestamp(self._milliseconds))
            event.accept()
        elif event.text() == "-":
            self._milliseconds = max(0, self._milliseconds - 500)
            self.setText(to_timestamp(self._milliseconds))
            event.accept()
        else:
            super().keyPressEvent(event)

    def focusOutEvent(self, event):
        parsed = parse_timestamp(self.text())
        if parsed is not None:
            self._milliseconds = parsed
            self.setText(to_timestamp(parsed))
        else:
            self.setText(to_timestamp(self._milliseconds))
        super().focusOutEvent(event)


class TimeStampEditorDelegate(QStyledItemDelegate):
    """Delegate for editing timestamps with overlap prevention"""

    timestamp_editing = pyqtSignal(int, int, int)

    def createEditor(self, parent, option, index):
        editor = TimeStampLineEdit(parent)
        editor.textChanged.connect(lambda: self.on_editor_text_changed(editor, index))
        return editor

    def on_editor_text_changed(self, editor, index):
        new_value_ms = editor.get_milliseconds()
        self.timestamp_editing.emit(index.row(), index.column(), new_value_ms)

    def setEditorData(self, editor, index):
        value = index.model().data(index, Qt.ItemDataRole.EditRole)
        if value is not None:
            editor.set_milliseconds(value)

    def setModelData(self, editor, model, index):
        new_value_ms = editor.get_milliseconds()
        current_row = index.row()
        column = index.column()

        start_col = Column.START.value
        end_col = Column.END.value

        if column == start_col:
            end_time_ms = model.record(current_row).value("end_time")
            if end_time_ms is None:
                logging.warning("End time is None, cannot validate")
                return
            if new_value_ms >= end_time_ms:
                logging.warning(
                    f"Start time ({new_value_ms}) must be less than end time ({end_time_ms})"
                )
                return
            if current_row > 0:
                prev_start_time_ms = model.record(current_row - 1).value("start_time")
                prev_end_time_ms = model.record(current_row - 1).value("end_time")
                if prev_end_time_ms is not None and new_value_ms < prev_end_time_ms:
                    if new_value_ms <= prev_start_time_ms:
                        logging.warning(
                            f"Start time ({new_value_ms}) must be greater than "
                            f"previous segment's start time ({prev_start_time_ms})"
                        )
                        return
                    model.setData(model.index(current_row - 1, end_col), new_value_ms)

        elif column == end_col:
            start_time_ms = model.record(current_row).value("start_time")
            if start_time_ms is None:
                logging.warning("Start time is None, cannot validate")
                return
            if new_value_ms <= start_time_ms:
                logging.warning(
                    f"End time ({new_value_ms}) must be greater than start time ({start_time_ms})"
                )
                return
            if current_row < model.rowCount() - 1:
                next_start_time_ms = model.record(current_row + 1).value("start_time")
                next_end_time_ms = model.record(current_row + 1).value("end_time")
                if next_start_time_ms is not None and new_value_ms > next_start_time_ms:
                    if new_value_ms >= next_end_time_ms:
                        logging.warning(
                            f"End time ({new_value_ms}) must be less than "
                            f"next segment's end time ({next_end_time_ms})"
                        )
                        return
                    model.setData(model.index(current_row + 1, start_col), new_value_ms)

        model.setData(index, new_value_ms)

    def displayText(self, value, locale):
        return to_timestamp(value)


class CustomTextEdit(QTextEdit):
    """Custom QTextEdit that handles Tab/Enter/Esc keys to save and close editor"""

    def __init__(self, parent=None):
        super().__init__(parent)

    def keyPressEvent(self, event):
        if event.key() in (
            Qt.Key.Key_Tab,
            Qt.Key.Key_Return,
            Qt.Key.Key_Enter,
            Qt.Key.Key_Escape,
        ):
            self.clearFocus()
            event.accept()
        else:
            super().keyPressEvent(event)


class WordWrapDelegate(QStyledItemDelegate):
    def createEditor(self, parent, option, index):
        editor = CustomTextEdit(parent)
        editor.setWordWrapMode(QTextOption.WrapMode.WordWrap)
        editor.setAcceptRichText(False)
        editor.setTabChangesFocus(True)
        return editor

    def setModelData(self, editor, model, index):
        model.setData(index, editor.toPlainText())


class SpeakerDelegate(QStyledItemDelegate):
    """Editable speaker selector with a visible, accessible color marker."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.speakers: list[str] = []
        self.colors: dict[str, QColor] = {}

    def set_speakers(self, speakers: list[str]):
        self.speakers = speakers
        self.colors = {
            speaker: QColor(SPEAKER_COLORS[index % len(SPEAKER_COLORS)])
            for index, speaker in enumerate(speakers)
        }

    def createEditor(self, parent, option, index):
        editor = QComboBox(parent)
        editor.setEditable(True)
        editor.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        editor.addItem(_("Unassigned"), "")
        for speaker in self.speakers:
            editor.addItem(speaker, speaker)
        editor.setToolTip(
            _("Choose an identified speaker or type a new speaker name.")
        )
        return editor

    def setEditorData(self, editor, index):
        speaker = (index.data(Qt.ItemDataRole.EditRole) or "").strip()
        speaker_index = editor.findData(speaker)
        if speaker_index >= 0:
            editor.setCurrentIndex(speaker_index)
        else:
            editor.setEditText(speaker)

    def setModelData(self, editor, model, index):
        current_index = editor.currentIndex()
        if (
            current_index >= 0
            and editor.currentText() == editor.itemText(current_index)
        ):
            speaker = editor.itemData(current_index) or ""
        else:
            speaker = editor.currentText().strip()
        model.setData(index, speaker)

    def paint(self, painter, option, index):
        speaker = (index.data(Qt.ItemDataRole.EditRole) or "").strip()
        styled_option = QStyleOptionViewItem(option)
        self.initStyleOption(styled_option, index)
        styled_option.text = speaker or _("Unassigned")

        if speaker:
            pixmap = QPixmap(12, 12)
            pixmap.fill(Qt.GlobalColor.transparent)
            icon_painter = QPainter(pixmap)
            icon_painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            icon_painter.setBrush(self.colors.get(speaker, QColor(SPEAKER_COLORS[0])))
            icon_painter.setPen(Qt.PenStyle.NoPen)
            icon_painter.drawEllipse(1, 1, 10, 10)
            icon_painter.end()
            styled_option.icon = QIcon(pixmap)
            styled_option.decorationSize = QSize(12, 12)

        style = (
            styled_option.widget.style()
            if styled_option.widget is not None
            else QApplication.style()
        )
        style.drawControl(
            QStyle.ControlElement.CE_ItemViewItem,
            styled_option,
            painter,
            styled_option.widget,
        )


class TranscriptSegmentCardDelegate(QStyledItemDelegate):
    """Paints each transcript segment as a Gen✓Sub review row (Screen 4)."""

    TIME_COL_WIDTH = 92
    TIME_BTN_WIDTH = 86
    TIME_BTN_HEIGHT = 34
    PAD_X = 8
    PAD_Y = 4

    def __init__(self, table: "TranscriptionSegmentsEditorWidget"):
        super().__init__(table)
        self._table = table
        self.active_row: int = -1
        self.is_playing: bool = False
        self.hovered_time_row: int = -1
        self._speaker_fg: dict[str, str] = {}

    def set_speakers(self, speakers: list[str]) -> None:
        self._speaker_fg = {
            speaker: SPEAKER_BADGE_STYLES[i % len(SPEAKER_BADGE_STYLES)][0]
            for i, speaker in enumerate(speakers)
        }

    def set_active_row(self, row: int, is_playing: Optional[bool] = None) -> None:
        changed = self.active_row != row
        self.active_row = row
        if is_playing is not None and self.is_playing != is_playing:
            self.is_playing = is_playing
            changed = True
        if changed:
            self._table.viewport().update()

    def set_hovered_time_row(self, row: int) -> None:
        if self.hovered_time_row != row:
            self.hovered_time_row = row
            self._table.viewport().update()

    def time_button_rect(self, cell_rect: QRect) -> QRect:
        card = cell_rect.adjusted(self.PAD_X, self.PAD_Y, -self.PAD_X, -self.PAD_Y)
        return QRect(
            card.left() + 8,
            card.top() + 9,
            self.TIME_BTN_WIDTH,
            self.TIME_BTN_HEIGHT,
        )

    def _text_rect(self, cell_rect: QRect, has_header_row: bool) -> QRect:
        card = cell_rect.adjusted(self.PAD_X, self.PAD_Y, -self.PAD_X, -self.PAD_Y)
        left = card.left() + 8 + self.TIME_COL_WIDTH + 7
        top = card.top() + 9 + (20 if has_header_row else 0)
        return QRect(left, top, max(60, card.right() - left - 12), max(24, card.bottom() - top - 8))

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:
        model = index.model()
        record = model.record(index.row())
        text = (record.value("text") or "").strip()
        translation = (record.value("translation") or "").strip()
        speaker = (record.value("speaker") or "").strip()

        viewport_w = self._table.viewport().width() if self._table.viewport() else 600
        text_w = max(140, viewport_w - (self.PAD_X * 2 + 8 + self.TIME_COL_WIDTH + 7 + 16))

        body_font = QFont(option.font)
        body_font.setPixelSize(15)
        body_fm = QFontMetrics(body_font)
        body_bounds = body_fm.boundingRect(
            0, 0, text_w, 10000, Qt.TextFlag.TextWordWrap, text or " "
        )

        height = self.PAD_Y * 2 + 18 + body_bounds.height()
        if speaker or index.row() == self.active_row:
            height += 20
        if translation:
            tr_font = QFont(option.font)
            tr_font.setPixelSize(13)
            tr_fm = QFontMetrics(tr_font)
            tr_bounds = tr_fm.boundingRect(
                0, 0, text_w, 10000, Qt.TextFlag.TextWordWrap, translation
            )
            height += 6 + tr_bounds.height()

        return QSize(viewport_w, max(76, height + 6))

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        row = index.row()
        record = index.model().record(row)
        start_ms = int(record.value("start_time") or 0)
        text = (record.value("text") or "").strip()
        translation = (record.value("translation") or "").strip()
        speaker = (record.value("speaker") or "").strip()
        is_active = row == self.active_row
        is_selected = bool(option.state & QStyle.StateFlag.State_Selected)

        painter.fillRect(option.rect, QColor(COLORS["white"]))
        card = option.rect.adjusted(self.PAD_X, self.PAD_Y, -self.PAD_X, -self.PAD_Y)

        if is_active or is_selected:
            card_f = QRectF(card).adjusted(0.5, 0.5, -0.5, -0.5)
            painter.setBrush(QColor(COLORS["active_segment_bg" if is_active else "mint"]))
            border = "active_segment_bar" if is_selected else "active_segment_border"
            painter.setPen(QPen(QColor(COLORS[border]), 1.0))
            painter.drawRoundedRect(card_f, 8.0, 8.0)

        if is_active:
            # Left 3px accent bar clipped cleanly to the rounded card left edge
            clip_path = QPainterPath()
            clip_path.addRoundedRect(card_f, 8.0, 8.0)
            painter.save()
            painter.setClipPath(clip_path)
            painter.fillRect(
                QRectF(card.left(), card.top(), 3.0, card.height()),
                QColor(COLORS["active_segment_bar"]),
            )
            painter.restore()
        elif not is_selected:
            if row < index.model().rowCount() - 1:
                painter.setPen(QPen(QColor(COLORS["segment_line"]), 1.0))
                painter.drawLine(card.left(), option.rect.bottom(), card.right(), option.rect.bottom())

        # Timestamp pill button
        time_rect = self.time_button_rect(option.rect)
        time_hovered = row == self.hovered_time_row
        if is_active or time_hovered:
            time_bg = QColor(COLORS["active_time_bg"])
            time_border = QColor(
                COLORS["time_hover_border" if time_hovered else "active_time_border"]
            )
        else:
            time_bg = QColor(COLORS["time_bg"])
            time_border = QColor(COLORS["time_border"])

        painter.setBrush(time_bg)
        painter.setPen(QPen(time_border, 1.0))
        painter.drawRoundedRect(QRectF(time_rect).adjusted(0.5, 0.5, -0.5, -0.5), 7.0, 7.0)

        play_pm = svg_pixmap("play", COLORS["green"], 12)
        painter.drawPixmap(
            time_rect.left() + 8,
            time_rect.top() + (time_rect.height() - 12) // 2,
            play_pm,
        )

        mono_font = QFont("Consolas")
        mono_font.setPixelSize(12)
        painter.setFont(mono_font)
        painter.setPen(QColor(COLORS["green"]))
        painter.drawText(
            QRect(time_rect.left() + 23, time_rect.top(), time_rect.width() - 26, time_rect.height()),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            format_timestamp_hms(start_ms),
        )

        # Right column: speaker / "Playing" row + body text + optional translation
        content_left = card.left() + 8 + self.TIME_COL_WIDTH + 7
        content_right = card.right() - 10
        content_w = max(60, content_right - content_left)
        y = card.top() + 9

        has_header = bool(speaker) or is_active
        if has_header:
            header_font = QFont(option.font)
            header_font.setPixelSize(12)
            header_font.setWeight(QFont.Weight.Bold)
            header_fm = QFontMetrics(header_font)
            painter.setFont(header_font)

            if speaker:
                fg = self._speaker_fg.get(speaker, COLORS["green"])
                painter.setPen(QColor(fg))
                painter.drawText(
                    QRect(content_left, y, content_w - 100, header_fm.height()),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    speaker,
                )

            if is_active:
                now_label = _("Playing") if self.is_playing else _("Selected segment")
                now_w = header_fm.horizontalAdvance(now_label)
                wave_pm = svg_pixmap("wave", COLORS["green"], 15)
                wave_x = content_right - now_w - 20
                painter.drawPixmap(
                    wave_x,
                    y + (header_fm.height() - 15) // 2,
                    wave_pm,
                )
                painter.setPen(QColor(COLORS["green"]))
                painter.drawText(
                    QRect(content_right - now_w - 2, y, now_w + 2, header_fm.height()),
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                    now_label,
                )

            y += header_fm.height() + 4

        body_font = QFont(option.font)
        body_font.setPixelSize(15)
        body_fm = QFontMetrics(body_font)
        painter.setFont(body_font)
        painter.setPen(QColor(COLORS["ink"]))
        body_rect = QRect(content_left, y, content_w, max(20, card.bottom() - y - 6))
        painter.drawText(body_rect, Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, text)

        if translation:
            body_used = body_fm.boundingRect(
                0, 0, content_w, 10000, Qt.TextFlag.TextWordWrap, text or " "
            ).height()
            tr_y = y + body_used + 5
            tr_font = QFont(option.font)
            tr_font.setPixelSize(13)
            tr_font.setItalic(True)
            painter.setFont(tr_font)
            painter.setPen(QColor(COLORS["muted"]))
            painter.drawText(
                QRect(content_left, tr_y, content_w, max(16, card.bottom() - tr_y - 4)),
                Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                translation,
            )

        painter.restore()

    def createEditor(self, parent, option, index):
        editor = CustomTextEdit(parent)
        editor.setWordWrapMode(QTextOption.WrapMode.WordWrap)
        editor.setAcceptRichText(False)
        editor.setTabChangesFocus(True)
        return editor

    def setEditorData(self, editor, index):
        editor.setPlainText(str(index.data(Qt.ItemDataRole.EditRole) or ""))

    def setModelData(self, editor, model, index):
        model.setData(index, editor.toPlainText())

    def updateEditorGeometry(self, editor, option, index):
        record = index.model().record(index.row())
        has_header = bool((record.value("speaker") or "").strip()) or index.row() == self.active_row
        editor.setGeometry(self._text_rect(option.rect, has_header))

    def editorEvent(self, event, model, option, index) -> bool:
        if (
            event.type() == QEvent.Type.MouseButtonRelease
            and event.button() == Qt.MouseButton.LeftButton
        ):
            pos = event.position().toPoint()
            if self.time_button_rect(option.rect).contains(pos):
                start_ms = int(model.record(index.row()).value("start_time") or 0)
                self._table.timestamp_clicked.emit(index.row(), start_ms)
                return True
        return False


class TranscriptionSegmentModel(QSqlTableModel):
    def __init__(self, transcription_id: UUID):
        super().__init__()
        self.setTable("transcription_segment")
        self.setEditStrategy(QSqlTableModel.EditStrategy.OnFieldChange)
        self.setFilter(f"transcription_id = '{transcription_id}'")

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if index.isValid() and role == Qt.ItemDataRole.ToolTipRole:
            metadata = self._metadata(index.row())
            if metadata:
                return "\n".join(f"{key}: {value}" for key, value in metadata)

        return super().data(index, role)

    def _metadata(self, row: int) -> list[tuple[str, str]]:
        """Return the segment metadata as a flat list of key-value pairs."""
        raw_metadata = self.record(row).value("metadata")
        if not raw_metadata:
            return []

        try:
            metadata = json.loads(raw_metadata)
        except (TypeError, json.JSONDecodeError):
            return []

        if not isinstance(metadata, list):
            return []

        pairs = []
        for entry in metadata:
            if not isinstance(entry, dict):
                continue
            for key, value in entry.items():
                key = str(key).strip()
                value = str(value).strip()
                if key:
                    pairs.append((key, value))
        return pairs


class TranscriptionSegmentsEditorWidget(QTableView):
    PARENT_PADDINGS = 40
    SPEAKER_COLUMN_WIDTH = 160
    segment_selected = pyqtSignal(QSqlRecord)
    timestamp_being_edited = pyqtSignal(int, int, int)
    speakers_changed = pyqtSignal(list)
    timestamp_clicked = pyqtSignal(int, int)  # (row, start_ms)

    _segments_cache: list[QSqlRecord] | None = None

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            current_index = self.currentIndex()
            if current_index.isValid() and not self.state() == QAbstractItemView.State.EditingState:
                self.edit(current_index)
                event.accept()
                return
        super().keyPressEvent(event)

    def __init__(
        self,
        transcription_id: UUID,
        translator: Translator,
        parent: Optional[QWidget],
        card_mode: bool = False,
    ):
        super().__init__(parent)

        self.card_mode = card_mode
        self._last_highlighted_row = -1
        self._bulk_updating_speakers = False
        self.has_speakers = False
        self.translator = translator
        self.translator.translation.connect(self.update_translation)

        model = TranscriptionSegmentModel(transcription_id=transcription_id)
        self.setModel(model)

        timestamp_editor_delegate = TimeStampEditorDelegate()
        timestamp_editor_delegate.timestamp_editing.connect(
            self.timestamp_being_edited.emit
        )

        word_wrap_delegate = WordWrapDelegate()
        self.speaker_delegate = SpeakerDelegate(self)
        self.card_delegate: Optional[TranscriptSegmentCardDelegate] = (
            TranscriptSegmentCardDelegate(self) if card_mode else None
        )

        self.column_definitions: list[ColDef] = [
            ColDef("start", _("Start"), Column.START, delegate=timestamp_editor_delegate),
            ColDef("end", _("End"), Column.END, delegate=timestamp_editor_delegate),
            ColDef("speaker", _("Speaker"), Column.SPEAKER, delegate=self.speaker_delegate),
            ColDef(
                "text",
                _("Text"),
                Column.TEXT,
                delegate=word_wrap_delegate,
            ),
            ColDef(
                "translation",
                _("Translation"),
                Column.TRANSLATION,
                delegate=word_wrap_delegate,
            ),
        ]

        for i in range(model.columnCount()):
            self.hideColumn(i)

        for definition in self.column_definitions:
            model.setHeaderData(
                definition.column.value, Qt.Orientation.Horizontal, definition.header
            )
            self.setItemDelegateForColumn(definition.column.value, definition.delegate)
        model.setHeaderData(
            Column.SPEAKER.value,
            Qt.Orientation.Horizontal,
            _(
                "Double-click to edit. Select multiple rows and right-click "
                "to assign speakers."
            ),
            Qt.ItemDataRole.ToolTipRole,
        )

        self.verticalHeader().hide()
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QTableView.SelectionMode.ExtendedSelection)
        self.setEditTriggers(
            QAbstractItemView.EditTrigger.EditKeyPressed
            | QAbstractItemView.EditTrigger.DoubleClicked
        )
        self.selectionModel().selectionChanged.connect(self.on_selection_changed)
        model.select()
        model.rowsInserted.connect(self.init_row_height)
        model.dataChanged.connect(self._invalidate_segments_cache)
        model.dataChanged.connect(self._on_model_data_changed)
        model.modelReset.connect(self._invalidate_segments_cache)

        self.has_translations = self.has_non_empty_translation()

        header = self.horizontalHeader()
        header.swapSections(1, 2)
        header.moveSection(
            header.visualIndex(Column.SPEAKER.value),
            header.visualIndex(Column.TEXT.value),
        )
        self.set_card_mode(card_mode)

        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_context_menu)

        self._refresh_speakers()
        self.setWordWrap(True)

    def set_card_mode(self, enabled: bool) -> None:
        self.card_mode = enabled
        self.setObjectName("transcriptCardView" if enabled else "")
        header = self.horizontalHeader()
        header.setVisible(not enabled)
        header.setSectionResizeMode(
            Column.TEXT.value,
            QHeaderView.ResizeMode.Stretch if enabled else QHeaderView.ResizeMode.Interactive,
        )
        for definition in self.column_definitions:
            column = definition.column
            self.setColumnHidden(column.value, enabled and column != Column.TEXT)
            delegate = self.card_delegate if enabled and column == Column.TEXT else definition.delegate
            self.setItemDelegateForColumn(column.value, delegate)

        self.setShowGrid(not enabled)
        self.setFrameShape(QTableView.Shape.NoFrame if enabled else QTableView.Shape.StyledPanel)
        self.setAlternatingRowColors(not enabled)
        self.setVerticalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel
            if enabled
            else QAbstractItemView.ScrollMode.ScrollPerItem
        )
        self.setMouseTracking(enabled)
        self.style().unpolish(self)
        self.style().polish(self)

        if enabled:
            current = self.currentIndex()
            if current.isValid():
                self.selectionModel().setCurrentIndex(
                    current.siblingAtColumn(Column.TEXT.value),
                    QItemSelectionModel.SelectionFlag.NoUpdate,
                )
        else:
            self.setColumnWidth(Column.START.value, 120)
            self.setColumnWidth(Column.END.value, 120)
            self.setColumnHidden(Column.SPEAKER.value, not self.has_speakers)
            if self.has_speakers:
                self.setColumnWidth(Column.SPEAKER.value, self.SPEAKER_COLUMN_WIDTH)
            self._resize_text_columns()
        self.init_row_height()

    def set_active_segment_row(self, row: int, is_playing: Optional[bool] = None) -> None:
        if self.card_delegate is not None:
            self.card_delegate.set_active_row(row, is_playing)
            if 0 <= row < self.model().rowCount():
                self.resizeRowToContents(row)

    def apply_segment_filter(
        self, speaker: Optional[str] = None, query: str = ""
    ) -> int:
        self._fetch_all_rows()
        q = query.strip().casefold()
        shown = 0
        selection = self.selectionModel()
        selected_rows = {index.row(): index for index in selection.selectedRows()}
        hidden_selection = QItemSelection()
        for row in range(self.model().rowCount()):
            record = self.model().record(row)
            row_speaker = (record.value("speaker") or "").strip()
            text = (record.value("text") or "").casefold()
            translation = (record.value("translation") or "").casefold()

            matches_speaker = speaker is None or row_speaker == speaker
            matches_query = (
                not q
                or q in text
                or q in translation
                or q in row_speaker.casefold()
            )
            visible = matches_speaker and matches_query
            self.setRowHidden(row, not visible)
            if visible:
                shown += 1
            elif row in selected_rows:
                index = selected_rows[row]
                hidden_selection.select(index, index)
        if not hidden_selection.isEmpty():
            selection.select(
                hidden_selection,
                QItemSelectionModel.SelectionFlag.Deselect | QItemSelectionModel.SelectionFlag.Rows,
            )
        if self.currentIndex().isValid() and self.isRowHidden(self.currentIndex().row()):
            selection.clearCurrentIndex()
        return shown

    def mouseMoveEvent(self, event) -> None:
        if self.card_mode:
            pos = event.position().toPoint()
            index = self.indexAt(pos)
            if index.isValid():
                time_rect = self.card_delegate.time_button_rect(self.visualRect(index))
                if time_rect.contains(pos):
                    self.card_delegate.set_hovered_time_row(index.row())
                    self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
                else:
                    self.card_delegate.set_hovered_time_row(-1)
                    self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
            else:
                self.card_delegate.set_hovered_time_row(-1)
                self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        if self.card_delegate is not None:
            self.card_delegate.set_hovered_time_row(-1)
            self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        super().leaveEvent(event)

    def init_row_height(self):
        if self.card_mode:
            self.resizeRowsToContents()
            return
        font_metrics = QFontMetrics(self.font())
        max_row_height = font_metrics.height() * 4
        row_count = self.model().rowCount()

        for row in range(row_count):
            self.setRowHeight(row, max_row_height)

    def has_non_empty_translation(self) -> bool:
        for i in range(self.model().rowCount()):
            if (self.model().record(i).value("translation") or "").strip():
                return True
        return False

    def resizeEvent(self, event):
        if event is not None:
            super().resizeEvent(event)
        if self.card_mode:
            self.resizeRowsToContents()
            return
        self._resize_text_columns()

    def _resize_text_columns(self):
        show_translation = self.has_translations or self.card_delegate is not None
        self.setColumnHidden(Column.TRANSLATION.value, not show_translation)
        text_column_count = 2 if show_translation else 1

        fixed_column_widths = (
            self.columnWidth(Column.START.value)
            + self.columnWidth(Column.END.value)
        )
        if self.has_speakers:
            fixed_column_widths += self.columnWidth(Column.SPEAKER.value)
        text_column_width = int(
            (self.viewport().width() - self.PARENT_PADDINGS - fixed_column_widths)
            / text_column_count
        )

        self.setColumnWidth(Column.TEXT.value, text_column_width)
        self.setColumnWidth(Column.TRANSLATION.value, text_column_width)

    def update_translation(self, translation: str, segment_id: Optional[int] = None):
        self.has_translations = True
        if not self.card_mode:
            self.resizeEvent(None)

        for row in range(self.model().rowCount()):
            if self.model().record(row).value("id") == segment_id:
                self.model().setData(
                    self.model().index(row, Column.TRANSLATION.value), translation
                )
                if self.card_mode:
                    self.resizeRowToContents(row)
                break

    def on_selection_changed(
        self, selected: QItemSelection, _deselected: QItemSelection
    ):
        if selected.indexes():
            self.segment_selected.emit(self.segment(selected.indexes()[0]))

    def segment(self, index: QModelIndex) -> QSqlRecord:
        return self.model().record(index.row())

    def _fetch_all_rows(self):
        model = self.model()
        root = QModelIndex()
        while model.canFetchMore(root):
            model.fetchMore(root)

    def _invalidate_segments_cache(self):
        self._segments_cache = None

    def _on_model_data_changed(self, top_left, bottom_right, roles=None):
        if (
            not self._bulk_updating_speakers
            and top_left.column() <= Column.SPEAKER.value <= bottom_right.column()
        ):
            self._refresh_speakers()
        if self.card_mode:
            self.resizeRowsToContents()

    def speaker_names(self) -> list[str]:
        names = []
        for segment in self.segments():
            speaker = (segment.value("speaker") or "").strip()
            if speaker and speaker not in names:
                names.append(speaker)
        return names

    def _refresh_speakers(self):
        self._invalidate_segments_cache()
        speakers = self.speaker_names()
        self.speaker_delegate.set_speakers(speakers)
        if self.card_delegate is not None:
            self.card_delegate.set_speakers(speakers)
        self.has_speakers = bool(speakers)
        self._update_speaker_column_visibility()
        self.viewport().update()
        self.speakers_changed.emit(speakers)

    def _update_speaker_column_visibility(self):
        if self.card_mode:
            self.resizeRowsToContents()
            return
        if self.has_speakers:
            if not self.isColumnHidden(Column.SPEAKER.value):
                return
            self.showColumn(Column.SPEAKER.value)
            self.setColumnWidth(Column.SPEAKER.value, self.SPEAKER_COLUMN_WIDTH)
        elif not self.isColumnHidden(Column.SPEAKER.value):
            self.hideColumn(Column.SPEAKER.value)
        else:
            return

        if self.parent() is not None:
            self.resizeEvent(None)

    def selected_rows(self) -> list[int]:
        return sorted(
            index.row() for index in self.selectionModel().selectedRows()
            if not self.isRowHidden(index.row())
        )

    def assign_speaker_to_rows(self, rows: list[int], speaker: str):
        speaker = speaker.strip()
        model = self.model()
        self._bulk_updating_speakers = True
        try:
            for row in sorted(set(rows)):
                if 0 <= row < model.rowCount() and not self.isRowHidden(row):
                    model.setData(model.index(row, Column.SPEAKER.value), speaker)
            model.submitAll()
        finally:
            self._bulk_updating_speakers = False
        self._refresh_speakers()

    def _show_context_menu(self, position):
        index = self.indexAt(position)
        if index.isValid() and index.row() not in self.selected_rows():
            self.clearSelection()
            self.selectRow(index.row())

        rows = self.selected_rows()
        menu = QMenu(self)
        assign_menu = menu.addMenu(_("Assign Speaker"))
        assign_menu.setEnabled(bool(rows))

        unassigned_action = assign_menu.addAction(_("Unassigned"))
        unassigned_action.triggered.connect(
            lambda: self.assign_speaker_to_rows(rows, "")
        )
        if self.speaker_names():
            assign_menu.addSeparator()
        for speaker in self.speaker_names():
            action = assign_menu.addAction(speaker)
            action.triggered.connect(
                lambda checked=False, name=speaker: self.assign_speaker_to_rows(
                    rows, name
                )
            )
        assign_menu.addSeparator()
        new_speaker_action = assign_menu.addAction(_("New Speaker…"))
        new_speaker_action.triggered.connect(lambda: self._assign_new_speaker(rows))

        menu.exec(self.viewport().mapToGlobal(position))

    def _assign_new_speaker(self, rows: list[int]):
        speaker, accepted = QInputDialog.getText(
            self,
            _("New Speaker"),
            _("Speaker name:"),
        )
        if accepted and speaker.strip():
            self.assign_speaker_to_rows(rows, speaker)

    def segments(self) -> list[QSqlRecord]:
        if self._segments_cache is not None:
            return self._segments_cache
        self._fetch_all_rows()
        self._segments_cache = [
            self.model().record(i) for i in range(self.model().rowCount())
        ]
        return self._segments_cache

    def find_segment_index_at(self, position_ms: int) -> int:
        """Binary search for the segment containing position_ms. Returns -1 if not found."""
        segs = self.segments()
        lo, hi = 0, len(segs) - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            start = segs[mid].value("start_time")
            end = segs[mid].value("end_time")
            if start <= position_ms < end:
                return mid
            elif position_ms < start:
                hi = mid - 1
            else:
                lo = mid + 1
        return -1

    def find_segment_row_by_id(self, segment_id) -> int:
        for i, seg in enumerate(self.segments()):
            if seg.value("id") == segment_id:
                return i
        return -1

    def highlight_and_scroll_to_row(self, row_index: int):
        """Highlight a specific row and scroll it into view"""
        if 0 <= row_index < self.model().rowCount() and not self.isRowHidden(row_index):
            if self._last_highlighted_row != row_index:
                if not self.card_mode:
                    self.setFocus()
                self._last_highlighted_row = row_index

            self.selectRow(row_index)
            if self.card_mode:
                self.set_active_segment_row(row_index)
            col = Column.TEXT.value if self.card_mode else 0
            model_index = self.model().index(row_index, col)
            self.scrollTo(model_index, QAbstractItemView.ScrollHint.PositionAtCenter)
