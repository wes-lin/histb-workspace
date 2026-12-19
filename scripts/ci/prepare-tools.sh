#!/bin/bash
set -euo pipefail
workspace=$(cd -- "$(dirname -- "$0")/../.." && pwd)
sdk=$(python3 "$workspace/scripts/workspace.py" path sdk)
cache=$workspace/cache/ci-tools
python3 "$workspace/scripts/fetch.py" "$workspace/scripts/ci/SOURCES.lock" --cache "$cache"
toolchain=$sdk/tools/linux/toolchains/aarch64-gcc12-linux-gnu
if [[ ! -x $toolchain/bin/aarch64-none-linux-gnu-gcc ]]; then
    mkdir -p "$toolchain"
    tar -xJf "$cache/arm-gnu-toolchain-12.2.rel1-x86_64-aarch64-none-linux-gnu.tar.xz" \
        --strip-components=1 -C "$toolchain"
fi
keyring=$workspace/build/ci/keyring
mkdir -p "$keyring"
dpkg-deb -x "$cache/debian-archive-keyring_2023.3+deb12u2_all.deb" "$keyring"
if [[ -n ${GITHUB_ENV:-} ]]; then
    printf 'HISIELEC_DEBIAN_KEYRING=%s\n' \
        "$keyring/usr/share/keyrings/debian-archive-keyring.gpg" >> "$GITHUB_ENV"
fi
"$toolchain/bin/aarch64-none-linux-gnu-gcc" --version | head -n 1
