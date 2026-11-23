from __future__ import annotations

from typing import Optional, Sequence

import numpy as np
from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QMouseEvent, QPainter, QPen
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from buzz.widgets.theme import COLORS, format_duration_short

# 121 normalized amplitudes matching the approved Gen✓Sub mockup envelope
_DEFAULT_AMPLITUDES: tuple[float, ...] = (
    0.10, 0.15, 0.12, 0.10, 0.15, 0.12, 0.25, 0.48, 0.38, 0.25,
    0.50, 0.38, 0.38, 0.73, 0.58, 0.40, 0.75, 0.33, 0.25, 0.18,
    0.33, 0.25, 0.18, 0.75, 0.55, 0.38, 0.78, 0.60, 0.35, 0.70,
    0.53, 0.38, 0.73, 0.58, 0.18, 0.28, 0.23, 0.18, 0.12, 0.23,
    0.38, 0.25, 0.55, 0.40, 0.28, 0.90, 0.68, 0.45, 0.93, 0.70,
    0.50, 0.43, 0.35, 0.25, 0.45, 0.35, 0.45, 0.28, 0.63, 0.48,
    0.30, 0.68, 0.20, 0.15, 0.28, 0.23, 0.18, 0.28, 0.53, 0.38,
    0.73, 0.58, 0.40, 1.00, 0.78, 0.55, 0.35, 0.83, 0.60, 0.23,
    0.45, 0.35, 0.25, 0.48, 0.20, 0.15, 0.25, 0.20, 0.18, 0.28,
    0.53, 0.38, 0.70, 0.55, 0.40, 0.25, 0.70, 0.53, 0.33, 0.73,
    0.55, 0.23, 0.43, 0.33, 0.25, 0.45, 0.35, 0.48, 0.93, 0.70,
    0.50, 0.95, 0.45, 0.35, 0.23, 0.48, 0.35, 0.25, 0.15, 0.12,
    0.10,
)


class _WaveformCanvas(QWidget):
    seek_requested = pyqtSignal(int)
    scrubbing_changed = pyqtSignal(bool)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._bars: list[float] = list(_DEFAULT_AMPLITUDES)
        self._duration_ms = 0
        self._position_ms = 0
        self._dragging = False
        self.setFixedHeight(49)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_duration_ms(self, duration_ms: int) -> None:
        self._duration_ms = max(0, int(duration_ms))
        self.update()

    def set_position_ms(self, position_ms: int) -> None:
        self._position_ms = max(0, int(position_ms))
        self.update()

    def set_bars(self, bars: Sequence[float]) -> None:
        if bars:
            self._bars = [max(0.08, min(1.0, float(v))) for v in bars]
        else:
            self._bars = list(_DEFAULT_AMPLITUDES)
        self.update()

    def _fraction(self) -> float:
        if self._duration_ms <= 0:
            return 0.0
        return max(0.0, min(1.0, self._position_ms / self._duration_ms))

    def _pos_for_x(self, x: float) -> int:
        width = max(1.0, float(self.width() - 2))
        ratio = max(0.0, min(1.0, (x - 1.0) / width))
        return int(round(ratio * self._duration_ms))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._duration_ms > 0:
            self._dragging = True
            self.scrubbing_changed.emit(True)
            pos = self._pos_for_x(event.position().x())
            self._position_ms = pos
            self.update()
            self.seek_requested.emit(pos)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._dragging and self._duration_ms > 0:
            pos = self._pos_for_x(event.position().x())
            self._position_ms = pos
            self.update()
            self.seek_requested.emit(pos)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._dragging:
            self._dragging = False
            self.scrubbing_changed.emit(False)
            if self._duration_ms > 0:
                pos = self._pos_for_x(event.position().x())
                self._position_ms = pos
                self.update()
                self.seek_requested.emit(pos)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        painter.setBrush(QColor(COLORS["white"]))
        painter.setPen(QPen(QColor(COLORS["player_border"]), 1.0))
        painter.drawRoundedRect(rect, 7.0, 7.0)

        inner_left = 4.0
        inner_right = max(inner_left + 1.0, self.width() - 4.0)
        inner_width = inner_right - inner_left
        mid_y = self.height() / 2.0
        max_half_h = (self.height() - 10.0) / 2.0

        fraction = self._fraction()
        cursor_x = inner_left + fraction * inner_width

        count = len(self._bars)
        played_pen = QPen(QColor(COLORS["wave_played"]), 2.15)
        played_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        unplayed_pen = QPen(QColor(COLORS["wave_unplayed"]), 2.15)
        unplayed_pen.setCapStyle(Qt.PenCapStyle.RoundCap)

        if count > 0:
            step = inner_width / count
            for i, amp in enumerate(self._bars):
                x = inner_left + (i + 0.5) * step
                half_h = max(2.0, amp * max_half_h)
                painter.setPen(played_pen if x <= cursor_x else unplayed_pen)
                painter.drawLine(QPointF(x, mid_y - half_h), QPointF(x, mid_y + half_h))

        # Terracotta playhead cursor
        if self._duration_ms > 0:
            painter.fillRect(
                QRectF(cursor_x - 1.0, 1.0, 2.0, self.height() - 2.0),
                QColor(COLORS["orange"]),
            )

        painter.end()


