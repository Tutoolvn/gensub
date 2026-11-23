"""Audit a Windows CPU bundle, optionally after extracting its Inno installer."""

import argparse
import gettext
import json
import re
import subprocess
from pathlib import Path
from types import CodeType

import pefile
from PyInstaller.archive.readers import CArchiveReader

CUDA_LIBRARY = (
    rb"(?:cublas|cudart|cudnn|cufft|cufile|curand|cusolver|cusparse|nccl|nvcuda|nvcuvid|"
    rb"nvencodeapi|nvjitlink|nvjpeg|nvrtc|nvml|npp|nvtoolsext|nvtx|nvfatbin|cupti|torch_cuda|"
    rb"c10_cuda|libbitsandbytes_cuda|ggml-cuda|cutensor|libcuda|cuinj|cudadebugger)"
    rb"[a-z0-9_.-]*\.dll"
)
CUDA_DLL = re.compile(CUDA_LIBRARY, re.I)
CUDA_DLL_STRING = re.compile(rb"\b" + CUDA_LIBRARY + rb"$", re.I)
CUDA_SYMBOLS = (b"nvFatBinSegment", b"__nv_fatbin", b"__nv_relfatbin", b"cuLaunchKernel",
                b"cuModuleLoadData", b"cudaLaunchKernel", b"nvrtcCompileProgram", b".target sm_")
CUDA_FATBIN_HEADER = b"\x50\xed\x55\xba\x01\x00\x10\x00"
CUDA_SOURCE = re.compile(r"\b__global__\b|@\s*(?:numba\.)?cuda\.jit\b|\.target\s+sm_\d+\b")
FORBIDDEN_MODULES = (
    "av", "cuda", "nvidia", "nvtx", "numba_cuda", "numba.cuda", "nemo.collections.asr.parts.numba",
    "nemo.collections.asr.parts.submodules.cuda_graph_rnnt_greedy_decoding",
)
GPU_DIRECTORIES = {"av.libs", "cuda", "nvidia", "nvtx", "numba_cuda"}
GPU_EXTENSIONS = {".cu", ".cuh", ".ptx", ".cubin", ".fatbin"}


def forbidden_path(path: Path) -> bool:
    parts = tuple(part.casefold() for part in path.parts)
    return (
        path.suffix.casefold() in GPU_EXTENSIONS
        or CUDA_DLL.fullmatch(path.name.encode("utf-8")) is not None
        or any(part in GPU_DIRECTORIES or part.startswith(("cuda_bindings", "cuda_pathfinder", "nvidia_"))
               for part in parts)
        or path.stem == "cuda_graph_rnnt_greedy_decoding"
        or "nemo/collections/asr/parts/numba/" in path.as_posix()
    )


def native_cuda_marker(file: Path, *, qt_media_plugin: bool = False) -> str | None:
    with pefile.PE(str(file), fast_load=True) as pe:
        pe.parse_data_directories(directories=[
            pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"],
            pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT"],
        ])
        for table in ("DIRECTORY_ENTRY_IMPORT", "DIRECTORY_ENTRY_DELAY_IMPORT"):
            for entry in getattr(pe, table, ()):
                if CUDA_DLL.fullmatch(entry.dll):
                    return entry.dll.decode("ascii")
        for section in pe.sections:
            if section.Name.lower().startswith((b".nv_fat", b".nvfat", b".nv_relf")):
                return section.Name.decode("ascii").rstrip("\0")
        if file.suffix == ".exe" and not pe.is_exe():
            raise ValueError(f"Invalid Windows executable: {file}")
    with file.open("rb") as stream:
        tail = b""
        while block := stream.read(8 * 1024 * 1024):
            data = tail + block
            if CUDA_FATBIN_HEADER in data:
                return "CUDA fatbin header"
            for symbol in CUDA_SYMBOLS:
                if symbol in data:
                    return symbol.decode("ascii")
            lowered = data.lower()
            for ending in (b".dll", b".\0d\0l\0l\0"):
                offset = 0
                while (index := lowered.find(ending, offset)) >= 0:
                    offset = index + len(ending)
                    start = index - min(index, 80 if len(ending) == 4 else 160)
                    candidate = lowered[start:offset]
                    if len(ending) == 8:
                        candidate = candidate[(index - start) % 2:].decode("utf-16-le", errors="replace").encode("ascii", errors="replace")
                    if (match := CUDA_DLL_STRING.search(candidate)) and not (
                        qt_media_plugin and match.group() == b"nvml.dll"
                    ):
                        return match.group().decode("ascii")
            tail = data[-160:]
    return None


