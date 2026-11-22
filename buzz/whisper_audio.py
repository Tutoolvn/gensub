import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import BinaryIO

import numpy as np

from buzz.ffmpeg_utils import find_ffmpeg
from buzz.pip_utils import subprocess_hide_window_kwargs

SAMPLE_RATE = 16000

def load_audio(file: str, sr: int = SAMPLE_RATE):
    """
    Open an audio file and read as mono waveform, resampling as necessary

    Parameters
    ----------
    file: str
        The audio file to open

    sr: int
        The sample rate to resample the audio if necessary

    Returns
    -------
    A NumPy array containing the audio waveform, in float32 dtype.
    """

    return _decode_audio_file(file, sr, split_stereo=False, first_audio_stream=False)


def decode_audio(
    input_file: str | os.PathLike | BinaryIO,
    sampling_rate: int = SAMPLE_RATE,
    split_stereo: bool = False,
):
    """Decode the first audio stream for Faster Whisper's file and stream inputs."""
    if isinstance(input_file, (str, os.PathLike)):
        return _decode_audio_file(input_file, sampling_rate, split_stereo, first_audio_stream=True)

    # Give FFmpeg a seekable file for containers that cannot be decoded from stdin.
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "audio"
        with path.open("wb") as file:
            shutil.copyfileobj(input_file, file)
        return _decode_audio_file(path, sampling_rate, split_stereo, first_audio_stream=True)


def _decode_audio_file(file, rate, split_stereo, *, first_audio_stream):
    cmd = [
        find_ffmpeg(),
        "-nostdin",
        "-threads", "0",
        "-i", os.fspath(file),
    ]
    if first_audio_stream:
        cmd += ["-map", "0:a:0"]
    cmd += [
        "-f", "s16le",
        "-ac", "2" if split_stereo else "1",
        "-acodec", "pcm_s16le",
        "-ar", str(rate),
        "-loglevel", "error",
        "-",
    ]
    result = subprocess.run(cmd, capture_output=True, **subprocess_hide_window_kwargs())

    if result.returncode != 0:
        error_text = result.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(
            f"FFMPEG Failed to load audio: {error_text or result.returncode}"
        )

    audio = np.frombuffer(result.stdout, dtype="<i2").astype(np.float32) / 32768.0
    if split_stereo:
        return audio[0::2], audio[1::2]
    return audio
