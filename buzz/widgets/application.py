from __future__ import annotations

import logging
import os
import sys
import locale
import platform
import threading
from typing import TYPE_CHECKING
import humanize
import psutil

from posthog import Posthog

from PyQt6.QtCore import Qt, QEvent, QLocale, QObject
from PyQt6.QtGui import QFont, QKeySequence
from PyQt6.QtWidgets import QApplication, QStyleFactory

from buzz.__version__ import VERSION
from buzz.branding import APP_NAME
from buzz.locale import load_ui_translation, select_initial_ui_locale
from buzz.settings.settings import Settings

if TYPE_CHECKING:
    from buzz.transcriber.transcriber import FileTranscriptionTask
    from buzz.widgets.main_window import MainWindow


def load_initial_ui_translation(settings: Settings, arguments: list[str]) -> None:
    from buzz.cli import allows_initial_language_prompt
    from buzz.widgets.language_picker_dialog import LanguagePickerDialog

    system_languages = QLocale.system().uiLanguages()
    choose_language = (
        LanguagePickerDialog.choose_language
        if allows_initial_language_prompt(arguments)
        else None
    )
    ui_locale = select_initial_ui_locale(
        settings, next(iter(system_languages), ""), choose_language
    )
    load_ui_translation(ui_locale)


class CloseWindowShortcutFilter(QObject):
    """Closes the active window on the platform's standard close shortcut.

    Qt does not wire up Cmd+W (Ctrl+W on other platforms) by default, so
    windows without a menu bar would otherwise ignore it.
    """

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.KeyPress and event.matches(
            QKeySequence.StandardKey.Close
        ):
            window = QApplication.activeWindow()
            if window is not None:
                close_page = getattr(window, "close_current_page", None)
                if close_page is None or not close_page():
                    window.close()
                return True

        # As QObject.eventFilter() does. Not passing `obj` back to Qt, as the
        # filter sees the events of objects being destroyed too, which PyQt
        # raises on as deleted.
        return False


class Application(QApplication):
    window: MainWindow

    def __init__(self, argv: list, *, initialize_language: bool = False) -> None:
        super().__init__(argv)

        self.close_window_shortcut_filter = CloseWindowShortcutFilter(self)
        self.installEventFilter(self.close_window_shortcut_filter)

        self.setApplicationName(APP_NAME)
        self.setApplicationDisplayName(APP_NAME)
        self.setApplicationVersion(VERSION)
        self.hide_main_window = False

        from buzz.widgets.theme import apply_theme, app_icon, preferred_ui_font_family

        if sys.platform.startswith("win"):
            self.setStyle(QStyleFactory.create("Fusion"))

        self.settings = Settings()
        logging.debug(f"Settings filename: {self.settings.settings.fileName()}")
        
        # Set BUZZ_FORCE_CPU environment variable if Force CPU setting is enabled
        force_cpu_enabled = self.settings.value(
            key=Settings.Key.FORCE_CPU, default_value=False
        )
        if force_cpu_enabled:
            os.environ["BUZZ_FORCE_CPU"] = "true"

        # Set BUZZ_REDUCE_GPU_MEMORY environment variable if Reduce GPU RAM setting is enabled
        reduce_gpu_memory_enabled = self.settings.value(
            key=Settings.Key.REDUCE_GPU_MEMORY, default_value=False
        )
        if reduce_gpu_memory_enabled:
            os.environ["BUZZ_REDUCE_GPU_MEMORY"] = "true"
        
        font_size = self.settings.value(
            key=Settings.Key.FONT_SIZE, default_value=self.font().pointSize()
        )

        if sys.platform == "darwin":
            self.setFont(QFont("SF Pro", font_size))
        else:
            self.setFont(QFont(preferred_ui_font_family(), font_size))

        apply_theme(self, set_font=False)
        self.setWindowIcon(app_icon())

        if initialize_language:
            load_initial_ui_translation(self.settings, self.arguments())
        else:
            load_ui_translation(self.settings.ui_locale())

        # Some labels are translated at import time, so load the main UI
        # only after the startup language has been selected.
        from buzz.db.dao.transcription_dao import TranscriptionDAO
        from buzz.db.dao.transcription_segment_dao import TranscriptionSegmentDAO
        from buzz.db.db import setup_app_db
        from buzz.db.service.transcription_service import TranscriptionService
        from buzz.widgets.main_window import MainWindow

        self.db = setup_app_db()
        transcription_service = TranscriptionService(
            TranscriptionDAO(self.db), TranscriptionSegmentDAO(self.db)
        )

        self.window = MainWindow(transcription_service)

        disable_telemetry = os.getenv("BUZZ_DISABLE_TELEMETRY", None)

        if not disable_telemetry:
            posthog = Posthog(project_api_key='phc_NqZQUw8NcxfSXsbtk5eCFylmCQpp4FuNnd6ocPAzg2f',
                              host='https://us.i.posthog.com')
            posthog.capture(distinct_id=self.settings.get_user_identifier(), event="app_launched", properties={
                "app": VERSION,
                "locale": locale.getlocale(),
                "system": platform.system(),
                "release": platform.release(),
                "machine": platform.machine(),
                "version": platform.version(),
            })
            threading.Thread(target=posthog.shutdown, daemon=True).start()

        logging.debug(f"Launching {APP_NAME}: {VERSION}, "
                      f"locale: {locale.getlocale()}, "
                      f"system: {platform.system()}, "
                      f"release: {platform.release()}, "
                      f"machine: {platform.machine()}, "
                      f"version: {platform.version()}, ")

        memory = psutil.virtual_memory()
        logging.debug(f"CPU cores: {psutil.cpu_count(logical=False)} physical, "
                      f"{psutil.cpu_count(logical=True)} logical, "
                      f"RAM: {humanize.naturalsize(memory.available, binary=True)} available "
                      f"of {humanize.naturalsize(memory.total, binary=True)}")

    def show_main_window(self):
        if not self.hide_main_window:
            self.window.show()

    def add_task(self, task: FileTranscriptionTask, quit_on_complete: bool = False):
        self.window.quit_on_complete = quit_on_complete
        if quit_on_complete:
            # Track every queued task so the app only quits once the whole 
            # batch is done.
            self.window.pending_quit_task_uids.add(task.uid)
        self.window.add_task(task)

    def close_database(self):
        from buzz.db.db import close_app_db
        close_app_db()
