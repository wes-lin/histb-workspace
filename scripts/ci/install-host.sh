#!/bin/bash
# Dependency installation and space reclamation for disposable GitHub VMs only.
set -euo pipefail
[[ ${GITHUB_ACTIONS:-} = true && ${RUNNER_ENVIRONMENT:-} = github-hosted ]] || {
    echo 'This setup script is only for GitHub-hosted runners.' >&2; exit 2;
}
[[ $(uname -m) = x86_64 ]] || { echo 'An x86_64 runner is required.' >&2; exit 2; }
sudo -n true
df -h .
sudo rm -rf /usr/local/lib/android /usr/share/dotnet /opt/ghc /usr/local/.ghcup
sudo apt-get update
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    build-essential gcc-multilib g++-multilib git git-lfs curl wget rsync patch \
    make cmake ninja-build pkg-config gettext bison flex gawk bc perl \
    python3 python3-pip python3-setuptools python3-venv python-is-python3 \
    autoconf automake autotools-dev libtool libtool-bin autopoint texinfo \
    file cpio unzip zip xz-utils zstd gzip tar bzip2 device-tree-compiler \
    u-boot-tools e2fsprogs dosfstools kmod debootstrap qemu-user-static \
    binfmt-support debian-archive-keyring libssl-dev libelf-dev zlib1g-dev \
    libncurses-dev libtinfo5 libc6-i386 lib32z1 gperf libgmp-dev libmpc-dev \
    libmpfr-dev intltool uuid-dev libcap-dev nasm swig libpcre3
git lfs install --skip-repo
sudo update-binfmts --enable qemu-aarch64
df -h .