class WaveformSeekBar(QWidget):
    """QPainter waveform seek bar with 5 aligned time axis ticks below."""

    seek_requested = pyqtSignal(int)
    scrubbing_changed = pyqtSignal(bool)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._duration_ms = 0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        self.canvas = _WaveformCanvas(self)
        self.canvas.seek_requested.connect(self.seek_requested)
        self.canvas.scrubbing_changed.connect(self.scrubbing_changed)
        layout.addWidget(self.canvas)

        ticks_layout = QHBoxLayout()
        ticks_layout.setContentsMargins(0, 0, 0, 0)
        ticks_layout.setSpacing(0)

        mono_font = QFont("Consolas")
        mono_font.setPixelSize(11)
        self._tick_labels: list[QLabel] = []
        for idx in range(5):
            lbl = QLabel("00:00", self)
            lbl.setFont(mono_font)
            lbl.setStyleSheet(f"color: {COLORS['muted']}; background: transparent;")
            if idx == 0:
                lbl.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            elif idx == 4:
                lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            else:
                lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._tick_labels.append(lbl)
            ticks_layout.addWidget(lbl)
            if idx < 4:
                ticks_layout.addStretch(1)

        layout.addLayout(ticks_layout)

    def set_duration_ms(self, duration_ms: int) -> None:
        self._duration_ms = max(0, int(duration_ms))
        self.canvas.set_duration_ms(self._duration_ms)
        for idx, lbl in enumerate(self._tick_labels):
            tick_ms = int(round(self._duration_ms * idx / 4.0))
            lbl.setText(format_duration_short(tick_ms) if self._duration_ms > 0 else "00:00")

    def set_position_ms(self, position_ms: int) -> None:
        self.canvas.set_position_ms(position_ms)

    def set_audio_samples(self, samples: Optional[np.ndarray]) -> None:
        if samples is None or getattr(samples, "size", 0) == 0:
            return
        try:
            arr = np.asarray(samples, dtype=np.float32)
            if arr.ndim > 1:
                arr = arr.mean(axis=1)
            bins = 121
            total = arr.shape[0]
            if total < bins:
                return
            usable = (total // bins) * bins
            chunks = arr[:usable].reshape(bins, -1)
            rms = np.sqrt(np.mean(chunks * chunks, axis=1))
            peak = float(np.max(rms)) if rms.size else 0.0
            if peak <= 1e-6:
                return
            normalized = np.clip(rms / peak, 0.08, 1.0)
            self.canvas.set_bars(normalized.tolist())
        except Exception:
            pass
