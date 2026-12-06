# -*- mode: python ; coding: utf-8 -*-
import os
import os.path
import platform
import shutil
import re
import runpy
import subprocess
import sys
from importlib.metadata import distributions, packages_distributions, version
from pathlib import Path

from packaging.utils import canonicalize_name
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, copy_metadata

from buzz.__version__ import VERSION
from buzz.branding import APP_ID, APP_NAME

WINDOWS = platform.system() == "Windows"
BUNDLE_NAME = APP_ID if WINDOWS else "Buzz"
CPU_INSTALLER = WINDOWS and os.environ.get("BUZZ_WINDOWS_CPU_INSTALLER") == "1"
if CPU_INSTALLER:
    if "+cpu" not in version("torch"):
        raise SystemExit(f"Build {APP_ID} for Windows with the CPU wheel of PyTorch.")
    if version("ctranslate2") != "4.9.0+buzzcpu":
        raise SystemExit("Build the locked CPU CTranslate2 wheel with scripts/build_windows_installer.py.")
    cpu_sources = os.environ["BUZZ_CPU_PACKAGE_SOURCES"]
    sys.path.insert(0, cpu_sources)

subprocess.run(
    [sys.executable, str(Path(SPECPATH) / "scripts" / "compile_translations.py")],
    check=True,
)

license_root = Path(SPECPATH)
datas = [(str(license_root / name), "licenses")
         for name in ("LICENSE", "THIRD_PARTY_NOTICES.md")]
if not CPU_INSTALLER:
    datas += collect_data_files("torch")
datas += collect_data_files("demucs")
datas += copy_metadata("tqdm")
datas += copy_metadata("torch")
datas += copy_metadata("regex")
datas += copy_metadata("requests")
datas += copy_metadata("packaging")
datas += copy_metadata("filelock")
datas += copy_metadata("numpy")
datas += copy_metadata("tokenizers")
datas += copy_metadata("huggingface-hub")
datas += copy_metadata("safetensors")
datas += copy_metadata("pyyaml")
datas += copy_metadata("julius")
datas += copy_metadata("lameenc")
datas += copy_metadata("einops")
datas += copy_metadata("hydra-core")
datas += copy_metadata("soundfile")
datas += copy_metadata("lhotse")

# Catch build failure on Intel Macs
try:
    datas += copy_metadata("torchcodec")
except Exception:
    print("torchcodec not installed, skipping its metadata")

# Allow transformers package to load __init__.py file dynamically:
# https://github.com/chidiwilliams/buzz/issues/272
datas += collect_data_files("transformers", include_py_files=True)

datas += collect_data_files("faster_whisper", include_py_files=True)
datas += collect_data_files("stable_whisper", include_py_files=True)
datas += collect_data_files("whisper")
datas += collect_data_files("demucs", include_py_files=True)
datas += collect_data_files("whisper_diarization", include_py_files=True)
datas += collect_data_files("deepmultilingualpunctuation", include_py_files=True)
datas += collect_data_files("ctc_forced_aligner", include_py_files=True, excludes=["build"])
datas += collect_data_files("nemo", include_py_files=True)
datas += collect_data_files("lightning_fabric", include_py_files=True)
datas += collect_data_files("pytorch_lightning", include_py_files=True)
datas += [("buzz/assets/*", "assets")]
datas += [("buzz/locale", "locale")]
datas += [("buzz/schema.sql", ".")]
datas += [("buzz/plugins/ai_summary", "plugins/ai_summary")]
datas += [("buzz/plugins/enhanced_language_detection", "plugins/enhanced_language_detection")]
datas += [("buzz/plugins/export_docx", "plugins/export_docx")]
datas += [("buzz/plugins/reexport_after_editing", "plugins/reexport_after_editing")]
datas += [("buzz/plugins/skip_already_transcribed", "plugins/skip_already_transcribed")]
datas += [("buzz/plugins/transcript_resizer", "plugins/transcript_resizer")]

block_cipher = None

DEBUG = os.environ.get("PYINSTALLER_DEBUG", "").lower() in ["1", "true"]
if DEBUG:
    options = [("v", None, "OPTION")]
else:
    options = []

def find_dependency(name: str) -> str:
    paths = os.environ["PATH"].split(os.pathsep)
    candidates = []
    for path in paths:
        exe_path = os.path.join(path, name)
        if os.path.isfile(exe_path):
            candidates.append(exe_path)

        # Check for chocolatery shims
        shim_path = os.path.normpath(os.path.join(path, "..", "lib", "ffmpeg", "tools", "ffmpeg", "bin", name))
        if os.path.isfile(shim_path):
            candidates.append(shim_path)

    if not candidates:
        return None

    # Pick the largest file
    return max(candidates, key=lambda f: os.path.getsize(f))

