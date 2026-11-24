from __future__ import annotations

import json
import os
import subprocess
import sys
from functools import lru_cache
from typing import Optional

from PyQt6.QtCore import QByteArray, QRectF, QSize, Qt
from PyQt6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPalette, QPixmap
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import QApplication, QStyleFactory, QWidget

from buzz.assets import get_path
from buzz.branding import APP_NAME as DISPLAY_APP_NAME
from buzz.ffmpeg_utils import audio_stream_duration, find_ffprobe
from buzz.locale import _
from buzz.model_loader import ModelType, WhisperModelSize

DISPLAY_APP_MARKUP = 'Gen<span style="color:#A74428;">✓</span>Sub'

COLORS = {
    "paper": "#FBFAF7",
    "white": "#FFFFFF",
    "rail": "#F1F2EC",
    "ink": "#152E2A",
    "muted": "#52645D",
    "speaker_fallback": "#757575",
    "line": "#DDE2DA",
    "row_line": "#E6EAE4",
    "segment_line": "#EDF0EB",
    "green": "#20483F",
    "green_hover": "#143A31",
    "mint": "#E7EFE8",
    "active_row": "#F7FAF7",
    "active_segment_bg": "#EDF4ED",
    "active_segment_border": "#D6E4D8",
    "active_segment_bar": "#3B745C",
    "active_time_bg": "#DCE9DF",
    "active_time_border": "#D0E0D4",
    "time_hover_border": "#B5CBBB",
    "time_bg": "#F6F8F4",
    "time_border": "#E0E6DE",
    "orange": "#A74428",
    "orange_hover": "#8E371F",
    "peach": "#F6E5D8",
    "video_tile_bg": "#F7E9DC",
    "danger": "#9B3C32",
    "danger_bg": "#F9EBE7",
    "danger_border": "#EDD2CA",
    "disabled_icon": "#A1ACA4",
    "action_hover_border": "#BDCFC1",
    "inactive_badge_bg": "#F0F2EC",
    "progress_track": "#DBE7DD",
    "progress_chunk": "#39745B",
    "wave_unplayed": "#ADC0B1",
    "wave_played": "#47765E",
    "player_bg": "#EFF3EC",
    "player_border": "#DCE4DB",
    "table_header_bg": "#F3F5F0",
    "config_strip_bg": "#F5F6F1",
    "present_bar_bg": "#F7F8F4",
    "control_border": "#CED9D0",
    "meter_border": "#D5DFD7",
    "meter_inactive": "#DCE5DD",
    "meter_active": "#39745B",
    "meter_peak": "#A74428",
    "pending_bg": "#FAFBF8",
    "pending_border": "#C8D4CB",
    "pending_accent": "#C9886E",
    "pending_time": "#7E8E87",
    "pending_text": "#677A73",
    "meta_dot": "#8CA196",
    "stat_strong": "#364943",
    "timer_border": "#E4CFC4",
    "offline_pill_bg": "#F5F7F3",
    "card_foot_bg": "#FBFCFA",
}
DIALOG_SCRIM_COLOR = (35, 57, 50, 121)
DIALOG_SHADOW_COLOR = (20, 41, 33, 85)

# Palette for speaker badges & names on Screen 4 (first two match the approved spec)
SPEAKER_BADGE_STYLES = [
    ("#20483F", "#E7EFE8"),
    ("#A74428", "#F6E5D8"),
    ("#2B5978", "#E6EFF6"),
    ("#6A4C82", "#EFEAF5"),
    ("#7E5B24", "#F6EFE1"),
    ("#3D6B5A", "#E6F1EC"),
]

_THEME_PROP = "_gensub_theme_applied"
_DURATION_CACHE: dict[tuple[str, float, int], Optional[int]] = {}


def gensub_asset_path(name: str) -> str:
    gensub_path = get_path(os.path.join("assets", "gensub", name))
    if os.path.exists(gensub_path):
        return gensub_path
    icons_path = get_path(os.path.join("assets", "icons", name))
    if os.path.exists(icons_path):
        return icons_path
    return gensub_path


