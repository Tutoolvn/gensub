r"""Build the Windows CPU installer.

Use 64-bit Python 3.13 and initialize the submodules with
`git submodule update --init --recursive`. Install Visual Studio Build Tools
with the Desktop development with C++ workload and Windows SDK, then open
an x64 Native Tools command prompt. Add Inno Setup's ISCC.exe directory
to PATH. Set BUZZ_CPU_FFMPEG_DIR to the directory containing a matching pair
of standalone Windows x64 FFmpeg and FFprobe binaries without CUDA.
For example, build FFmpeg n8.1 with MinGW-w64, GNU Make, and the static
LAME, zlib, x264, Opus and dav1d development libraries on the compiler
and pkg-config search paths:
    ./configure --target-os=mingw32 --arch=x86_64 --disable-autodetect \
        --disable-hwaccels --disable-ffplay --disable-shared --enable-static \
        --enable-libmp3lame --enable-zlib --enable-schannel --enable-gpl \
        --enable-libx264 --enable-libopus --enable-libdav1d --pkg-config-flags=--static
    make -j8 ffmpeg.exe ffprobe.exe
Use --disable-x86asm if NASM is unavailable. Point BUZZ_CPU_FFMPEG_DIR
at that build directory. Run the installer build from the repository root:
    uv sync --locked --group build --no-install-project --no-install-package ctranslate2
    uv run --no-sync python scripts/build_windows_installer.py

CMake and the Python dependencies come from uv.lock. This script builds and
installs the separately pinned CPU CTranslate2 4.9.0+buzzcpu wheel from source.
From MSYS2 UCRT64 after sync, run
`uv run --no-sync bash scripts/build_windows_cpu_ffmpeg.sh` to build the CPU
media binaries into `build/windows-cpu/media/ffmpeg-8.1`, as used on CI.
To use Zig 0.17.1, put Ninja on PATH and set CMAKE_GENERATOR=Ninja. Set
CMAKE_TOOLCHAIN_FILE to an absolute path to a file containing:

    set(ZIG "C:/path/to/zig.exe")
    set(CMAKE_C_COMPILER "${ZIG}" cc -target x86_64-windows-gnu)
    set(CMAKE_CXX_COMPILER "${ZIG}" c++ -target x86_64-windows-gnu)
    set(CMAKE_ASM_COMPILER "${ZIG}" cc -target x86_64-windows-gnu)
    set(CMAKE_AR "${ZIG}")
    set(CMAKE_USER_MAKE_RULES_OVERRIDE "${CMAKE_CURRENT_LIST_DIR}/zig-rules.cmake")

Put these archive rules in zig-rules.cmake beside the toolchain file:

    foreach(lang C CXX)
        set(CMAKE_${lang}_ARCHIVE_CREATE "<CMAKE_AR> ar qc <TARGET> <LINK_FLAGS> <OBJECTS>")
        set(CMAKE_${lang}_ARCHIVE_APPEND "<CMAKE_AR> ar q <TARGET> <LINK_FLAGS> <OBJECTS>")
        set(CMAKE_${lang}_ARCHIVE_FINISH "<CMAKE_AR> ranlib <TARGET>")
    endforeach()

For a clean build with Zig and no MSVC, add `--no-install-package editdistance`
to the `uv sync` command. Set BUZZ_WINDOWS_CTC_ZIG to the absolute path to
zig.exe. This selects Zig for both the alignment extension and the editdistance
0.8.1 wheel, generated with Cython 3.3.1 from the source in uv.lock. Use the
official x64 CPython 3.13 with headers and libs/python313.lib. Keep Zig and
Ninja outside the installer venv. After building, keep using `uv run --no-sync`
in this venv so sync cannot replace the CPU wheel with the upstream wheel.
"""

import argparse
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import sysconfig
import tarfile
import tempfile
from pathlib import Path

from build_ctc_forced_aligner import (
    ALIGNER_DIR, DIARIZATION_DIR, apply_patches, build as build_ctc,
)
from build_windows_cpu_wheels import build_ctranslate2, build_editdistance, fetch_verified, run, sha256
from verify_windows_cpu_payload import audit_bundle

ROOT = Path(__file__).resolve().parents[1]
BUILD_DIR = ROOT / "build" / "windows-cpu"
WHISPER_BUILD = BUILD_DIR / "whisper"
WHISPER_BIN = BUILD_DIR / "whisper-bin"
VAD_NAME = "ggml-silero-v6.2.0.bin"
VAD_REVISION = "9ffd54a1e1ee413ddf265af9913beaf518d1639b"
VAD_URL = f"https://huggingface.co/ggml-org/whisper-vad/resolve/{VAD_REVISION}/{VAD_NAME}"
VAD_SHA256 = "2aa269b785eeb53a82983a20501ddf7c1d9c48e33ab63a41391ac6c9f7fb6987"
CTC_SNAPSHOT = {
    "11855d1de76af2b490dd2e8e2db2661805ae90a0":
        "898d2e5cab2992e2b06570c1db9356b793446db2a72df2141e886e067d289c81",
}


