#!/usr/bin/env python3
"""GitHub image jobs: checked SDK caching, output validation and packaging."""
import argparse
import ast
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
import workspace

SYSTEMS = ('debian', 'hisielec', 'emuelec')
CACHE = ROOT / 'cache/sdk-environment'
# Bump when the SDK cache payload or its host prerequisites change.  CI script
# edits that cannot modify SDK outputs must NOT change the cache identity.
SDK_CACHE_FORMAT = 2
HOST_TAG = 'ubuntu-22.04-x86_64'
# Per-system download-cache identities: only the pinned inputs of that system.
SOURCE_FILES = {
    'debian': (),
    'hisielec': ('sources.lock.json', 'scripts/build-depends.sh', 'scripts/prepare-kodi.sh'),
    'emuelec': ('SOURCES.lock', 'port/ppsspp-sources.json', 'port/env.sh'),
}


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
              'tools': recipe_hash, 'root': str(root), 'host': HOST_TAG,
              'format': SDK_CACHE_FORMAT}
    return 'histb-sdk-v1-' + hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()


def sdk_key():
    # SDK outputs depend on the locked SDK and kernel commits plus the pinned
    # toolchain/keyring downloads.  Workspace scripts and CI recipe edits are
    # covered by SDK_CACHE_FORMAT instead of spuriously invalidating the cache.
    tools = digest(ROOT / 'scripts/ci/SOURCES.lock')
    return cache_identity(workspace.manifest(), tools, ROOT)


def tree_digest(path):
    value = hashlib.sha256()
    for item in sorted(Path(path).rglob('*')):
        if item.is_file():
            value.update(str(item.relative_to(path)).encode() + b'\0')
            value.update(item.read_bytes() + b'\0')
    return value.hexdigest()


def base_period():
    return os.environ.get('HISTB_BASE_CACHE_PERIOD') or time.strftime('%Y%m', time.gmtime())


def debian_base_key(debian, period=None):
    period = period or base_period()
    inputs = {'kind': 'debian-base', 'format': 1, 'host': HOST_TAG, 'period': period,
              'config': digest(Path(debian) / 'configs/base/bookworm.json'),
              'script': digest(Path(debian) / 'scripts/make_base.py'),
              'rootfs': tree_digest(Path(debian) / 'rootfs')}
    suffix = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
    return 'histb-debian-base-v1-' + suffix


def hisielec_packages(hisielec):
    source = (Path(hisielec) / 'scripts/prepare-image-overlay.py').read_text()
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and any(getattr(target, 'id', None) == 'PACKAGES'
                                               for target in node.targets):
            packages = ast.literal_eval(node.value)
            if isinstance(packages, list) and all(isinstance(item, str) for item in packages):
                return sorted(packages)
    raise ValueError('HisiELEC PACKAGES list not found')


def hisielec_base_key(hisielec, parent_digest, period=None):
    # The parent image digest is part of the identity because make_base records
    # parent_sha256 in the receipt and refuses a stale base.
    period = period or base_period()
    inputs = {'kind': 'hisielec-base', 'format': 1, 'host': HOST_TAG, 'period': period,
              'parent': parent_digest, 'packages': hisielec_packages(hisielec)}
    suffix = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
    return 'histb-hisielec-base-v1-' + suffix


def parent_base_digest(path):
    """Parent base identity from its .json receipt (or the image itself)."""
    receipt = Path(path)
    if receipt.suffix != '.json':
        receipt = receipt.with_suffix('.json')
    if not receipt.is_file():
        raise ValueError('parent base receipt is missing: ' + str(receipt))
    meta = json.loads(receipt.read_text())
    image = receipt.with_suffix('.img')
    if meta.get('sha256') != digest(image):
        raise ValueError('parent base image does not match its receipt: ' + str(image))
    return meta['sha256']


def source_key(system, repo):
    files = SOURCE_FILES[system]
    inputs = {'kind': 'source-downloads', 'format': 1, 'system': system,
              'files': {name: digest(Path(repo) / name) for name in files}}
    suffix = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
    return 'sources-ubuntu22-' + system + '-' + suffix


def latest_release_sources():
    """Workspace lock published with the newest Release, or None if unknown."""
    repo = os.environ.get('GITHUB_REPOSITORY')
    if not repo:
        return None
    token = os.environ.get('GITHUB_TOKEN', '')
    headers = {'User-Agent': 'histb-ci', 'Accept': 'application/vnd.github+json'}
    if token:
        headers['Authorization'] = 'Bearer ' + token

    def read(url, accept=None):
        request_headers = dict(headers)
        if accept:
            request_headers['Accept'] = accept
        request = urllib.request.Request(url, headers=request_headers)
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.read()

    try:
        release = json.loads(read('https://api.github.com/repos/' + repo + '/releases/latest'))
        asset = next((item for item in release.get('assets', [])
                      if item.get('name') == 'workspace.lock.json'), None)
        if asset is None:
            print('auto: latest Release has no workspace.lock.json; selecting all systems', flush=True)
            return None
        return json.loads(read(asset['url'], 'application/octet-stream'))
    except Exception as error:
        print('auto: cannot read latest Release lock (' + str(error) + '); selecting all systems',
              flush=True)
        return None


