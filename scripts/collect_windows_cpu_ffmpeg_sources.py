"""Record MSYS2 link inputs at build time and collect corresponding sources."""

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path, PurePosixPath
from urllib.request import urlopen
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
PROGRAMS = ("ffmpeg", "ffprobe")
RECEIPT = "ffmpeg-source-receipt.json"
MSYS2_SOURCE = "https://repo.msys2.org/mingw/sources/"
UCRT_PACKAGE_PREFIX = "mingw-w64-ucrt-x86_64-"
REQUIRED_LIBRARIES = {"libmp3lame.a", "libz.a", "libopus.a", "libdav1d.a"}
SPLIT_PACKAGES = {"gcc-libs": "gcc", "libwinpthread": "winpthreads", "libx264": "x264"}
MSYS2_LICENSES = "msys2-licenses"
FFMPEG_VERSION = "8.1"
FFMPEG_SOURCE = f"ffmpeg-{FFMPEG_VERSION}.tar.xz"
FFMPEG_DIGEST = "b072aed6871998cce9b36e7774033105ca29e33632be5b6347f3206898e0756a"
LGPL_21_NOTICE = (
    "GNU Lesser General Public License as published by the Free Software Foundation; "
    "either version 2.1 of the License, or (at your option) any later version."
)
BUILD_SCRIPTS = ("build_windows_cpu_ffmpeg.sh", Path(__file__).name)