def build_whisper() -> None:
    run(
        "cmake", "--fresh", "-S", "whisper.cpp", "-B", str(WHISPER_BUILD),
        "-DCMAKE_BUILD_TYPE=Release", "-DBUILD_SHARED_LIBS=OFF",
        "-DGGML_CUDA=OFF", "-DGGML_VULKAN=OFF", "-DGGML_NATIVE=OFF",
        "-DWHISPER_BUILD_TESTS=OFF", "-DWHISPER_BUILD_EXAMPLES=ON",
        "-DCMAKE_CXX_FLAGS_INIT=-D_DISABLE_CONSTEXPR_MUTEX_CONSTRUCTOR",
    )
    run(
        "cmake", "--build", str(WHISPER_BUILD), "--config", "Release",
        "--target", "whisper-cli", "whisper-server", "--parallel",
        str(min(os.cpu_count() or 1, 8)),
    )
    WHISPER_BIN.mkdir(parents=True, exist_ok=True)
    for name in ("whisper-cli.exe", "whisper-server.exe"):
        binary = WHISPER_BUILD / "bin" / "Release" / name
        if not binary.is_file():
            binary = WHISPER_BUILD / "bin" / name
        shutil.copy2(binary, WHISPER_BIN / name)
    shutil.copy2(ROOT / "dll_backup" / "SDL2.dll", WHISPER_BIN / "SDL2.dll")
    fetch_verified(VAD_URL, WHISPER_BIN / VAD_NAME, VAD_SHA256)


def prepare_ctc(stage: Path) -> Path:
    gitlink = subprocess.check_output(
        ["git", "ls-files", "--stage", "--", ALIGNER_DIR.name], cwd=ROOT, text=True,
    ).split()
    if len(gitlink) != 4 or gitlink[0] != "160000" or gitlink[2] != "0":
        raise SystemExit("Expected a single CTC submodule revision in the Git index.")
    commit = gitlink[1]
    source = stage / ALIGNER_DIR.name
    source.mkdir()
    archive = stage / "ctc.tar"
    print(f"Preparing CTC submodule {commit}", flush=True)
    if (ALIGNER_DIR / ".git").exists():
        run("git", "-C", str(ALIGNER_DIR), "archive", "-o", str(archive), commit)
    else:
        # Source-only workspaces can use the verified archive of this gitlink.
        if commit not in CTC_SNAPSHOT:
            raise SystemExit(f"Initialize the ctc_forced_aligner submodule at {commit}.")
        url = f"https://codeload.github.com/MahmoudAshraf97/ctc-forced-aligner/tar.gz/{commit}"
        archive = BUILD_DIR / f"ctc-{commit}.tar.gz"
        fetch_verified(url, archive, CTC_SNAPSHOT[commit])

    with tarfile.open(archive) as bundle:
        for member in bundle:
            if archive.suffix == ".gz":
                member.name = member.name.partition("/")[2]
                if not member.name:
                    continue
            bundle.extract(member, source, filter="data")
    apply_patches(ALIGNER_DIR.name, source)
    package = source / ALIGNER_DIR.name
    extension = package / f"ctc_forced_aligner{sysconfig.get_config_var('EXT_SUFFIX')}"
    zig = os.environ.get("BUZZ_WINDOWS_CTC_ZIG")
    if zig:
        import pybind11

        run(
            zig, "c++", "-target", "x86_64-windows-gnu", "-shared", "-O2", "-std=c++17",
            "-I", sysconfig.get_path("include"), "-I", pybind11.get_include(),
            str(package / "forced_align_impl.cpp"),
            str(Path(sys.base_prefix) / "libs" / f"python{sys.version_info.major}{sys.version_info.minor}.lib"),
            "-o", str(extension),
        )
    else:
        build_ctc(source, force=True)
    if not extension.is_file():
        raise SystemExit("CTC compilation did not produce a Python extension.")
    print(f"Built CTC extension SHA-256 {sha256(extension)}", flush=True)
    return extension


def prepare_package(stage: Path, package: str) -> None:
    spec = importlib.util.find_spec(package)
    if spec is None or spec.origin is None:
        raise SystemExit(f"Install {package} from uv.lock before building Buzz.")
    ignored = ["__pycache__"]
    if package == "nemo":
        ignored.append("cuda_graph_rnnt_greedy_decoding.py")
    shutil.copytree(Path(spec.origin).parent, stage / package, ignore=shutil.ignore_patterns(*ignored))
    env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(stage.parent))
    subprocess.run(
        ["git", "apply", str(ROOT / "scripts" / f"{package}_cpu.patch")],
        cwd=stage, env=env, check=True,
    )