if CPU_INSTALLER:
    ffmpeg = Path(os.environ["BUZZ_CPU_FFMPEG_DIR"]).resolve()
    source_tools = runpy.run_path(str(license_root / "scripts" / "collect_windows_cpu_ffmpeg_sources.py"))
    receipt = source_tools["verified_lgpl_receipt"](ffmpeg)
    binaries = [(str(ffmpeg / name), ".") for name in ("ffmpeg.exe", "ffprobe.exe")]
    datas += [(str(path), "licenses/ffmpeg")
              for path in sorted(ffmpeg.glob("COPYING.*")) if path.is_file()]
    if (ffmpeg / "LICENSE.md").is_file():
        datas.append((str(ffmpeg / "LICENSE.md"), "licenses/ffmpeg"))
    receipt_path = ffmpeg / source_tools["RECEIPT"]
    licenses = source_tools["license_files"](ffmpeg, receipt["msys2_licenses"])
    datas.append((str(receipt_path), "licenses/ffmpeg"))
    datas += [(str(source), f"licenses/ffmpeg/{name.parent.as_posix()}")
              for source, name in licenses]
elif WINDOWS:
    binaries = [
        (find_dependency("ffmpeg.exe"), "."),
        (find_dependency("ffprobe.exe"), "."),
    ]
else:
    binaries = [
        (shutil.which("ffmpeg"), "."),
        (shutil.which("ffprobe"), "."),
    ]

whisper_binaries = (
    "build/windows-cpu/whisper-bin" if CPU_INSTALLER else "buzz/whisper_cpp"
)
binaries.append((f"{whisper_binaries}/*", "buzz/whisper_cpp"))

# Bundle a standalone Python interpreter for runtime pip installs (e.g. CUDA).
# We copy python.exe, DLLs, and the stdlib from the uv-managed base interpreter.
# The version is derived from the build interpreter so it tracks requires-python.
if platform.system() == "Windows":
    import sys as _sys
    _base = _sys.base_prefix  # e.g. .../uv/python/cpython-3.13.12-windows-x86_64-none
    _py_dll = f"python{_sys.version_info.major}{_sys.version_info.minor}.dll"
    _py_dest = "python"
    if os.path.isfile(os.path.join(_base, "python.exe")):
        binaries.append((os.path.join(_base, "python.exe"), _py_dest))
        binaries.append((os.path.join(_base, "python3.dll"), _py_dest))
        binaries.append((os.path.join(_base, _py_dll), _py_dest))
        for _vcrt in ("vcruntime140.dll", "vcruntime140_1.dll"):
            _vcrt_path = os.path.join(_base, _vcrt)
            if os.path.isfile(_vcrt_path):
                binaries.append((_vcrt_path, _py_dest))
        # Bundle DLLs directory (C extensions like _ssl, _socket, etc.)
        _dlls_dir = os.path.join(_base, "DLLs")
        if os.path.isdir(_dlls_dir):
            for _f in os.listdir(_dlls_dir):
                binaries.append((os.path.join(_dlls_dir, _f), os.path.join(_py_dest, "DLLs")))
        # Bundle standard library
        datas.append((os.path.join(_base, "Lib"), os.path.join(_py_dest, "Lib")))
    else:
        print(f"WARNING: Could not find bundleable Python at {_base}")

if platform.system() == "Windows":
    datas += [("dll_backup", "dll_backup")]
    datas += collect_data_files("msvc-runtime")
    datas += copy_metadata("ctranslate2")
    binaries += collect_dynamic_libs("ctranslate2")
    if CPU_INSTALLER:
        ct2_source = Path(SPECPATH) / "build" / "windows-cpu" / "native" / "ctranslate2-4.9.0"
        for dependency in (".", "third_party/cpu_features", "third_party/spdlog", "third_party/ruy",
                           "third_party/ruy/third_party/cpuinfo"):
            license_path = ct2_source / dependency / "LICENSE"
            datas.append((str(license_path), f"ctranslate2/licenses/{Path(dependency).name or 'ctranslate2'}"))
        datas += collect_data_files("editdistance", includes=["LICENSE"])
        python_license = Path(sys.base_prefix) / "LICENSE.txt"
        if python_license.is_file():
            datas.append((str(python_license), "licenses/CPython"))
        for project in ("whisper.cpp", "whisper_diarization", "deepmultilingualpunctuation"):
            notice = license_root / project / "LICENSE"
            if notice.is_file():
                datas.append((str(notice), f"licenses/{project}"))

    binaries.append(("dll_backup/SDL2.dll", "dll_backup"))

