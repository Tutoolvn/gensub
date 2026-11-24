from typing import Optional

from PyQt6 import QtGui
from PyQt6.QtCore import QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PyQt6.QtWidgets import QWidget

from buzz.locale import _
from buzz.widgets.theme import COLORS


class AudioMeterWidget(QWidget):
    stats_changed = pyqtSignal(float, int)

    current_amplitude: float
    BAR_WIDTH = 5
    BAR_HEIGHT = 10
    BAR_RADIUS = 2.5
    BAR_MIN_GAP = 4.5
    MAX_BARS = 46
    PEAK_THRESHOLD = 0.52

    SMOOTHING_FACTOR = 0.95

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setMinimumWidth(10)
        self.setFixedHeight(56)

        self.BARS_BOX_TOP = 2.0
        self.BARS_BOX_HEIGHT = 26.0
        self.BARS_PADDING_X = 8.0

        self.current_amplitude = 0.0
        self.average_amplitude = 0.0
        self.queue_size = 0

        self.MINIMUM_AMPLITUDE = 0.00005  # minimum amplitude to show the first bar
        self.AMPLITUDE_SCALE_FACTOR = 10  # scale amplitudes such that 1/scale fills all bars

        self.BAR_INACTIVE_COLOR = QColor(COLORS["meter_inactive"])
        self.BAR_ACTIVE_COLOR = QColor(COLORS["meter_active"])
        self.BAR_PEAK_COLOR = QColor(COLORS["meter_peak"])

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = self.rect()
        box_rect = QRectF(
            0.5,
            self.BARS_BOX_TOP + 0.5,
            max(2.0, rect.width() - 1.0),
            self.BARS_BOX_HEIGHT - 1.0,
        )
        painter.setBrush(QColor(COLORS["white"]))
        painter.setPen(QPen(QColor(COLORS["meter_border"]), 1.0))
        painter.drawRoundedRect(box_rect, 7.0, 7.0)

        inner_left = box_rect.left() + self.BARS_PADDING_X
        inner_width = max(0.0, box_rect.width() - 2.0 * self.BARS_PADDING_X)
        if inner_width >= self.BAR_WIDTH:
            pitch = self.BAR_WIDTH + self.BAR_MIN_GAP
            num_bars = max(1, min(self.MAX_BARS, int((inner_width + self.BAR_MIN_GAP) // pitch)))
            step = (
                (inner_width - self.BAR_WIDTH) / (num_bars - 1)
                if num_bars > 1
                else 0.0
            )
            level = max(
                0.0,
                min(
                    1.0,
                    (self.current_amplitude - self.MINIMUM_AMPLITUDE)
                    * self.AMPLITUDE_SCALE_FACTOR,
                ),
            )
            active_bars = int(round(level * num_bars))
            if level > 0.0 and active_bars == 0:
                active_bars = 1
            peak_start = int(num_bars * self.PEAK_THRESHOLD)
            bar_y = self.BARS_BOX_TOP + (self.BARS_BOX_HEIGHT - self.BAR_HEIGHT) / 2.0

            painter.setPen(Qt.PenStyle.NoPen)
            for i in range(num_bars):
                if i < active_bars:
                    color = (
                        self.BAR_PEAK_COLOR
                        if i >= peak_start
                        else self.BAR_ACTIVE_COLOR
                    )
                else:
                    color = self.BAR_INACTIVE_COLOR
                painter.setBrush(color)
                bar_x = inner_left + i * step
                painter.drawRoundedRect(
                    QRectF(bar_x, bar_y, self.BAR_WIDTH, self.BAR_HEIGHT),
                    self.BAR_RADIUS,
                    self.BAR_RADIUS,
                )

        # Stats row beneath meter box
        stats_top = int(self.BARS_BOX_TOP + self.BARS_BOX_HEIGHT + 6)
        stats_height = max(16, rect.height() - stats_top)

        label_font = QFont(self.font())
        label_font.setPixelSize(12)
        value_font = QFont(label_font)
        value_font.setWeight(QFont.Weight.DemiBold)

        label_fm = QFontMetrics(label_font)
        value_fm = QFontMetrics(value_font)

        avg_prefix = f"{_('Average volume')}: "
        avg_val = f"{self.average_amplitude:.4f}"
        queue_prefix = f"{_('Queue')}: "
        queue_val = f"{self.queue_size}"

        x = rect.left() + 1
        align = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter

        painter.setFont(label_font)
        painter.setPen(QColor(COLORS["muted"]))
        w = label_fm.horizontalAdvance(avg_prefix)
        painter.drawText(QRectF(x, stats_top, w + 2, stats_height), align, avg_prefix)
        x += w

        painter.setFont(value_font)
        painter.setPen(QColor(COLORS["stat_strong"]))
        w = value_fm.horizontalAdvance(avg_val)
        painter.drawText(QRectF(x, stats_top, w + 2, stats_height), align, avg_val)
        x += w + 14

        painter.setFont(label_font)
        painter.setPen(QColor(COLORS["muted"]))
        w = label_fm.horizontalAdvance(queue_prefix)
        painter.drawText(QRectF(x, stats_top, w + 2, stats_height), align, queue_prefix)
        x += w

        painter.setFont(value_font)
        painter.setPen(QColor(COLORS["stat_strong"]))
        w = value_fm.horizontalAdvance(queue_val)
        painter.drawText(QRectF(x, stats_top, w + 4, stats_height), align, queue_val)

        painter.end()

    def reset_amplitude(self):
        self.current_amplitude = 0.0
        self.average_amplitude = 0.0
        self.queue_size = 0
        self.stats_changed.emit(self.average_amplitude, self.queue_size)
        self.repaint()

    def update_amplitude(self, amplitude: float):
        self.current_amplitude = max(
            amplitude, self.current_amplitude * self.SMOOTHING_FACTOR
        )
        self.update()

    def update_average_amplitude(self, amplitude: float):
        self.average_amplitude = amplitude
        self.stats_changed.emit(self.average_amplitude, self.queue_size)
        self.update()

    def update_queue_size(self, size: int):
        self.queue_size = size
        self.stats_changed.emit(self.average_amplitude, self.queue_size)
        self.update()
