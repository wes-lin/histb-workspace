#!/bin/bash
# Shared SDL2/ALSA development prefix for independent native ports.
set -euo pipefail
repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
source "$repo/../../scripts/target-env.sh"
python3 "$HISTB_WORKSPACE_ROOT/scripts/fetch.py" "$repo/SOURCES.lock" --cache "$HISTB_WORK_ROOT/cache/sources"
# Runtime fingerprints exclude their own previous package receipt.
# A distinct identity avoids recursively depending on the runtime being built.
saved_runtime=$HISTB_RUNTIME_PREFIX
export HISTB_RUNTIME_PREFIX=$HISTB_WORK_ROOT/staging/runtime/.fingerprint-input
if python3 "$HISTB_WORKSPACE_ROOT/scripts/port-package.py" current "$saved_runtime" --repo "$repo" >/dev/null 2>&1; then
  echo "Reuse verified shared runtime: $saved_runtime"; exit 0
fi
work=$HISTB_WORK_ROOT/build/runtime/mv200-vendor-glibc222
case "$work" in "$HISTB_WORK_ROOT/build/"*) rm -rf "$work";; *) exit 2;; esac
mkdir -p "$work/alsa" "$work/sdl" "$work/install"
archive=$HISTB_SDK_ROOT/third_party/open_source/alsa-lib-1.0.28.tar.bz2
printf '%s  %s\n' 3c074b85dde1b30e78ef4995579765833e5b693fbbd8f834c335e080cb734a6d "$archive" | sha256sum -c --status
tar xf "$archive" -C "$work"
patch -d "$work/alsa-lib-1.0.28" -p1 --batch --fuzz=0 < "$repo/patches/alsa-relocatable-config.patch"
(cd "$work/alsa"; "$work/alsa-lib-1.0.28/configure" --host="$HISTB_HOST_TRIPLET" \
 --prefix=/opt/histb-runtime --enable-shared --disable-static --disable-python
 make -j"${HISTB_JOBS:-4}"; make DESTDIR="$work/install" install)
prefix=$work/install/opt/histb-runtime
tar xf "$HISTB_WORK_ROOT/cache/sources/SDL2-2.0.9.tar.gz" -C "$work"
for patch in 001-enable_mali HiSTB evdev-scan; do
 patch -d "$work/SDL2-2.0.9" -p1 --batch --fuzz=0 < "$repo/patches/SDL2-git-$patch.patch"
done
(cd "$work/sdl"
 export CPPFLAGS="$CPPFLAGS -DEGL_API_FBDEV=1 -DEGL_API_UTGARD=1 -I$prefix/include"
 export LDFLAGS="$LDFLAGS -L$prefix/lib -Wl,-rpath-link,$prefix/lib"
 export PKG_CONFIG=false
 "$work/SDL2-2.0.9/configure" --host="$HISTB_HOST_TRIPLET" --prefix=/opt/histb-runtime \
 --enable-shared --disable-static --enable-threads --enable-alsa --enable-alsa-shared \
 --disable-oss --disable-diskaudio --disable-dummyaudio --disable-pulseaudio --disable-jack \
 --disable-esd --disable-arts --disable-nas --disable-sndio --disable-dbus --disable-ime \
 --disable-libudev --disable-ibus --disable-fcitx --disable-video-x11 --disable-video-wayland \
 --disable-video-mir --disable-video-directfb --disable-video-kmsdrm --disable-video-vivante \
 --disable-video-vulkan --disable-video-opengles1 --enable-video-opengles2 \
 --enable-video-opengles --enable-video-mali --enable-joystick --disable-haptic --disable-sensor --disable-rpath
 make -j"${HISTB_JOBS:-4}"; make DESTDIR="$work/install" install)
mkdir -p "$prefix/share/licenses"
cp "$work/alsa-lib-1.0.28/COPYING" "$prefix/share/licenses/ALSA-COPYING"
cp "$work/SDL2-2.0.9/COPYING.txt" "$prefix/share/licenses/SDL2-COPYING.txt"
"$HISTB_WORKSPACE_ROOT/scripts/check-elf-abi.sh" "$prefix/lib/libSDL2-2.0.so.0.9.0" "$prefix/lib/libasound.so.2.0.0"
python3 "$HISTB_WORKSPACE_ROOT/scripts/port-package.py" record "$prefix" --repo "$repo"
mkdir -p "$(dirname "$saved_runtime")"
previous=$saved_runtime.previous
[[ ! -e $previous ]] || { echo "Previous runtime backup exists: $previous" >&2; exit 1; }
if [[ -d $saved_runtime ]]; then mv "$saved_runtime" "$previous"; fi
mv "$prefix" "$saved_runtime"
rm -rf "$previous"
echo "Shared runtime installed: $saved_runtime"
