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


def test_branding_repository_url_points_to_gensub_repo():
    import buzz.branding as branding

    assert branding.REPOSITORY_URL == "https://github.com/Tutoolvn/gensub"
    assert not branding.REPOSITORY_URL.endswith("/")
    assert not branding.REPOSITORY_URL.endswith(".git")


def test_support_qr_asset_exists_and_is_valid_png():
    qr_path = ROOT / "buzz" / "assets" / "gensub" / "support-qr.png"
    assert qr_path.is_file()
    assert qr_path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    heart_path = ROOT / "buzz" / "assets" / "gensub" / "heart.svg"
    assert heart_path.is_file()
