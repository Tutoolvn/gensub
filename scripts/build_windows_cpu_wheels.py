"""Build the locked native wheels used by the Windows CPU installer."""

import base64
import csv
import hashlib
import io
import os
import shutil
import subprocess
import sys
import sysconfig
import tarfile
import tempfile
import tomllib
from pathlib import Path
from urllib.request import urlretrieve
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
CT2_VERSION = "4.9.0+buzzcpu"
CT2_ARCHIVES = (
    (".", "OpenNMT/CTranslate2", "refs/tags/v4.9.0",
     "f00d80d10d6ca46b310fa68fa23d36fb34b9cfc6758b6ae5242b3ba89e67a6f7"),
    ("third_party/cpu_features", "google/cpu_features", "8a494eb1e158ec2050e5f699a504fbc9b896a43b",
     "9b2019dae7608630ab985129a5c3263fc788e4f82e26965a8d8c33b8c035802e"),
    ("third_party/spdlog", "gabime/spdlog", "76fb40d95455f249bd70824ecfcae7a8f0930fa3",
     "4530d53b86d45228a5b8982a8f4fe7d95d3ba8e1944858d3f663732c7e949cb7"),
    ("third_party/ruy", "google/ruy", "363f252289fb7a1fba1703d99196524698cb884d",
     "3c2181c9134896784d5d0494e2638c43127de4da2ddf81b3a64c06311fb17432"),
    ("third_party/ruy/third_party/cpuinfo", "pytorch/cpuinfo", "082deffc80ce517f81dc2f3aebe6ba671fcd09c9",
     "4379348ec3127b37e854a0a66f85ea1d3c606e5f3a6dce235dc9c69ce663c026"),
)


