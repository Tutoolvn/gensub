"""Keep a frozen Windows build isolated from unversioned user packages."""

import os
import site

from platformdirs import user_cache_dir

# GenSub still resolves its own optional CUDA environment independently.
site.USER_SITE = ""

# A nonempty list with no device names tells Qt to keep playback in software.
# This bypasses Qt's optional probe of the system NVIDIA driver.
os.environ["QT_FFMPEG_DECODING_HW_DEVICE_TYPES"] = ","
os.environ["QT_FFMPEG_ENCODING_HW_DEVICE_TYPES"] = ","

# Librosa uses Numba's CPU cache. The bundled source directory is read-only.
os.environ.setdefault("NUMBA_CACHE_DIR", os.path.join(user_cache_dir("GenSub"), "numba"))
