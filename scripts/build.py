#!/usr/bin/env python3
"""Build the MV200 6.12 dependency graph. Never installs or flashes a device."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys

WORKSPACE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WORKSPACE / "scripts"))
from workspace import repository
SDK = repository("sdk")
DEPENDENCIES = {
    'sdk': (),
    'debian-base': (),
    'debian': ('sdk', 'debian-base'),
    'kodi': ('sdk',),
    'hisielec-base': ('sdk', 'debian-base'),
    'hisielec': ('hisielec-base', 'kodi'),
    'runtime': ('sdk',),
    'sdlpal': ('runtime',),
    'revc': ('runtime',),
    'nfs3': ('runtime',),
    'emuelec': ('sdk', 'sdlpal', 'revc', 'nfs3'),
    'all': ('debian', 'hisielec', 'emuelec'),
}


def ordered(targets):
    result = []
    def visit(name):
        for dependency in DEPENDENCIES[name]:
            if dependency not in result:
                visit(dependency)
        if name not in result:
            result.append(name)
    for name in targets:
        visit(name)
    return result


def digest(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(chunk)
    return value.hexdigest()


def enabled(value):
    """Accept the 0/1 values Makefile.systems passes as well as y/n and on/off."""
    return str(value).strip().lower() in ('1', 'y', 'yes', 'true', 'on')


class Build:
    def __init__(self, args):
        self.args = args
        self.env = dict(os.environ)
        self.work = Path(args.work_root).resolve()
        self.debian = Path(self.env.get('HISTB_DEBIAN_ROOT', repository('debian'))).resolve()
        self.hisi = Path(self.env.get('HISTB_HISIELEC_ROOT', repository('hisielec'))).resolve()
        self.emu = Path(self.env.get('HISTB_EMUELEC_PROJECT', repository('emuelec'))).resolve()
        self.platform = Path(self.env.get('HISTB_PLATFORM_WORK', SDK / 'out/hi3798mv200_6.12/platform')).resolve()
        self.candidate = self.platform / 'bookworm/kernel-candidate'
        self.appwork = Path(self.env.get('HISIELEC_WORK', self.work / 'build/hisielec')).resolve()
        self.base = Path(self.env.get('HISTB_DEBIAN_BASE_IMAGE', self.work / 'artifacts/debian-base/bookworm-arm64.img')).resolve()
        self.hisi_base = Path(self.env.get('HISIELEC_BASE_IMAGE', self.work / 'artifacts/hisielec-base/bookworm-arm64.img')).resolve()
        self.env.update(HISTB_WORKSPACE_ROOT=str(WORKSPACE), HISTB_SDLPAL_ROOT=str(repository("sdlpal")),
                        HISTB_REVC_ROOT=str(repository("revc")), HISTB_NFS3_ROOT=str(repository("nfs3")),
                        HISTB_WORK_ROOT=str(self.work), HISTB_SDK_ROOT=str(SDK),
                        HISIELEC_SDK=str(SDK), HISIELEC_WORK=str(self.appwork),
                        HISIELEC_DEBIAN_PROJECT=str(self.debian), HISTB_PLATFORM_WORK=str(self.platform),
                        HISTB_TARGET='mv200', HISTB_KERNEL_SERIES='6.12',
                        HISTB_KERNEL_612_SDK=str(SDK), HISTB_BUILD_COMPONENT='1',
                        HISTB_612_KERNEL=str(self.platform / 'bookworm/media-probe/kernel'),
                        HISTB_612_MODULES=str(self.candidate / 'modules'), HISTB_612_IMAGES=str(self.candidate),
                        HISTB_JOBS=str(args.jobs), HISIELEC_JOBS=str(args.jobs), JOBS=str(args.jobs),
                        HISIELEC_BASE_IMAGE=str(self.hisi_base), HISTB_DEBIAN_BASE_IMAGE=str(self.base))
        self.env['HISTB_IMAGE_OUTPUTS'] = ' '.join(args.outputs)
        self.env['HISTB_SKIP_ALSA'] = '1' if enabled(args.emuelec_skip_alsa) else '0'
        self.env['HISTB_TF_PACKAGE'] = '1' if enabled(args.emuelec_tf_package) else '0'
        # Only the disk image carries ROMs, so the archive is dropped entirely
        # when the eMMC partition package is the only output.
        roms_tar = (args.emuelec_roms_tar or '').strip()
        if roms_tar.lower() == 'none' or 'disk' not in args.outputs:
            roms_tar = ''
        self.env['HISTB_ROMS_TAR'] = roms_tar
        self.env['HISTB_HISIELEC_SLIM'] = '1' if enabled(args.hisielec_slim) else '0'

    def run(self, *command, cwd=None, root=False, extra_env=None):
        command = [str(item) for item in command]
        # Only Debian package installation requires root. Compilers stay unprivileged.
        if root and os.geteuid() != 0:
            command = ['sudo', *command]
        print('+ ' + shlex.join(command), flush=True)
        if not self.args.plan:
            subprocess.run(command, cwd=cwd or SDK, env=self.env | (extra_env or {}), check=True)

    def check_sdk(self):
        self.run('python3', SDK / 'scripts/kernel612/build/common-profile.py',
                 'check', '--candidate', self.candidate)

    def base_current(self, image, config, parent=None):
        """Reuse only a checksummed base with the exact profile and parent bytes."""
        if self.args.plan or self.args.rebuild_base or not image.is_file():
            return False
        try:
            meta = json.loads(image.with_suffix('.json').read_text())
            public = {k: v for k, v in config.items() if k != 'root_password'}
            if meta['profile'] != public or meta['sha256'] != digest(image):
                return False
            if meta.get('script_sha256') != digest(self.debian / 'scripts/make_base.py'):
                return False
            expected_config = hashlib.sha256((json.dumps(config, indent=2) + '\n').encode()).hexdigest()
            if meta.get('config_sha256') != expected_config:
                return False
            return meta.get('parent_sha256') == (digest(parent) if parent else None)
        except (OSError, KeyError, ValueError):
            return False

    def build_base(self, image, config, size, parent=None):
        if self.base_current(image, config, parent):
            print('Reuse verified Debian base: ' + str(image), flush=True)
            return
        # Profiles live in the user's build directory. Existing base directories
        # may be root-owned from a previous sudo make-base invocation.
        profile = self.work / 'build/base-profiles' / (image.parent.name + '-' + image.stem + '.json')
        if not self.args.plan:
            profile.parent.mkdir(parents=True, exist_ok=True)
            profile.write_text(json.dumps(config, indent=2) + '\n')
            profile.chmod(0o600)
        keyring = self.env.get('HISIELEC_DEBIAN_KEYRING', '/usr/share/keyrings/debian-archive-keyring.gpg')
        command = ['python3', self.debian / 'scripts/make_base.py', '--config', profile,
                   '--work-root', self.work, '--output', image, '--replace', '--size-mib', size, '--keyring', keyring]
        if parent:
            command += ['--base', parent]
        try:
            self.run(*command, root=True)
        finally:
            if not self.args.plan:
                profile.unlink(missing_ok=True)

    def execute(self, name):
        if name == 'sdk':
            if not self.args.reuse_sdk:
                self.run('bash', SDK / 'scripts/kernel612/build/platform.sh')
                self.run('python3', SDK / 'scripts/kernel612/build/platform-package.py')
            self.check_sdk()
        elif name == 'debian-base':
            config = json.loads((self.debian / 'configs/base/bookworm.json').read_text())
            if self.args.debian_extra_packages:
                config['packages'] = list(dict.fromkeys(config['packages'] + self.args.debian_extra_packages))
            self.build_base(self.base, config, 500)
        elif name == 'debian':
            # Root filesystem size is derived from the base image usage plus the
            # injected overlay (adapt_debian_rootfs.py --size-mib auto), so every
            # system shares one sizing policy instead of a per-system constant.
            command = ['python3', self.debian / 'scripts/adapt_debian_rootfs.py', '--kernel-profile', '6.12',
                       '--image', self.base,
                       '--tree', self.work / 'build/debian/rootfs-from-base',
                       '--raw-output', self.work / 'build/debian/rootfs-adapted.img',
                       '--output', self.work / 'artifacts/images/debian',
                       '--size-mib', str(self.args.debian_size_mib)]
            if enabled(self.args.debian_slim):
                command.append('--slim')
            if enabled(self.args.debian_rtl8188fu):
                command.append('--with-rtl8188fu')
            if self.args.debian_root_password_file:
                command += ['--root-password-file', self.args.debian_root_password_file]
            self.run(*command)
        elif name == 'kodi':
            if not self.args.reuse_kodi:
                for script in ('prepare-host-tools.sh', 'prepare-toolchain.sh', 'prepare-uapi.sh',
                               'build-depends.sh', 'build-kodi.sh'):
                    self.run('bash', self.hisi / 'scripts' / script, cwd=self.hisi)
            self.run('python3', self.hisi / 'scripts/package-prototype.py', cwd=self.hisi)
            self.run('python3', self.hisi / 'scripts/check-runtime-abi.py', self.appwork / 'bookworm/prototype', cwd=self.hisi)
        elif name == 'hisielec-base':
            # Extend the Debian package base; do not build a complete Debian image first.
            parent = self.base
            import importlib.util
            spec = importlib.util.spec_from_file_location('hisielec_overlay', self.hisi / 'scripts/prepare-image-overlay.py')
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            config = json.loads((self.debian / 'configs/base/bookworm.json').read_text())
            config['hostname'] = 'HisiELEC'
            config['packages'] = list(dict.fromkeys(config['packages'] + module.PACKAGES))
            self.build_base(self.hisi_base, config, self.args.hisielec_base_size_mib, parent)
        elif name == 'hisielec':
            self.run('bash', self.hisi / 'scripts/assemble-image.sh', cwd=self.hisi)
        elif name == 'runtime':
            self.run('bash', WORKSPACE / 'packages/runtime/build.sh', cwd=WORKSPACE)
        elif name in ('sdlpal', 'revc', 'nfs3'):
            self.run('bash', repository(name) / 'build.sh', cwd=repository(name))
        elif name == 'emuelec':
            self.run('bash', self.emu / 'scripts/fetch-sources.sh', cwd=self.emu)
            self.run('bash', self.emu / 'port/build-all.sh', cwd=self.emu,
                     extra_env={'HISTB_REUSE_APPLICATIONS': '1' if self.args.reuse_emuelec else '0'})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('targets', nargs='*', choices=tuple(DEPENDENCIES), default=['sdk'])
    parser.add_argument('--plan', action='store_true', help='print dependencies and commands without changing files')
    parser.add_argument('--work-root', default=os.environ.get('HISTB_WORK_ROOT', WORKSPACE))
    parser.add_argument('-j', '--jobs', type=int, default=int(os.environ.get('HISTB_JOBS', '4')))
    parser.add_argument('--reuse-sdk', action='store_true', help='validate an existing SDK package instead of rebuilding it')
    parser.add_argument('--reuse-kodi', action='store_true', help='repackage the installed Kodi application without compiling')
    parser.add_argument('--reuse-emuelec', action='store_true', help='reuse application binaries; still assemble/audit/package rootfs')
    parser.add_argument('--rebuild-base', action='store_true', help='rebuild Debian bases even when their checksums match')
    parser.add_argument('--outputs', nargs='+', choices=('partitions', 'disk', 'rootfs'),
                        default=os.environ.get('HISTB_IMAGE_OUTPUTS', 'partitions disk').split(),
                        help='selected outputs: eMMC partitions, shared USB/TF disk, or raw rootfs')
    parser.add_argument('--debian-slim', default='1',
                        help='trim APT caches, translations and documentation (1/0)')
    parser.add_argument('--debian-rtl8188fu', default='0',
                        help='require RTL8188FU support in the selected kernel (1/0)')
    parser.add_argument('--debian-size-mib', default='auto',
                        help="Debian rootfs size in MiB, or 'auto' to derive it")
    parser.add_argument('--debian-root-password-file',
                        help='single-line file with the final image root password')
    parser.add_argument('--debian-extra-packages', nargs='*', default=[],
                        help='additional Debian packages for the base image')
    parser.add_argument('--emuelec-skip-alsa', default='0',
                        help='skip the alsa-lib component (1/0)')
    parser.add_argument('--emuelec-tf-package', default='1',
                        help='build the TF card application package (1/0)')
    parser.add_argument('--emuelec-roms-tar', default='',
                        help='ROM archive injected into the USB/TF disk image only; '
                             'empty = <work root>/roms.tar.gz or roms.tar.xz when present, "none" disables')
    parser.add_argument('--hisielec-slim', default='1',
                        help='trim caches and documentation from the HisiELEC rootfs (1/0)')
    parser.add_argument('--hisielec-base-size-mib', type=int, default=1024,
                        help='HisiELEC base image size in MiB (minimum 500)')
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error('--jobs must be positive')
    if args.hisielec_base_size_mib < 500:
        parser.error('--hisielec-base-size-mib must be at least 500')
    if not args.outputs or not set(args.outputs) <= {'partitions', 'disk', 'rootfs'}:
        parser.error('--outputs must contain partitions, disk or rootfs')
    build = Build(args)
    targets = ordered(args.targets)
    print('MV200 / Linux 6.12: ' + ' -> '.join(targets), flush=True)
    print('Image outputs: ' + ' '.join(args.outputs), flush=True)
    def execute():
        for name in targets:
            print('\n[' + name + ']', flush=True)
            build.execute(name)
    if args.plan:
        execute()
    else:
        # All projects share SDK outputs/configuration, even with different work roots.
        lock = SDK / 'out/.build-612.lock'
        lock.parent.mkdir(parents=True, exist_ok=True)
        with lock.open('a') as stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError('Another 6.12 build is using this SDK')
            execute()


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        print('Build failed: ' + str(error), file=sys.stderr)
        sys.exit(1)