def sha256(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def fetch_verified(url: str, path: Path, digest: str) -> None:
    if path.is_file() and sha256(path) == digest:
        return
    partial = path.with_suffix(".tmp")
    urlretrieve(url, partial)
    if sha256(partial) != digest:
        raise SystemExit(f"Unexpected SHA-256 for {url}")
    partial.replace(path)


def extract_source(archive: Path, directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive) as bundle:
        for member in bundle:
            member.name = member.name.partition("/")[2]
            if member.name:
                bundle.extract(member, directory, filter="data")


def run(*command: str) -> None:
    subprocess.run(command, cwd=ROOT, check=True)


def pack_wheel(directory: Path, name: str, version: str, metadata: str, output: Path) -> Path:
    abi = f"cp{sys.version_info.major}{sys.version_info.minor}"
    tag = f"{abi}-{abi}-{sysconfig.get_platform().replace('-', '_')}"
    dist = f"{name}-{version}.dist-info"
    path = output / f"{name}-{version}-{tag}.whl"
    partial = path.with_suffix(".tmp")
    records = io.StringIO(newline="")
    record = csv.writer(records)
    entries = {file.relative_to(directory).as_posix(): file.read_bytes()
               for file in sorted(directory.rglob("*")) if file.is_file()}
    entries[f"{dist}/METADATA"] = metadata.encode("utf-8")
    entries[f"{dist}/WHEEL"] = (
        f"Wheel-Version: 1.0\nGenerator: Buzz\nRoot-Is-Purelib: false\nTag: {tag}\n"
    ).encode("ascii")
    with ZipFile(partial, mode="w", compression=ZIP_DEFLATED) as wheel:
        for filename, data in entries.items():
            digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
            wheel.writestr(filename, data)
            record.writerow((filename, f"sha256={digest}", len(data)))
        record.writerow((f"{dist}/RECORD", "", ""))
        wheel.writestr(f"{dist}/RECORD", records.getvalue().encode("utf-8"))
    partial.replace(path)
    print(f"Built {path.name} SHA-256 {sha256(path)}", flush=True)
    return path


def build_ctranslate2(build: Path) -> Path:
    import pybind11

    source = build / "ctranslate2-4.9.0"
    archives = []
    for destination, repository, revision, digest in CT2_ARCHIVES:
        url = f"https://codeload.github.com/{repository}/tar.gz/{revision}"
        archive = build / f"{repository.split('/')[-1]}-{revision.split('/')[-1]}.tar.gz"
        fetch_verified(url, archive, digest)
        archives.append((destination, archive))
    # Keep the source path stable so cmake can reuse unchanged object files.
    with tempfile.TemporaryDirectory(prefix="ct2-source-", dir=build) as temporary:
        prepared = Path(temporary) / "source"
        for destination, archive in archives:
            extract_source(archive, prepared / destination)
        shutil.copytree(prepared, source, dirs_exist_ok=True, copy_function=copy_source_file)
    cmake_build = build / "ct2"
    run(
        "cmake", "--fresh", "-S", str(ROOT / "scripts" / "ctranslate2_cpu"), "-B", str(cmake_build),
        "-DCMAKE_BUILD_TYPE=Release", "-DCMAKE_POLICY_VERSION_MINIMUM=3.5",
        f"-DCT2_SOURCE={source}", f"-DPython_EXECUTABLE={sys.executable}",
        f"-Dpybind11_DIR={pybind11.get_cmake_dir()}",
    )
    run("cmake", "--build", str(cmake_build), "--config", "Release", "--parallel", "5")
    with tempfile.TemporaryDirectory(prefix="ct2-wheel-", dir=build) as temporary:
        directory = Path(temporary)
        package = directory / "ctranslate2"
        shutil.copytree(source / "python" / "ctranslate2", package)
        shutil.copy2(source / "LICENSE", package / "LICENSE")
        version_file = package / "version.py"
        version_file.write_text(version_file.read_text(encoding="utf-8").replace("4.9.0", CT2_VERSION), encoding="utf-8")
        run("cmake", "--install", str(cmake_build), "--config", "Release", "--prefix", str(package),
            "--component", "buzz_cpu")
        metadata = (
            f"Metadata-Version: 2.1\nName: ctranslate2\nVersion: {CT2_VERSION}\n"
            "Summary: CTranslate2 inference engine built for CPU\nLicense: MIT\nRequires-Python: >=3.9\n"
            "Requires-Dist: setuptools\nRequires-Dist: numpy\nRequires-Dist: pyyaml>=5.3,<7\n"
        )
        return pack_wheel(directory, "ctranslate2", CT2_VERSION, metadata, build)


def copy_source_file(source: str, destination: str) -> None:
    if not Path(destination).is_file() or sha256(Path(source)) != sha256(Path(destination)):
        shutil.copy2(source, destination)


def build_editdistance(build: Path, zig: str) -> Path:
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    dependency = next(package for package in lock["package"] if package["name"] == "editdistance")
    version = dependency["version"]
    archive = build / f"editdistance-{version}.tar.gz"
    fetch_verified(dependency["sdist"]["url"], archive, dependency["sdist"]["hash"].removeprefix("sha256:"))
    with tempfile.TemporaryDirectory(prefix="editdistance-", dir=build) as temporary:
        directory = Path(temporary)
        source = directory / "source"
        extract_source(archive, source)
        code = source / "src" / "editdistance"
        generated = directory / "bycython.cpp"
        package = directory / "wheel" / "editdistance"
        package.mkdir(parents=True)
        shutil.copy2(code / "__init__.py", package)
        shutil.copy2(source / "LICENSE", package)
        run(os.environ.get("UV", "uv"), "run", "--no-sync", "--with", "cython==3.3.1", "python", "-m", "cython",
            "--cplus", "-3", "--module-name", "editdistance.bycython", "-o", str(generated), str(code / "bycython.pyx"))
        python_library = Path(sys.base_prefix) / "libs" / f"python{sys.version_info.major}{sys.version_info.minor}.lib"
        run(zig, "c++", "-target", "x86_64-windows-gnu", "-O2", "-shared", "-std=c++17",
            "-I", sysconfig.get_path("include"), "-I", str(code), str(generated), str(code / "_editdistance.cpp"),
            str(python_library), "-o", str(package / f"bycython{sysconfig.get_config_var('EXT_SUFFIX')}"))
        return pack_wheel(directory / "wheel", "editdistance", version,
                          (source / "PKG-INFO").read_text(encoding="utf-8"), build)
