#!/usr/bin/env python3
"""GitHub image jobs: checked SDK caching, output validation and packaging."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
import workspace

SYSTEMS = ('debian', 'hisielec', 'emuelec')
CACHE = ROOT / 'cache/sdk-environment'


def run(*args, **kwargs):
    return subprocess.run(list(map(str, args)), check=True, **kwargs)


def digest(path):
    value = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def cache_identity(lock, recipe_hash, root):
    inputs = {'sdk': lock['repositories']['sdk']['revision'],
              'linux': lock['repositories']['linux']['revision'],
              'recipe': recipe_hash, 'root': str(root), 'host': 'ubuntu-22.04-x86_64',
              'format': 1}
    return 'histb-sdk-v1-' + hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()


def sdk_key():
    names = ('images.py', 'install-host.sh', 'prepare-tools.sh', 'SOURCES.lock')
    recipe = ''.join(digest(ROOT / 'scripts/ci' / name) for name in names)
    recipe += digest(ROOT / 'scripts/build.py')
    return cache_identity(workspace.manifest(), recipe, ROOT)


def output(**values):
    for key, value in values.items():
        print(f'{key}={value}', flush=True)
    if os.environ.get('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a') as stream:
            for key, value in values.items():
                stream.write(f'{key}={value}\n')


def prepare(system, formats, jobs, retention):
    selected = list(SYSTEMS) if system == 'all' else [system]
    assert all(name in SYSTEMS for name in selected)
    if not 1 <= jobs <= 4 or not 1 <= retention <= 30:
        raise ValueError('jobs must be 1..4 and artifact retention must be 1..30 days')
    formats = ['partitions', 'disk'] if formats == 'both' else [formats]
    output(matrix=json.dumps({'system': selected}), formats=' '.join(formats),
           jobs=jobs, retention=retention, sdk_key=sdk_key())


def candidate():
    return workspace.repository('sdk') / 'out/hi3798mv200_6.12/platform/bookworm/kernel-candidate'


def check_sdk():
    sdk = workspace.repository('sdk')
    run('python3', sdk / 'scripts/kernel612/build/common-profile.py',
        'check', '--candidate', candidate())
    lock = workspace.manifest()
    for name in ('sdk', 'linux'):
        head = subprocess.check_output(['git', '-C', str(workspace.repository(name)),
                                        'rev-parse', 'HEAD'], text=True).strip()
        if head != lock['repositories'][name]['revision']:
            raise ValueError('Cached source does not match the lock: ' + name)


def pack_sdk():
    check_sdk()
    CACHE.mkdir(parents=True, exist_ok=True)
    archive = CACHE / 'sdk-environment.tar.zst'
    sdk = workspace.repository('sdk')
    relative = sdk.relative_to(ROOT).as_posix()
    # Include the source checkouts and their Git metadata, not just out/: vendor
    # Kbuild symlinks refer to these paths and consumers need matching headers.
    run('tar', '-I', 'zstd -T0 -3', '-cf', archive,
        '--exclude=' + relative + '/.git/lfs/tmp',
        '--exclude=' + relative + '/.git/lfs/logs', '-C', ROOT, relative)
    release = (candidate() / 'kernel-release.txt').read_text().strip()
    metadata = {'key': sdk_key(), 'workspace': str(ROOT), 'sdk_path': relative,
                'sha256': digest(archive), 'kernel_release': release,
                'kernel_date': release.rsplit('-', 1)[-1]}
    (CACHE / 'metadata.json').write_text(json.dumps(metadata, indent=2) + '\n')
    print('Prepared checked SDK cache:', release, flush=True)


def restore_sdk():
    meta = json.loads((CACHE / 'metadata.json').read_text())
    archive = CACHE / 'sdk-environment.tar.zst'
    if meta['key'] != sdk_key() or meta['workspace'] != str(ROOT):
        raise ValueError('SDK cache belongs to another source/toolchain identity')
    if digest(archive) != meta['sha256']:
        raise ValueError('SDK cache checksum mismatch')
    if workspace.repository('sdk').exists():
        raise ValueError('Restore SDK before bootstrapping sources; refusing to overwrite a checkout')
    run('tar', '--zstd', '-xf', archive, '--no-same-owner', '-C', ROOT)
    check_sdk()
    print('Restored checked SDK cache:', meta['kernel_release'], flush=True)


def sdk_info():
    meta = json.loads((CACHE / 'metadata.json').read_text())
    output(kernel_release=meta['kernel_release'], kernel_date=meta['kernel_date'])


def verify_images(system):
    sdk = workspace.repository('sdk')
    spec = importlib.util.spec_from_file_location('image_backend', sdk / 'scripts/images/package.py')
    images = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(images)
    folder = ROOT / 'artifacts/images' / system
    meta = json.loads((folder / 'manifest.json').read_text())
    if meta['system'] != system or meta['roms'] is not None:
        raise ValueError('Unexpected system or ROM payload in CI output')
    if meta['platform_manifest_sha256'] != digest(candidate() / 'SHA256SUMS'):
        raise ValueError('Image does not use this workflow run\'s SDK')
    if meta['kernel_release'] != (candidate() / 'kernel-release.txt').read_text().strip():
        raise ValueError('Image kernel version differs from the cached SDK')
    run('sha256sum', '-c', 'SHA256SUMS', cwd=folder)
    with tempfile.TemporaryDirectory(prefix='ci-image-') as name:
        temp = Path(name)
        raw = temp / 'rootfs.raw'
        if 'partitions' in meta['formats']:
            run('sha256sum', '-c', 'SHA256SUMS', cwd=folder / 'partitions')
            images.sparse.convert(folder / 'partitions/rootfs.ext4', raw)
            for file in ('hi_kernel.bin', 'fastboot.bin', 'bootargs.bin',
                         'bootargs-force-emmc.bin', 'emmc_bootargs_force_emmc.txt'):
                if digest(folder / 'partitions' / file) != digest(candidate() / file):
                    raise ValueError('Partition package platform mismatch: ' + file)
            with tempfile.TemporaryDirectory(prefix='ci-rootfs-') as inner:
                for helper in ('/usr/sbin/histb-system-switch', '/usr/sbin/histb-resize-root'):
                    stat = run('debugfs', '-R', 'stat ' + helper, raw,
                               capture_output=True, text=True).stdout
                    if 'Mode:  0755' not in stat:
                        raise ValueError('Shared helper is missing or not executable: ' + helper)
                for blob_name in ('/etc/histb-bootargs-auto.bin',
                                  '/etc/histb-bootargs-force-emmc.bin'):
                    blob = Path(inner) / 'blob'
                    images.image_file(raw, blob_name, blob)
                    if blob.stat().st_size != 64 * 1024:
                        raise ValueError('Shared bootargs image is not 64 KiB: ' + blob_name)
            deviceinfo = folder / 'partitions/deviceinfo.img'
            if not deviceinfo.is_file() or deviceinfo.stat().st_size != 512 * 1024:
                raise ValueError('Partition package lacks a 512 KiB deviceinfo.img')
            common = candidate() / 'deviceinfo.img'
            if not common.is_file() or digest(deviceinfo) != digest(common):
                raise ValueError('Partition package deviceinfo differs from common package')
            tree = ET.fromstring((folder / 'partitions/emmc_partitions.xml').read_text(encoding='utf-8'))
            parts = {part.attrib.get('PartitionName'): part.attrib for part in tree}
            layout = parts.get('deviceinfo', {})
            if (layout.get('Start') != '46M' or layout.get('Length') != '4M'
                    or layout.get('SelectFile') != 'deviceinfo.img'):
                raise ValueError('Partition map lacks the 4 MiB p7 deviceinfo partition')
            if parts.get('rootfs', {}).get('Start') != '50M':
                raise ValueError('Partition map rootfs does not start at 50 MiB (p8)')
        else:
            image = folder / meta['disk_image']
            with image.open('rb') as stream, raw.open('wb') as out:
                mbr = stream.read(512)
                start, sectors = struct.unpack_from('<II', mbr, 470)
                stream.seek(start * 512)
                remaining = sectors * 512
                while remaining:
                    block = stream.read(min(1024 * 1024, remaining))
                    if not block:
                        raise ValueError('Truncated disk image')
                    out.write(block)
                    remaining -= len(block)
        if digest(raw) != meta['rootfs_sha256']:
            raise ValueError('Root filesystem checksum mismatch')
        run('e2fsck', '-fn', raw)
        images.resize.check(raw)
        images.validate_rootfs(raw, candidate(), system, temp)
        if 'disk' in meta['formats']:
            images.validate_disk(folder / meta['disk_image'], raw, candidate())
    report = {'system': system, 'checks': 'PASS', 'kernel_release': meta['kernel_release'],
              'workspace_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
              'sources': workspace.manifest(), 'hardware_boot_tested': False}
    (folder / 'ci-validation.json').write_text(json.dumps(report, indent=2) + '\n')
    return folder


def pack_images(system):
    folder = verify_images(system)
    destination = ROOT / 'artifacts/ci'
    destination.mkdir(parents=True, exist_ok=True)
    archive = destination / (system + '-mv200.tar.zst')
    run('tar', '-I', 'zstd -T0 -10', '-cf', archive, '-C', folder.parent, folder.name)
    (destination / (archive.name + '.sha256')).write_text(digest(archive) + '  ' + archive.name + '\n')
    print('Verified image archive:', archive, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('prepare', 'pack-sdk', 'restore-sdk', 'sdk-info', 'pack-images'))
    parser.add_argument('--system', choices=('all', *SYSTEMS), default='all')
    parser.add_argument('--formats', choices=('both', 'partitions', 'disk'), default='both')
    parser.add_argument('--jobs', type=int, default=4)
    parser.add_argument('--retention', type=int, default=7)
    args = parser.parse_args()
    if args.action == 'prepare':
        prepare(args.system, args.formats, args.jobs, args.retention)
    elif args.action == 'pack-sdk':
        pack_sdk()
    elif args.action == 'restore-sdk':
        restore_sdk()
    elif args.action == 'sdk-info':
        sdk_info()
    else:
        if args.system not in SYSTEMS:
            parser.error('pack-images requires one system')
        pack_images(args.system)
