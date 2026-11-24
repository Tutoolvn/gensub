from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

from PyQt6.QtCore import (
    QAbstractListModel,
    QModelIndex,
    QPointF,
    QRect,
    QRectF,
    QSize,
    Qt,
)
from PyQt6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QIcon,
    QKeySequence,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QTextLayout,
    QTextOption,
)
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QListView,
    QPushButton,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QWidget,
)

from buzz.locale import _
from buzz.widgets.theme import COLORS, format_timestamp_hms


@dataclass
class LiveSegment:
    timestamp_ms: int
    text: str
    is_pending: bool = False


class LiveTranscriptModel(QAbstractListModel):
    TIMESTAMP_ROLE = Qt.ItemDataRole.UserRole + 1
    TEXT_ROLE = Qt.ItemDataRole.UserRole + 2
    PENDING_ROLE = Qt.ItemDataRole.UserRole + 3

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._segments: List[LiveSegment] = []

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return len(self._segments)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self._segments)):
            return None
        seg = self._segments[index.row()]
        if role in (Qt.ItemDataRole.DisplayRole, self.TEXT_ROLE):
            return seg.text
        if role == self.TIMESTAMP_ROLE:
            return seg.timestamp_ms
        if role == self.PENDING_ROLE:
            return seg.is_pending
        return None

    def set_segments(self, segments: List[LiveSegment]) -> None:
        self.beginResetModel()
        self._segments = list(segments)
        self.endResetModel()

    def append_segment(self, segment: LiveSegment) -> None:
        row = len(self._segments)
        self.beginInsertRows(QModelIndex(), row, row)
        self._segments.append(segment)
        self.endInsertRows()

    def prepend_segment(self, segment: LiveSegment) -> None:
        self.beginInsertRows(QModelIndex(), 0, 0)
        self._segments.insert(0, segment)
        self.endInsertRows()

    def finalize_all(self) -> None:
        changed = False
        for seg in self._segments:
            if seg.is_pending:
                seg.is_pending = False
                changed = True
        if changed and self._segments:
            top = self.index(0, 0)
            bottom = self.index(len(self._segments) - 1, 0)
            self.dataChanged.emit(top, bottom)

    def clear(self) -> None:
        if not self._segments:
            return
        self.beginResetModel()
        self._segments.clear()
        self.endResetModel()

    def segments(self) -> List[LiveSegment]:
        return list(self._segments)

    def segment_count(self) -> int:
        return len(self._segments)

    def word_count(self) -> int:
        return sum(len(seg.text.split()) for seg in self._segments)