def select_systems(previous):
    current = workspace.manifest()['repositories']
    if not previous or not previous.get('repositories'):
        return list(SYSTEMS)
    stored = previous['repositories']
    changed = {name for name, record in current.items()
               if not stored.get(name) or stored[name].get('revision') != record.get('revision')}
    if not changed or changed & {'sdk', 'linux'}:
        return list(SYSTEMS)
    selected = set()
    if 'debian' in changed:
        selected.update(('debian', 'hisielec'))
    if 'hisielec' in changed:
        selected.add('hisielec')
    if 'emuelec' in changed:
        selected.add('emuelec')
    chosen = [name for name in SYSTEMS if name in selected]
    if not chosen:
        print('auto: changes outside the image systems; selecting all systems', flush=True)
        return list(SYSTEMS)
    return chosen


def output(**values):
    for key, value in values.items():
        print(f'{key}={value}', flush=True)
    if os.environ.get('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a') as stream:
            for key, value in values.items():
                stream.write(f'{key}={value}\n')


def prepare(system, formats, jobs, retention):
    if system == 'auto':
        selected = select_systems(latest_release_sources())
        print('Auto-selected systems: ' + ', '.join(selected), flush=True)
    elif system == 'all':
        selected = list(SYSTEMS)
    else:
        selected = [system]
    assert selected and all(name in SYSTEMS for name in selected)
    if not 1 <= jobs <= 4 or not 1 <= retention <= 30:
        raise ValueError('jobs must be 1..4 and artifact retention must be 1..30 days')
    formats = ['partitions', 'disk'] if formats == 'both' else [formats]
    output(matrix=json.dumps({'system': selected}), formats=' '.join(formats),
           jobs=jobs, retention=retention, sdk_key=sdk_key())


def cache_keys(system, phase='pre', parent_base=None):
    if system not in SYSTEMS:
        raise ValueError('unknown system: ' + system)
    if phase == 'hisi-base':
        if system != 'hisielec':
            raise ValueError('the hisi-base phase only applies to hisielec')
        if parent_base is None or not Path(parent_base).is_file():
            raise ValueError('parent base receipt is missing: ' + str(parent_base))
        output(hisielec_base_key=hisielec_base_key(workspace.repository('hisielec'),
                                                   parent_base_digest(parent_base)))
        return
    values = {'source_key': source_key(system, workspace.repository(system))}
    if system in ('debian', 'hisielec'):
        values['debian_base_key'] = debian_base_key(workspace.repository('debian'))
    output(**values)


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


def verify_cached_sdk():
    meta = json.loads((CACHE / 'metadata.json').read_text())
    archive = CACHE / 'sdk-environment.tar.zst'
    if meta.get('key') != sdk_key() or meta.get('workspace') != str(ROOT):
        raise ValueError('SDK cache belongs to another source/toolchain identity')
    if not archive.is_file() or digest(archive) != meta.get('sha256'):
        raise ValueError('SDK cache checksum mismatch')
    return meta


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
    meta = verify_cached_sdk()
    archive = CACHE / 'sdk-environment.tar.zst'
    if workspace.repository('sdk').exists():
        raise ValueError('Restore SDK before bootstrapping sources; refusing to overwrite a checkout')
    run('tar', '--zstd', '-xf', archive, '--no-same-owner', '-C', ROOT)
    check_sdk()
    print('Restored checked SDK cache:', meta['kernel_release'], flush=True)


def sdk_info():
    meta = json.loads((CACHE / 'metadata.json').read_text())
    if meta.get('key') != sdk_key() or meta.get('workspace') != str(ROOT):
        raise ValueError('SDK cache belongs to another source/toolchain identity')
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
            if meta.get('fastboot_variants_sha256') != digest(candidate() / 'fastboot/manifest.json'):
                raise ValueError('Image manifest does not match this run\'s fastboot variants')
            variants = json.loads((candidate() / 'fastboot/manifest.json').read_text())
            for variant in variants['variants']:
                relative = 'fastboot/' + variant['file']
                if digest(folder / 'partitions' / relative) != digest(candidate() / relative):
                    raise ValueError('Partition package fastboot variant mismatch: ' + relative)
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
    # The artifact upload uses compression-level: 0; a fast zstd level keeps
    # packing time small while still shrinking the image payload for transfer.
    run('tar', '-I', 'zstd -T0 -3', '-cf', archive, '-C', folder.parent, folder.name)
    (destination / (archive.name + '.sha256')).write_text(digest(archive) + '  ' + archive.name + '\n')
    print('Verified image archive:', archive, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('prepare', 'pack-sdk', 'restore-sdk', 'sdk-info',
                                           'pack-images', 'cache-keys'))
    parser.add_argument('--system', choices=('auto', 'all', *SYSTEMS), default='all')
    parser.add_argument('--formats', choices=('both', 'partitions', 'disk'), default='both')
    parser.add_argument('--jobs', type=int, default=4)
    parser.add_argument('--retention', type=int, default=7)
    parser.add_argument('--phase', choices=('pre', 'hisi-base'), default='pre')
    parser.add_argument('--parent-base', type=Path)
    args = parser.parse_args()
    if args.action == 'prepare':
        prepare(args.system, args.formats, args.jobs, args.retention)
    elif args.action == 'pack-sdk':
        pack_sdk()
    elif args.action == 'restore-sdk':
        restore_sdk()
    elif args.action == 'sdk-info':
        sdk_info()
    elif args.action == 'cache-keys':
        if args.system not in SYSTEMS:
            parser.error('cache-keys requires a single system')
        cache_keys(args.system, args.phase, args.parent_base)
    else:
        if args.system not in SYSTEMS:
            parser.error('pack-images requires one system')
        pack_images(args.system)