def _svg_bytes_tinted(path: str, color: Optional[str]) -> QByteArray:
    with open(path, "r", encoding="utf-8") as fh:
        svg_text = fh.read()
    if color is not None:
        svg_text = svg_text.replace("#000000", color).replace("currentColor", color)
    return QByteArray(svg_text.encode("utf-8"))


def svg_pixmap(
    name: str,
    color: Optional[str] = None,
    size: int = 20,
    dpr: float = 2.0,
) -> QPixmap:
    filename = name if name.endswith(".svg") else f"{name}.svg"
    path = gensub_asset_path(filename)
    renderer = QSvgRenderer(_svg_bytes_tinted(path, color))
    pixel_size = max(1, round(size * dpr))
    pixmap = QPixmap(pixel_size, pixel_size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    renderer.render(painter, QRectF(0, 0, pixel_size, pixel_size))
    painter.end()
    pixmap.setDevicePixelRatio(dpr)
    return pixmap


def svg_icon(
    name: str,
    color: str = COLORS["green"],
    size: int = 20,
    disabled_color: Optional[str] = COLORS["disabled_icon"],
) -> QIcon:
    icon = QIcon()
    for dpr in (1.0, 2.0):
        icon.addPixmap(svg_pixmap(name, color, size, dpr), QIcon.Mode.Normal)
        icon.addPixmap(svg_pixmap(name, color, size, dpr), QIcon.Mode.Active)
        if disabled_color:
            icon.addPixmap(
                svg_pixmap(name, disabled_color, size, dpr), QIcon.Mode.Disabled
            )
    return icon


@lru_cache(maxsize=1)
def app_icon() -> QIcon:
    icon = QIcon()
    path = gensub_asset_path("app-icon.svg")
    renderer = QSvgRenderer(path)
    for size in (16, 20, 24, 32, 48, 64, 128):
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        renderer.render(painter, QRectF(0, 0, size, size))
        painter.end()
        icon.addPixmap(pixmap)
    return icon


def load_stylesheet() -> str:
    qss_path = get_path(os.path.join("assets", "gensub.qss"))
    with open(qss_path, "r", encoding="utf-8") as fh:
        qss = fh.read()
    check_url = gensub_asset_path("checkbox-check.svg").replace("\\", "/")
    down_url = gensub_asset_path("combo-down.svg").replace("\\", "/")
    spin_up_url = gensub_asset_path("spin-up.svg").replace("\\", "/")
    spin_down_url = gensub_asset_path("spin-down.svg").replace("\\", "/")
    qss = qss.replace("__CHECK_ICON__", check_url)
    qss = qss.replace("__COMBO_DOWN_ICON__", down_url)
    qss = qss.replace("__SPIN_UP_ICON__", spin_up_url)
    qss = qss.replace("__SPIN_DOWN_ICON__", spin_down_url)
    return qss


def build_light_palette() -> QPalette:
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(COLORS["paper"]))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(COLORS["ink"]))
    palette.setColor(QPalette.ColorRole.Base, QColor(COLORS["white"]))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(COLORS["active_row"]))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(COLORS["ink"]))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(COLORS["white"]))
    palette.setColor(QPalette.ColorRole.Text, QColor(COLORS["ink"]))
    palette.setColor(QPalette.ColorRole.Button, QColor(COLORS["white"]))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(COLORS["ink"]))
    palette.setColor(QPalette.ColorRole.BrightText, QColor(COLORS["white"]))
    palette.setColor(QPalette.ColorRole.Link, QColor(COLORS["green"]))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(COLORS["mint"]))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(COLORS["ink"]))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(COLORS["muted"]))
    palette.setColor(QPalette.ColorRole.Mid, QColor(COLORS["line"]))
    palette.setColor(QPalette.ColorRole.Midlight, QColor(COLORS["rail"]))
    palette.setColor(QPalette.ColorRole.Dark, QColor(COLORS["muted"]))
    return palette


def preferred_ui_font_family() -> str:
    families = set(QFontDatabase.families())
    for candidate in ("Segoe UI Variable", "Segoe UI Variable Text", "Segoe UI"):
        if candidate in families:
            return candidate
    app = QApplication.instance()
    return app.font().family() if app is not None else "Segoe UI"