def ffmpeg_binaries(directory: Path) -> tuple[Path, Path]:
    pair = (directory / "ffmpeg.exe", directory / "ffprobe.exe")
    configurations = []
    forbidden = re.compile(r"cuda|cuvid|nvenc|nvdec|ffnvcodec|nvidia|libnpp", re.IGNORECASE)
    for binary in pair:
        if not binary.is_file():
            raise SystemExit(f"Missing CPU media binary: {binary}")
        output = subprocess.check_output([str(binary), "-hide_banner", "-buildconf"], text=True)
        flags = [line.strip() for line in output.splitlines() if line.lstrip().startswith("--")]
        if not flags or any(
            flag.startswith("--enable-") and forbidden.search(flag) for flag in flags
        ):
            raise SystemExit(f"CUDA was enabled or build configuration is missing: {binary}")
        configurations.append(flags)
    if configurations[0] != configurations[1]:
        raise SystemExit("FFmpeg and FFprobe must come from the same CPU build.")
    for option in ("-hwaccels", "-encoders", "-decoders", "-filters"):
        output = subprocess.check_output([str(pair[0]), "-hide_banner", option], text=True)
        if forbidden.search(output):
            raise SystemExit(f"CUDA capability listed by {pair[0]} {option}")
        if option == "-encoders":
            missing = [codec for codec in ("libx264", "libopus") if not re.search(rf"\b{codec}\b", output)]
            if not re.search(r"\b(?:libmp3lame|libshine)\b", output):
                missing.append("MP3")
            if missing:
                raise SystemExit(f"FFmpeg is missing required encoders: {', '.join(missing)}")
        if option == "-decoders" and not re.search(r"\b(?:libdav1d|libaom-av1)\b", output):
            raise SystemExit("FFmpeg needs a software AV1 decoder for video playback.")
    for binary in pair:
        print(f"Verified CPU media binary {binary} SHA-256 {sha256(binary)}", flush=True)
    return pair


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check-ffmpeg", action="store_true", help="Verify the CPU FFmpeg/FFprobe pair and exit")
    args = parser.parse_args()
    if sys.platform != "win32":
        raise SystemExit("The installer build requires Windows.")
    ffmpeg_dir = os.environ.get("BUZZ_CPU_FFMPEG_DIR")
    if not ffmpeg_dir:
        raise SystemExit("Set BUZZ_CPU_FFMPEG_DIR to the verified CPU FFmpeg/FFprobe directory.")
    os.environ["BUZZ_CPU_FFMPEG_DIR"] = str(Path(ffmpeg_dir).resolve())
    media_binaries = ffmpeg_binaries(Path(os.environ["BUZZ_CPU_FFMPEG_DIR"]))
    if args.check_ffmpeg:
        return
    native_build = BUILD_DIR / "native"
    native_build.mkdir(parents=True, exist_ok=True)
    wheels = [build_ctranslate2(native_build)]
    zig = os.environ.get("BUZZ_WINDOWS_CTC_ZIG")
    if zig:
        wheels.append(build_editdistance(native_build, zig))
    run(os.environ.get("UV", "uv"), "pip", "install", "--python", sys.executable,
        "--no-deps", "--reinstall", *(str(wheel) for wheel in wheels))
    run(sys.executable, "-c", "import ctranslate2, editdistance; "
        "assert 'int8' in ctranslate2.get_supported_compute_types('cpu'); "
        "assert editdistance.eval('vi', 'vie') == 1")
    build_whisper()
    os.environ["BUZZ_WINDOWS_CPU_INSTALLER"] = "1"
    os.environ.setdefault("PYINSTALLER_CONFIG_DIR", str(BUILD_DIR / "pyinstaller-cache"))
    internal = ROOT / "dist" / "Buzz" / "_internal"
    with tempfile.TemporaryDirectory(prefix="sources-", dir=BUILD_DIR) as directory:
        stage = Path(directory)
        extension = prepare_ctc(stage)
        apply_patches(DIARIZATION_DIR.name, DIARIZATION_DIR)
        prepare_package(stage, "nemo")
        prepare_package(stage, "faster_whisper")
        os.environ["BUZZ_CPU_PACKAGE_SOURCES"] = directory
        run(
            sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
            "--workpath", str(BUILD_DIR / "pyinstaller"), "Buzz.spec",
        )
        packaged = internal / "ctc_forced_aligner" / "ctc_forced_aligner" / extension.name
        if not packaged.is_file() or sha256(packaged) != sha256(extension):
            raise SystemExit("The Windows bundle is missing the freshly compiled CTC extension.")
    for media_binary in media_binaries:
        packaged = internal / media_binary.name
        if not packaged.is_file() or sha256(packaged) != sha256(media_binary):
            raise SystemExit(f"The Windows bundle is missing the verified {media_binary.name}.")
    if not any(
        all((internal / f"lib{library}-3{suffix}.dll").is_file() for library in ("crypto", "ssl"))
        for suffix in ("-x64", "")
    ):
        raise SystemExit("The Windows bundle is missing a complete OpenSSL pair.")
    audit_bundle(internal.parent)
    run("iscc", "installer.iss")


if __name__ == "__main__":
    main()
