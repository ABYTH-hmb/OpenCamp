#!/usr/bin/env bash
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
build="$root/build"
prefix="$build/uvc-aarch64"
zig=${ZIG:-zig}
zig=$(command -v "$zig")
cc="$zig cc -target aarch64-linux-musl"
mkdir -p "$build" "$prefix" "$build/uvc-libusb-build"

if [[ ! -x "$build/libusb-1.0.28/configure" ]]; then
    curl -fsSL https://codeload.github.com/libusb/libusb/tar.gz/refs/tags/v1.0.28 |
        tar -xz -C "$build"
    (cd "$build/libusb-1.0.28" && ./bootstrap.sh)
fi
if [[ ! -f "$build/libuvc-0.0.7/CMakeLists.txt" ]]; then
    curl -fsSL https://codeload.github.com/libuvc/libuvc/tar.gz/refs/tags/v0.0.7 |
        tar -xz -C "$build"
fi

(
    cd "$build/uvc-libusb-build"
    CC="$cc" "$build/libusb-1.0.28/configure" --host=aarch64-linux-musl \
        --disable-udev --disable-shared --enable-static --prefix="$prefix"
    make -j"${JOBS:-4}"
    make install
)

PKG_CONFIG_LIBDIR="$prefix/lib/pkgconfig" cmake -S "$build/libuvc-0.0.7" \
    -B "$build/uvc-libuvc-build" -DCMAKE_POLICY_VERSION_MINIMUM=3.5 \
    -DCMAKE_SYSTEM_NAME=Linux -DCMAKE_SYSTEM_PROCESSOR=aarch64 \
    -DCMAKE_C_COMPILER="$zig" -DCMAKE_C_COMPILER_ARG1=cc \
    -DCMAKE_C_FLAGS="-target aarch64-linux-musl" -DCMAKE_BUILD_TARGET=Static \
    -DCMAKE_PREFIX_PATH="$prefix" -DBUILD_EXAMPLE=OFF
cmake --build "$build/uvc-libuvc-build" --target uvc_static -j"${JOBS:-4}"
"$zig" cc -target aarch64-linux-musl -static -O2 -s -std=c11 -Wall -Wextra -Werror \
    -I"$build/libuvc-0.0.7/include" -I"$build/uvc-libuvc-build/include" \
    "$root/uvc/uvc_mjpeg.c" "$build/uvc-libuvc-build/libuvc.a" \
    "$prefix/lib/libusb-1.0.a" -pthread -o "$build/uvc_mjpeg-aarch64"