def apply_theme(app: QApplication, *, set_font: bool = False) -> None:
    if sys.platform.startswith("win"):
        fusion = QStyleFactory.create("Fusion")
        if fusion is not None:
            app.setStyle(fusion)
    try:
        app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    except Exception:
        pass
    app.setPalette(build_light_palette())
    if set_font:
        family = preferred_ui_font_family()
        font = QFont(family)
        font.setPointSize(10)
        app.setFont(font)
    app.setStyleSheet(load_stylesheet())
    app.setProperty(_THEME_PROP, True)


def ensure_widget_theme(widget: QWidget) -> None:
    app = QApplication.instance()
    if app is not None and not app.property(_THEME_PROP):
        apply_theme(app, set_font=False)


def format_duration_short(duration_ms: Optional[int]) -> str:
    if duration_ms is None or duration_ms < 0:
        return "—"
    total_seconds = max(0, int(round(duration_ms / 1000)))
    hours, rem = divmod(total_seconds, 3600)
    minutes, seconds = divmod(rem, 60)
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
    return f"{minutes:02d}:{seconds:02d}"


def format_timestamp_hms(ms: int) -> str:
    total_seconds = max(0, int(ms // 1000))
    hours, rem = divmod(total_seconds, 3600)
    minutes, seconds = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def probe_media_duration_ms(file_path: Optional[str]) -> Optional[int]:
    if not file_path or not os.path.isfile(file_path):
        return None
    try:
        stat = os.stat(file_path)
    except OSError:
        return None
    key = (file_path, stat.st_mtime, stat.st_size)
    if key in _DURATION_CACHE:
        return _DURATION_CACHE[key]

    duration_ms: Optional[int] = None
    ffprobe = find_ffprobe()
    try:
        kwargs = {
            "capture_output": True,
            "text": True,
            "timeout": 2.5,
            "check": False,
        }
        if sys.platform == "win32":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        result = subprocess.run(
            [
                ffprobe,
                "-v",
                "quiet",
                "-print_format",
                "json",
                "-show_format",
                "-show_streams",
                file_path,
            ],
            **kwargs,
        )
        if result.returncode == 0 and result.stdout:
            info = json.loads(result.stdout)
            seconds = audio_stream_duration(info)
            if seconds <= 0:
                seconds = float(info.get("format", {}).get("duration") or 0)
            if seconds > 0:
                duration_ms = int(round(seconds * 1000))
    except Exception:
        duration_ms = None

    _DURATION_CACHE[key] = duration_ms
    return duration_ms


def format_model_size_label(size: Optional[WhisperModelSize]) -> str:
    if size is None:
        return ""
    mapping = {
        WhisperModelSize.TINY: "Tiny",
        WhisperModelSize.TINYEN: "Tiny.en",
        WhisperModelSize.BASE: "Base",
        WhisperModelSize.BASEEN: "Base.en",
        WhisperModelSize.SMALL: "Small",
        WhisperModelSize.SMALLEN: "Small.en",
        WhisperModelSize.MEDIUM: "Medium",
        WhisperModelSize.MEDIUMEN: "Medium.en",
        WhisperModelSize.LARGE: "Large",
        WhisperModelSize.LARGEV2: "Large-v2",
        WhisperModelSize.LARGEV3: "Large-v3",
        WhisperModelSize.LARGEV3TURBO: "Large-v3-Turbo",
        WhisperModelSize.CUSTOM: _("Custom"),
        WhisperModelSize.LUMII: "LUMII",
    }
    return mapping.get(size, str(size))


def short_model_display_name(
    model_type: Optional[ModelType],
    whisper_model_size: Optional[WhisperModelSize] = None,
    hugging_face_model_id: Optional[str] = None,
) -> str:
    if model_type is None:
        return ""
    if model_type == ModelType.OPEN_AI_WHISPER_API:
        return "OpenAI API"
    if model_type == ModelType.HUGGING_FACE:
        if hugging_face_model_id:
            return hugging_face_model_id.split("/")[-1]
        return "Hugging Face"
    if whisper_model_size == WhisperModelSize.CUSTOM and hugging_face_model_id:
        return hugging_face_model_id.split("/")[-1]
    if whisper_model_size is not None:
        return format_model_size_label(whisper_model_size)
    return model_type.value


def size_hint_for_icon(size: int) -> QSize:
    return QSize(size, size)