def code_has_cuda_kernel(code: CodeType) -> bool:
    return any(CUDA_SOURCE.search(value) if isinstance(value, str) else
               code_has_cuda_kernel(value) if isinstance(value, CodeType) else False
               for value in code.co_consts)


def audit_bundle(app: Path) -> dict:
    internal = app / "_internal"
    catalog = internal / "locale" / "vi_VN" / "LC_MESSAGES" / "buzz.mo"
    with catalog.open("rb") as stream:
        if gettext.GNUTranslations(stream).info().get("language") != "vi_VN":
            raise SystemExit(f"Invalid Vietnamese catalog: {catalog}")
    ct2_extensions = list((internal / "ctranslate2").glob("_ext*.pyd"))
    if len(ct2_extensions) != 1:
        raise SystemExit(f"Expected one CTranslate2 extension, found {ct2_extensions}")
    pyz = CArchiveReader(str(app / "GenSub.exe")).open_embedded_archive("PYZ.pyz")
    problems = []
    qt_media = Path("_internal/PyQt6/Qt6/plugins/multimedia/ffmpegmediaplugin.dll")
    for module in pyz.toc:
        if any(module == prefix or module.startswith(prefix + ".") for prefix in FORBIDDEN_MODULES):
            problems.append(module)
        elif module.startswith("nemo.") and (code := pyz.extract(module)) is not None:
            if isinstance(code, CodeType) and code_has_cuda_kernel(code):
                problems.append(f"{module}: embedded CUDA kernel")
    checked = 0
    for file in app.rglob("*"):
        if not file.is_file():
            continue
        relative = file.relative_to(app)
        if forbidden_path(relative):
            problems.append(str(relative))
        elif file.suffix.casefold() in {".exe", ".dll", ".pyd"}:
            # Qt's plugin contains one optional driver probe. The CPU runtime
            # hook disables its device enumeration, while software playback
            # still uses this plugin. Imports and any actual CUDA payload fail.
            if marker := native_cuda_marker(file, qt_media_plugin=relative == qt_media):
                problems.append(f"{relative}: {marker}")
            checked += 1
        elif file.suffix == ".py" and "nemo" in relative.parts:
            if CUDA_SOURCE.search(file.read_text(encoding="utf-8")):
                problems.append(f"{relative}: embedded CUDA kernel")
    if problems:
        raise SystemExit("CUDA payload detected:\n" + "\n".join(sorted(problems)))
    result = {"bundle": str(app), "native_files": checked, "python_modules": len(pyz.toc),
              "vietnamese_catalog": str(catalog.relative_to(app))}
    print(json.dumps(result), flush=True)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("payload", type=Path, help="Portable bundle directory or installer executable")
    parser.add_argument("--unpacker", type=Path, help="Path to innounp.exe")
    parser.add_argument("--output", type=Path, help="New directory for extracted installer files")
    args = parser.parse_args()
    if args.payload.is_dir():
        audit_bundle(args.payload)
        return
    if args.unpacker is None or args.output is None:
        parser.error("Auditing an installer requires --unpacker and --output")
    args.output.mkdir(parents=True)
    options = ["-a", "-b", "-o", "-u", str(args.payload.resolve())]
    for action, flags in (("test", ["-t", "-q"]), ("extract", ["-x", "-q", "-y", f"-d{args.output.resolve()}"])):
        with (args.output / f"installer-{action}.log").open("wb") as log:
            subprocess.run([str(args.unpacker.resolve()), *flags, *options],
                           stdout=log, stderr=subprocess.STDOUT, check=True)
    audit_bundle(args.output / "{app}")


if __name__ == "__main__":
    main()