def sha256(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def output(*command: str) -> str:
    return subprocess.check_output(command, encoding="utf-8").strip()


def build_configuration(binary: Path) -> list[str]:
    config = output(str(binary), "-hide_banner", "-buildconf")
    return [line.strip() for line in config.splitlines() if line.lstrip().startswith("--")]


def checked_receipt_fields(directory: Path, receipt: dict) -> list[tuple[Path, PurePosixPath]]:
    """Check every receipt field that `bundle` needs, so packaging and bundling agree."""
    scripts = receipt.get("build_scripts")
    if not isinstance(scripts, dict) or set(scripts) != set(BUILD_SCRIPTS):
        raise ValueError(f"Receipt must record SHA-256 values for {', '.join(BUILD_SCRIPTS)}.")
    for name in BUILD_SCRIPTS:
        if sha256(ROOT / "scripts" / name) != scripts[name]:
            raise ValueError(f"{name} differs from the recorded build.")
    packages = receipt.get("msys2_packages")
    if not isinstance(packages, dict) or not packages:
        raise ValueError("Receipt must list the MSYS2 packages linked into FFmpeg.")
    for package, entry in packages.items():
        if not isinstance(entry, dict) or not isinstance(entry.get("version"), str):
            raise ValueError(f"Missing version for MSYS2 package {package!r}.")
        source_archive(package, entry["version"])
    licenses = license_files(directory, receipt.get("msys2_licenses"))
    if not licenses:
        raise ValueError("Receipt must list the MSYS2 license files.")
    return licenses


def verified_lgpl_receipt(directory: Path) -> dict:
    """Require the source receipt and check the two executables before packaging."""
    directory = directory.resolve()
    receipt_path = directory / RECEIPT
    if not receipt_path.is_file():
        raise ValueError(f"Missing {receipt_path}. Build the pair with scripts/build_windows_cpu_ffmpeg.sh.")
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    expected_source = {"archive": FFMPEG_SOURCE, "sha256": FFMPEG_DIGEST}
    if not isinstance(receipt, dict) or receipt.get("ffmpeg_source") != expected_source:
        raise ValueError(f"Expected a source receipt for {FFMPEG_SOURCE}: {receipt_path}")
    hashes = receipt.get("binaries")
    if not isinstance(hashes, dict):
        raise ValueError(f"Missing binary SHA-256 values in {receipt_path}")

    for program in PROGRAMS:
        binary = directory / f"{program}.exe"
        if sha256(binary) != hashes.get(binary.name):
            raise ValueError(f"{binary} SHA-256 differs from the source receipt.")

    for program in PROGRAMS:
        binary = directory / f"{program}.exe"
        flags = build_configuration(binary)
        if not flags or flags != receipt.get("build_configuration"):
            raise ValueError(f"{binary} build configuration differs from the source receipt.")
        for flag in flags:
            option = flag.partition("=")[0]
            if option in {"--enable-gpl", "--enable-version3", "--enable-nonfree", "--enable-libx264"}:
                raise ValueError(f"{binary} uses {flag}, which is incompatible with the release notice.")
        version = output(str(binary), "-version").split()
        if version[:3] != [program, "version", FFMPEG_VERSION]:
            raise ValueError(f"{binary} must identify itself as {program} {FFMPEG_VERSION}.")
        license_text = " ".join(output(str(binary), "-hide_banner", "-L").split())
        if LGPL_21_NOTICE not in license_text:
            raise ValueError(f"{binary} must report LGPL-2.1-or-later.")

    checked_receipt_fields(directory, receipt)
    return receipt


def link_inputs(directory: Path) -> set[str]:
    directory = directory.resolve()
    inputs = set()
    for program in PROGRAMS:
        link_map = directory / f"{program}_g.exe.map"
        for line in link_map.read_text(encoding="utf-8").splitlines():
            if not line.startswith("LOAD "):
                continue
            name = line.removeprefix("LOAD ").strip()
            if not name.endswith((".a", ".o")):
                continue
            # GNU ld can print either an MSYS path or a native Windows path.
            native = output("cygpath", "-am", name) if name.startswith("/") else name
            path = (directory / native).resolve()
            if not path.is_relative_to(directory):
                inputs.add(path.as_posix())
    missing = REQUIRED_LIBRARIES - {Path(path).name for path in inputs}
    if missing:
        raise ValueError(f"Missing static libraries in linker maps: {', '.join(sorted(missing))}")
    return inputs


def source_archive(package: str, version: str) -> str:
    if not package.startswith(UCRT_PACKAGE_PREFIX):
        raise ValueError(f"Link input is owned by a package outside MSYS2 UCRT64: {package}")
    name = package.removeprefix(UCRT_PACKAGE_PREFIX)
    name = SPLIT_PACKAGES.get(name, name)
    release = version.rsplit(":", maxsplit=1)[-1]  # Source filenames omit the epoch.
    if not re.fullmatch(r"[A-Za-z0-9+_.-]+", f"{name}-{release}"):
        raise ValueError(f"Invalid MSYS2 package version: {package} {version}")
    return f"mingw-w64-{name}-{release}.src.tar.zst"


def license_files(directory: Path, names: list[str]) -> list[tuple[Path, PurePosixPath]]:
    """Validate receipt paths before using them as source files or archive names."""
    if not isinstance(names, list):
        raise ValueError("msys2_licenses must be a list of relative file paths.")
    root = directory.resolve() / MSYS2_LICENSES
    files = []
    for name in names:
        if not isinstance(name, str) or "\\" in name or ":" in name:
            raise ValueError(f"Invalid MSYS2 license path: {name!r}")
        relative = PurePosixPath(name)
        parts = relative.parts
        if (len(parts) < 2 or parts[0] != MSYS2_LICENSES or ".." in parts
                or relative.as_posix() != name):
            raise ValueError(f"Invalid MSYS2 license path: {name!r}")
        source = root.joinpath(*parts[1:]).resolve()
        if not source.is_relative_to(root) or not source.is_file():
            raise ValueError(f"MSYS2 license must be a file under {MSYS2_LICENSES}/: {name!r}")
        files.append((source, relative))
    return files


def record(directory: Path) -> None:
    archive = directory.parent / FFMPEG_SOURCE
    if sha256(archive) != FFMPEG_DIGEST:
        raise ValueError(f"Unexpected SHA-256 for {archive}")

    paths = output("cygpath", "-u", *sorted(link_inputs(directory))).splitlines()
    owners = sorted(set(output("pacman", "-Qoq", "--", *paths).splitlines()))
    packages = {}
    licenses = []
    for row in output("pacman", "-Q", "--", *owners).splitlines():
        package, version = row.split()
        archive_name = source_archive(package, version)
        packages[package] = {"version": version, "archive": archive_name}

        for path in output("pacman", "-Qlq", "--", package).splitlines():
            if "/share/licenses/" not in path or path.endswith("/"):
                continue
            native = Path(output("cygpath", "-am", path))
            if native.is_file():
                target = Path(MSYS2_LICENSES, archive_name.removesuffix(".src.tar.zst"),
                              path.split("/share/licenses/", maxsplit=1)[1])
                destination = directory / target
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(native, destination)
                licenses.append(target.as_posix())

    configurations = [build_configuration(directory / f"{name}.exe") for name in PROGRAMS]
    if not configurations[0] or configurations[0] != configurations[1]:
        raise ValueError("FFmpeg and FFprobe must have the same build configuration.")
    receipt = {
        "ffmpeg_source": {"archive": archive.name, "sha256": FFMPEG_DIGEST},
        "binaries": {f"{name}.exe": sha256(directory / f"{name}.exe") for name in PROGRAMS},
        "build_configuration": configurations[0],
        "build_scripts": {name: sha256(ROOT / "scripts" / name) for name in BUILD_SCRIPTS},
        "msys2_packages": packages,
        "msys2_licenses": sorted(set(licenses)),
    }
    (directory / RECEIPT).write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(f"Recorded FFmpeg source provenance in {directory / RECEIPT}")


def bundle(directory: Path, destination: Path) -> None:
    receipt = verified_lgpl_receipt(directory)
    licenses = checked_receipt_fields(directory, receipt)
    archive = directory.parent / FFMPEG_SOURCE
    if sha256(archive) != FFMPEG_DIGEST:
        raise ValueError(f"Unexpected SHA-256 for {archive}")

    sources = {source_archive(package, entry["version"])
               for package, entry in receipt["msys2_packages"].items()}
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as temporary:
        stage = Path(temporary)
        with ZipFile(stage / destination.name, "w") as zipped:
            zipped.write(archive, archive.name)
            for name in sorted(sources):
                url = MSYS2_SOURCE + name
                download = stage / name
                with urlopen(url, timeout=60) as response, download.open("wb") as file:
                    shutil.copyfileobj(response, file)
                zipped.write(download, f"msys2/{name}")
                receipt.setdefault("downloaded_sources", {})[name] = {
                    "url": url, "sha256": sha256(download),
                }
                download.unlink()
            zipped.writestr(RECEIPT, json.dumps(receipt, indent=2) + "\n")
            for source, name in licenses:
                zipped.write(source, name.as_posix())
            for name in BUILD_SCRIPTS:
                zipped.write(ROOT / "scripts" / name, f"scripts/{name}")
        (stage / destination.name).replace(destination)
    print(f"Corresponding FFmpeg source: {destination}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("record", help="Record the linked packages in the UCRT64 build environment.")
    bundle_command = commands.add_parser("bundle", help="Write the verified build's source ZIP.")
    for command in commands.choices.values():
        command.add_argument("directory", type=Path, help="Directory with FFmpeg and FFprobe.")
    bundle_command.add_argument("destination", type=Path, help="Destination ZIP file.")
    args = parser.parse_args()
    directory = args.directory.resolve()
    try:
        if args.command == "record":
            record(directory)
        else:
            bundle(directory, args.destination.resolve())
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"FFmpeg source collection failed: {exc}\n")


if __name__ == "__main__":
    main()