class LiveSegmentDelegate(QStyledItemDelegate):
    """Paints live transcript segments with left Consolas timestamps and unconfirmed styling."""

    MARGIN_X = 10
    PAD_X = 9
    PAD_Y = 8
    TIME_COL_WIDTH = 64
    COL_GAP = 11
    PENDING_TOP_GAP = 4
    BADGE_GAP = 6
    BADGE_PAD_X = 6
    BADGE_PAD_Y = 2

    def __init__(self, view: "LiveTranscriptListView") -> None:
        super().__init__(view)
        self._view = view

    def _body_font(self, base_font: QFont) -> QFont:
        font = QFont(base_font)
        font.setPixelSize(14)
        return font

    def _time_font(self) -> QFont:
        font = QFont("Consolas")
        font.setPixelSize(12)
        return font

    def _badge_font(self, base_font: QFont) -> QFont:
        font = QFont(base_font)
        font.setPixelSize(11)
        font.setWeight(QFont.Weight.DemiBold)
        return font

    def _layout_lines(
        self, text: str, font: QFont, max_width: int
    ) -> tuple[QTextLayout, float, float, float]:
        layout = QTextLayout(text, font)
        option = QTextOption(Qt.AlignmentFlag.AlignLeft)
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(option)

        fm = QFontMetrics(font)
        line_height = max(21.0, float(fm.height()) * 1.16)

        y = 0.0
        last_line_y = 0.0
        last_line_w = 0.0
        layout.beginLayout()
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(max(40, max_width))
            line.setPosition(QPointF(0.0, y))
            last_line_y = y
            last_line_w = line.naturalTextWidth()
            y += line_height
        layout.endLayout()

        if y == 0.0:
            y = line_height
        return layout, y, last_line_y, last_line_w

    def _badge_size(self, base_font: QFont) -> tuple[str, QSize]:
        label = _("Unconfirmed")
        fm = QFontMetrics(self._badge_font(base_font))
        width = fm.horizontalAdvance(label) + self.BADGE_PAD_X * 2
        height = fm.height() + self.BADGE_PAD_Y * 2
        return label, QSize(width, height)

    def _content_width(self) -> int:
        viewport_w = self._view.viewport().width() if self._view.viewport() else 660
        return max(
            120,
            viewport_w
            - (self.MARGIN_X * 2 + self.PAD_X * 2 + self.TIME_COL_WIDTH + self.COL_GAP),
        )

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:
        text = str(index.data(LiveTranscriptModel.TEXT_ROLE) or "")
        is_pending = bool(index.data(LiveTranscriptModel.PENDING_ROLE))
        viewport_w = self._view.viewport().width() if self._view.viewport() else 660
        content_w = self._content_width()

        body_font = self._body_font(option.font)
        _, total_text_h, _, last_line_w = self._layout_lines(text, body_font, content_w)

        extra_h = 0.0
        if is_pending:
            _, badge_sz = self._badge_size(option.font)
            if last_line_w + self.BADGE_GAP + badge_sz.width() > content_w:
                extra_h = badge_sz.height() + 4.0

        top_gap = self.PENDING_TOP_GAP if is_pending else 0
        bottom_pad = 4 if is_pending else 0
        height = int(round(top_gap + self.PAD_Y * 2 + total_text_h + extra_h + bottom_pad))
        return QSize(viewport_w, max(38, height))

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex,
    ) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        row = index.row()
        row_count = index.model().rowCount() if index.model() else 0
        timestamp_ms = int(index.data(LiveTranscriptModel.TIMESTAMP_ROLE) or 0)
        text = str(index.data(LiveTranscriptModel.TEXT_ROLE) or "")
        is_pending = bool(index.data(LiveTranscriptModel.PENDING_ROLE))

        painter.fillRect(option.rect, QColor(COLORS["white"]))

        card_left = option.rect.left() + self.MARGIN_X
        card_right = option.rect.right() - self.MARGIN_X
        card_top = option.rect.top() + (self.PENDING_TOP_GAP if is_pending else 0)
        card_bottom = option.rect.bottom() - (4 if is_pending else 0)
        card_rect = QRect(card_left, card_top, max(40, card_right - card_left), max(24, card_bottom - card_top))

        if is_pending:
            card_f = QRectF(card_rect).adjusted(0.5, 0.5, -0.5, -0.5)
            painter.setBrush(QColor(COLORS["pending_bg"]))
            dash_pen = QPen(QColor(COLORS["pending_border"]), 1.0, Qt.PenStyle.DashLine)
            painter.setPen(dash_pen)
            painter.drawRoundedRect(card_f, 8.0, 8.0)

            clip_path = QPainterPath()
            clip_path.addRoundedRect(card_f, 8.0, 8.0)
            painter.save()
            painter.setClipPath(clip_path)
            painter.fillRect(
                QRectF(card_rect.left(), card_rect.top(), 3.5, card_rect.height()),
                QColor(COLORS["pending_accent"]),
            )
            painter.restore()
        elif row < row_count - 1:
            painter.setPen(QPen(QColor(COLORS["segment_line"]), 1.0))
            painter.drawLine(
                card_left,
                option.rect.bottom(),
                card_right,
                option.rect.bottom(),
            )

        body_font = self._body_font(option.font)
        body_fm = QFontMetrics(body_font)
        time_font = self._time_font()
        time_fm = QFontMetrics(time_font)

        time_x = card_left + self.PAD_X + (2 if is_pending else 0)
        text_x = card_left + self.PAD_X + self.TIME_COL_WIDTH + self.COL_GAP
        content_w = max(80, card_right - self.PAD_X - text_x)
        text_y = card_top + self.PAD_Y

        # Align timestamp baseline with first line of text
        time_y = text_y + max(0, body_fm.ascent() - time_fm.ascent())
        painter.setFont(time_font)
        painter.setPen(
            QColor(COLORS["pending_time"] if is_pending else COLORS["muted"])
        )
        painter.drawText(
            QRect(time_x, time_y, self.TIME_COL_WIDTH, time_fm.height() + 2),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
            format_timestamp_hms(timestamp_ms),
        )

        # Draw wrapped paragraph text
        layout, total_h, last_line_y, last_line_w = self._layout_lines(
            text, body_font, content_w
        )
        painter.setFont(body_font)
        painter.setPen(
            QColor(COLORS["pending_text"] if is_pending else COLORS["ink"])
        )
        layout.draw(painter, QPointF(float(text_x), float(text_y)))

        if is_pending:
            badge_text, badge_sz = self._badge_size(option.font)
            if last_line_w + self.BADGE_GAP + badge_sz.width() <= content_w:
                bx = text_x + last_line_w + self.BADGE_GAP
                by = text_y + last_line_y + (body_fm.height() - badge_sz.height()) / 2.0
            else:
                bx = float(text_x)
                by = text_y + total_h + 2.0

            badge_rect = QRectF(bx, by, float(badge_sz.width()), float(badge_sz.height()))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(COLORS["peach"]))
            painter.drawRoundedRect(badge_rect, 5.0, 5.0)

            painter.setFont(self._badge_font(option.font))
            painter.setPen(QColor(COLORS["orange"]))
            painter.drawText(
                badge_rect,
                Qt.AlignmentFlag.AlignCenter,
                badge_text,
            )

        painter.restore()


