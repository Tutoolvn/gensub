#!/usr/bin/env bash
set -euo pipefail

# Run from the repository root in an MSYS2 UCRT64 shell with the compiler,
# make, pkgconf, NASM and the static LAME, zlib, x264, Opus and dav1d libraries.
build_dir="$(pwd)/build/windows-cpu/media"
archive="$build_dir/ffmpeg-8.1.tar.xz"
checksum=b072aed6871998cce9b36e7774033105ca29e33632be5b6347f3206898e0756a
mkdir -p "$build_dir"
if ! printf '%s  %s\n' "$checksum" "$archive" | sha256sum --check --status; then
    curl --fail --location --retry 3 https://ffmpeg.org/releases/ffmpeg-8.1.tar.xz --output "$archive.tmp"
    printf '%s  %s\n' "$checksum" "$archive.tmp" | sha256sum --check
    mv "$archive.tmp" "$archive"
fi
tar -xf "$archive" -C "$build_dir"
cd "$build_dir/ffmpeg-8.1"

./configure --target-os=mingw32 --arch=x86_64 --disable-autodetect \
    --disable-hwaccels --disable-ffplay --disable-doc --disable-debug \
    --disable-shared --enable-static --extra-ldflags=-static \
    --enable-libmp3lame --enable-zlib --enable-schannel --enable-gpl \
    --enable-libx264 --enable-libopus --enable-libdav1d --pkg-config-flags=--static
make -j"$(nproc)" ffmpeg.exe ffprobe.exe