a = Analysis(
    ["main.py"],
    pathex=[cpu_sources] if CPU_INSTALLER else [],
    binaries=binaries,
    datas=datas,
    hiddenimports=[
        "dora", "dora.log",
        "julius", "julius.core", "julius.resample",
        "openunmix", "openunmix.filtering",
        "lameenc",
        "diffq",
        "einops",
        "hydra", "hydra.core", "hydra.core.global_hydra",
        "hydra_colorlog",
        "museval",
        "submitit",
        "treetable",
        "soundfile",
        "_soundfile_data",
        "lhotse",
    ] + (["numba._devicearray"] if CPU_INSTALLER else []),
    hookspath=["scripts/pyinstaller_cpu_hooks"] if CPU_INSTALLER else [],
    hooksconfig={},
    runtime_hooks=["scripts/pyinstaller_windows_site.py"] if CPU_INSTALLER else [],
    excludes=[
        "posthog",
        "av", "cuda", "nvidia", "nvtx", "vulkan", "numba.cuda", "numba_cuda",
        "nemo.collections.asr.parts.numba",
        "nemo.collections.asr.parts.submodules.cuda_graph_rnnt_greedy_decoding",
    ] if CPU_INSTALLER else ["posthog"],
    # Numba needs source locations for librosa functions that enable its cache.
    module_collection_mode={"librosa": "py"} if CPU_INSTALLER else {},
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)
if CPU_INSTALLER:
    cuda_dll = re.compile(
        r"^(?:cublas|cudart|cudnn|cufft|cufile|curand|cusolver|cusparse|"
        r"nccl|nvcuda|nvcuvid|nvencodeapi|nvjitlink|nvjpeg|nvrtc|nvml|npp|"
        r"nvtoolsext|nvtx|nvfatbin|cupti|"
        r"torch_cuda|c10_cuda|libbitsandbytes_cuda|ggml-cuda|cutensor|"
        r"libcuda|cuinj|cudadebugger).*\.dll$",
        re.IGNORECASE,
    )

    def is_cuda_payload(entry):
        target, source, _ = entry
        paths = (Path(target), Path(source))
        parts = [part.lower() for path in paths for part in path.parts]
        target_path = Path(target).as_posix().lower()
        return (
            any(
                part in {"av.libs", "cuda", "nvidia", "nvtx", "numba_cuda"}
                or part.startswith(("cuda_bindings", "cuda_pathfinder", "nvidia_"))
                for part in parts
            )
            or any(
                cuda_dll.match(path.name)
                or path.suffix.lower() in {".cu", ".cuh", ".ptx", ".cubin", ".fatbin"}
                for path in paths
            )
            or target_path.startswith("nemo/collections/asr/parts/numba/")
            or target_path.endswith("/cuda_graph_rnnt_greedy_decoding.py")
        )

    a.binaries = [entry for entry in a.binaries if not is_cuda_payload(entry)]
    a.datas = [entry for entry in a.datas if not is_cuda_payload(entry)]

    # The metadata identifies license files and also carries license text for
    # wheels that embed it in METADATA. Match native-only packages by file.
    module_distributions = packages_distributions()
    packaged_distributions = {
        canonicalize_name(package) for module, _, _ in a.pure
        for package in module_distributions.get(module.partition(".")[0], ())
    } | {"pyinstaller", "pyqt6", "pyqt6-qt6", "pyqt6-sip", "faster-whisper", "nemo-toolkit-asr"}
    packaged_files = {os.path.normcase(os.path.abspath(source))
                      for _, source, _ in a.binaries + a.datas}
    packaged_names = {Path(source).name.lower() for source in packaged_files}
    license_names = re.compile(r"^(licen[cs]es?|copying|notice|copyright|third.party.notices)([._-]|$)", re.I)
    seen_distributions = set()
    for distribution in distributions():
        name = canonicalize_name(distribution.name)
        if name in seen_distributions:
            continue
        seen_distributions.add(name)
        files = distribution.files or ()
        if name not in packaged_distributions and not any(
            file.name.lower() in packaged_names
            and os.path.normcase(os.path.abspath(distribution.locate_file(file))) in packaged_files
            for file in files
        ):
            continue
        for file in files:
            if ".." in file.parts or not (
                (file.name == "METADATA" and file.parent.suffix == ".dist-info")
                or "licenses" in file.parts
                or license_names.match(file.name)
            ):
                continue
            source = distribution.locate_file(file)
            if source.is_file():
                destination = f"licenses/python/{name}/{file.as_posix()}"
                a.datas.append((destination, str(source), "DATA"))

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    options,
    icon="./buzz/assets/gensub.ico",
    exclude_binaries=True,
    name=BUNDLE_NAME,
    debug=DEBUG,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=DEBUG,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=os.environ.get("BUZZ_CODESIGN_IDENTITY"),
    entitlements_file="entitlements.plist" if platform.system() == "Darwin" else None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name=BUNDLE_NAME,
)
app = BUNDLE(
    coll,
    name="Buzz.app",
    icon="./buzz/assets/buzz.icns",
    bundle_identifier="com.chidiwilliams.buzz",
    version=VERSION,
    info_plist={
        "CFBundleDisplayName": APP_NAME,
        "NSPrincipalClass": "NSApplication",
        "NSHighResolutionCapable": "True",
        "NSMicrophoneUsageDescription": f"Allow {APP_NAME} to record audio from your microphone.",
    },
)
