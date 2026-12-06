import os
import runpy
import site
from pathlib import Path

from platformdirs import user_cache_dir

import buzz.widgets.application as application_module

ROOT = Path(__file__).resolve().parents[1]


def test_application_has_no_posthog_telemetry():
    source = (ROOT / "buzz" / "widgets" / "application.py").read_text(encoding="utf-8")

    assert not hasattr(application_module, "Posthog")
    assert "posthog" not in source.lower()
    assert "us.i.posthog.com" not in source


def test_pyinstaller_windows_site_uses_gensub_numba_cache(monkeypatch):
    monkeypatch.setattr(site, "USER_SITE", "placeholder")
    monkeypatch.delenv("NUMBA_CACHE_DIR", raising=False)
    monkeypatch.delenv("QT_FFMPEG_DECODING_HW_DEVICE_TYPES", raising=False)
    monkeypatch.delenv("QT_FFMPEG_ENCODING_HW_DEVICE_TYPES", raising=False)

    runpy.run_path(str(ROOT / "scripts" / "pyinstaller_windows_site.py"))

    assert os.environ["NUMBA_CACHE_DIR"] == os.path.join(
        user_cache_dir("GenSub"), "numba"
    )
