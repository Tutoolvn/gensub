from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import QEvent, QSize, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from buzz.locale import _
from buzz.widgets.theme import COLORS, ensure_widget_theme, svg_icon, svg_pixmap
from buzz.widgets.transcription_tasks_table_widget import TranscriptionTasksTableWidget


class FilterTabButton(QPushButton):
    def __init__(self, key: str, label: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.filter_key = key
        self._label = label
        self._count = 0
        self.setObjectName("filterTab")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._update_text()

    def set_count(self, count: int) -> None:
        self._count = max(0, count)
        self._update_text()

    def _update_text(self) -> None:
        self.setText(f"{self._label}  {self._count}")


class SearchInputBox(QFrame):
    text_changed = pyqtSignal(str)

    def __init__(self, placeholder: str, width: int = 228, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("searchBox")
        self.setFixedWidth(width)
        self.setFixedHeight(44)
        self.setProperty("focused", False)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(11, 0, 11, 0)
        layout.setSpacing(8)

        icon_label = QLabel(self)
        icon_label.setFixedSize(16, 16)
        icon_label.setPixmap(svg_pixmap("search", COLORS["muted"], 16))
        layout.addWidget(icon_label)

        self.line_edit = QLineEdit(self)
        self.line_edit.setObjectName("searchInput")
        self.line_edit.setPlaceholderText(placeholder)
        self.line_edit.setClearButtonEnabled(True)
        self.line_edit.textChanged.connect(self.text_changed)
        self.line_edit.installEventFilter(self)
        layout.addWidget(self.line_edit, 1)

    def text(self) -> str:
        return self.line_edit.text()

    def setText(self, text: str) -> None:
        self.line_edit.setText(text)

    def clear(self) -> None:
        self.line_edit.clear()

    def eventFilter(self, obj, event) -> bool:
        if obj is self.line_edit:
            if event.type() == QEvent.Type.FocusIn:
                self._set_focused(True)
            elif event.type() == QEvent.Type.FocusOut:
                self._set_focused(False)
        return super().eventFilter(obj, event)

    def _set_focused(self, focused: bool) -> None:
        self.setProperty("focused", focused)
        self.style().unpolish(self)
        self.style().polish(self)


class JobsPageWidget(QWidget):
    """Screen 2: Transcriptions queue with header actions, filter tabs, search, table, and footer."""

    new_transcription_clicked = pyqtSignal()
    record_clicked = pyqtSignal()
    total_count_changed = pyqtSignal(int)

    def __init__(
        self,
        table_widget: TranscriptionTasksTableWidget,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        ensure_widget_theme(self)
        self.setObjectName("jobsPage")
        self.table_widget = table_widget
        self._refreshing_filters = False
        self._active_filter = "all"

        layout = QVBoxLayout(self)
        layout.setContentsMargins(44, 42, 44, 34)
        layout.setSpacing(0)

        # Header row
        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.setSpacing(18)

        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(7)

        self.title_label = QLabel(_("Transcriptions"), self)
        self.title_label.setObjectName("screenTitle")
        title_col.addWidget(self.title_label)

        self.subtitle_label = QLabel(
            _("Track progress and reopen saved transcriptions."), self
        )
        self.subtitle_label.setObjectName("screenSubtitle")
        title_col.addWidget(self.subtitle_label)

        header_row.addLayout(title_col, 1)

        actions_row = QHBoxLayout()
        actions_row.setContentsMargins(0, 0, 0, 2)
        actions_row.setSpacing(9)

        self.record_button = QPushButton(
            svg_icon("mic", COLORS["green"], 20),
            _("Record"),
            self,
        )
        self.record_button.setObjectName("secondaryButton")
        self.record_button.setIconSize(QSize(20, 20))
        self.record_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.record_button.clicked.connect(self.record_clicked)
        actions_row.addWidget(self.record_button)

        self.new_transcription_button = QPushButton(
            svg_icon("plus", COLORS["white"], 20),
            _("Transcribe File"),
            self,
        )
        self.new_transcription_button.setObjectName("primaryButton")
        self.new_transcription_button.setIconSize(QSize(20, 20))
        self.new_transcription_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.new_transcription_button.clicked.connect(self.new_transcription_clicked)
        actions_row.addWidget(self.new_transcription_button)

        header_row.addLayout(actions_row, 0)
        header_row.setAlignment(actions_row, Qt.AlignmentFlag.AlignBottom)
        layout.addLayout(header_row)

        layout.addSpacing(28)

        # Queue tools: filter tabs + search
        tools_row = QHBoxLayout()
        tools_row.setContentsMargins(0, 0, 0, 0)
        tools_row.setSpacing(18)

        filter_bar = QFrame(self)
        filter_bar.setObjectName("filterBar")
        filter_layout = QHBoxLayout(filter_bar)
        filter_layout.setContentsMargins(3, 3, 3, 3)
        filter_layout.setSpacing(3)

        self.filter_group = QButtonGroup(self)
        self.filter_group.setExclusive(True)
        self.filter_buttons: dict[str, FilterTabButton] = {}
        for key, text in (
            ("all", _("All")),
            ("running", _("Running")),
            ("done", _("Done")),
            ("failed", _("Error")),
        ):
            btn = FilterTabButton(key, text, filter_bar)
            if key == "all":
                btn.setChecked(True)
            btn.clicked.connect(lambda checked=False, k=key: self.set_filter(k))
            self.filter_group.addButton(btn)
            self.filter_buttons[key] = btn
            filter_layout.addWidget(btn)

        tools_row.addWidget(filter_bar)
        tools_row.addStretch(1)

        self.search_box = SearchInputBox(_("Search by file name"), width=228, parent=self)
        self.search_box.text_changed.connect(self.refresh_filters)
        tools_row.addWidget(self.search_box)

        layout.addLayout(tools_row)
        layout.addSpacing(14)

        # Queue panel wrapping the table + footer
        self.queue_panel = QFrame(self)
        self.queue_panel.setObjectName("queuePanel")
        queue_layout = QVBoxLayout(self.queue_panel)
        queue_layout.setContentsMargins(1, 1, 1, 1)
        queue_layout.setSpacing(0)

        queue_layout.addWidget(self.table_widget, 1)

        self.footer_label = QLabel("", self.queue_panel)
        self.footer_label.setObjectName("queueFoot")
        queue_layout.addWidget(self.footer_label)

        layout.addWidget(self.queue_panel, 1)
        layout.addStretch()
        self.table_widget.horizontalScrollBar().rangeChanged.connect(self._fit_queue_height)
        self.table_widget.horizontalHeader().geometriesChanged.connect(self._fit_queue_height)

        model = self.table_widget.model()
        if model is not None:
            model.rowsInserted.connect(lambda *_: self.refresh_filters())
            model.rowsRemoved.connect(lambda *_: self.refresh_filters())
            model.modelReset.connect(self.refresh_filters)
            model.layoutChanged.connect(self.refresh_filters)
            model.dataChanged.connect(lambda *_: self.refresh_filters())

        self.refresh_filters()

    def _fit_queue_height(self, *_args) -> None:
        table = self.table_widget
        scroll_bar = table.horizontalScrollBar()
        scroll_height = scroll_bar.sizeHint().height() if scroll_bar.maximum() > 0 else 0
        table_height = table.horizontalHeader().height() + table.verticalHeader().length()
        frame_margins = self.queue_panel.contentsMargins()
        self.queue_panel.setMaximumHeight(
            table_height + scroll_height + self.footer_label.sizeHint().height()
            + frame_margins.top() + frame_margins.bottom() + 2
        )

    def set_filter(self, filter_key: str) -> None:
        self._active_filter = filter_key
        if filter_key in self.filter_buttons:
            self.filter_buttons[filter_key].setChecked(True)
        self.refresh_filters()

    def refresh_filters(self, *_args) -> None:
        # Fetching the remaining history emits rowsInserted during this refresh.
        if self._refreshing_filters:
            return
        self._refreshing_filters = True
        try:
            shown, counts = self.table_widget.apply_view_filter(
                state_filter=self._active_filter,
                query=self.search_box.text(),
            )
        finally:
            self._refreshing_filters = False
        for key, button in self.filter_buttons.items():
            button.set_count(counts.get(key, 0))

        if shown > 0:
            self.footer_label.setText(
                _("Showing {count} items").format(count=shown)
            )
        else:
            self.footer_label.setText(_("No results"))

        self._fit_queue_height()
        self.total_count_changed.emit(counts.get("all", 0))