class LiveTranscriptListView(QListView):
    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("liveTranscriptList")
        self.setFrameShape(QListView.Shape.NoFrame)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setUniformItemSizes(False)
        self.setSpacing(0)
        self.setViewportMargins(0, 6, 0, 6)

        self.transcript_model = LiveTranscriptModel(self)
        self.setModel(self.transcript_model)
        self.segment_delegate = LiveSegmentDelegate(self)
        self.setItemDelegate(self.segment_delegate)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.scheduleDelayedItemsLayout()

    def keyPressEvent(self, event) -> None:
        if event.matches(QKeySequence.StandardKey.Copy):
            selected = sorted(
                self.selectionModel().selectedIndexes(),
                key=lambda idx: idx.row(),
            )
            if selected:
                lines = [
                    str(idx.data(LiveTranscriptModel.TEXT_ROLE) or "").strip()
                    for idx in selected
                ]
                joined = "\n".join(line for line in lines if line)
                app = QApplication.instance()
                if joined and app is not None and app.clipboard() is not None:
                    app.clipboard().setText(joined)
                event.accept()
                return
        super().keyPressEvent(event)


class ColorSwatchButton(QPushButton):
    """Compact button with a 14x14 rounded color swatch icon matching Screen 5b."""

    def __init__(
        self,
        text: str,
        color: str = COLORS["white"],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(f" {text}", parent)
        self.setObjectName("liveColorButton")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._color = color
        self.setIconSize(QSize(14, 14))
        self.set_swatch_color(color)

    def swatch_color(self) -> str:
        return self._color

    def set_swatch_color(self, color: str) -> None:
        self._color = color
        icon = QIcon()
        for dpr in (1.0, 2.0):
            size = 14
            px = round(size * dpr)
            pm = QPixmap(px, px)
            pm.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pm)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.scale(dpr, dpr)
            painter.setBrush(QColor(color))
            border = QColor(COLORS["ink"])
            border.setAlpha(56)
            painter.setPen(QPen(border, 1.0))
            painter.drawRoundedRect(QRectF(0.5, 0.5, size - 1.0, size - 1.0), 4.0, 4.0)
            painter.end()
            pm.setDevicePixelRatio(dpr)
            icon.addPixmap(pm)
        self.setIcon(icon)
