#!/usr/bin/env python3
"""Publish verified images from a successful main-branch image workflow."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time

ROOT = Path(__file__).resolve().parents[2]
SYSTEMS = ('debian', 'hisielec', 'emuelec')
CONTEXT = ROOT / 'build/ci/publication.json'


def gh(*args):
    return subprocess.check_output(['gh', *map(str, args)], text=True).strip()


def api(path):
    return json.loads(gh('api', path))


def digest(path):
    result = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(block)
    return result.hexdigest()


def validate_run(run, workflow_id, repository):
    if (run['status'] != 'completed' or run['conclusion'] != 'success'
            or run['workflow_id'] != workflow_id or run['event'] != 'workflow_dispatch'
            or run['head_branch'] != 'main'
            or run['head_repository']['full_name'] != repository
            or not re.fullmatch(r'[0-9a-f]{40}', run['head_sha'])):
        raise ValueError('Only successful image builds from this repository main branch can be published')


def resolve(run_id):
    if run_id <= 0:
        raise ValueError('A positive build run ID is required')
    repository = os.environ['GITHUB_REPOSITORY']
    prefix = 'repos/' + repository
    workflow = api(prefix + '/actions/workflows/build-images.yml')
    run = api(prefix + '/actions/runs/' + str(run_id))
    validate_run(run, workflow['id'], repository)
    jobs = api(prefix + f'/actions/runs/{run_id}/jobs?per_page=100&filter=latest')['jobs']
    systems = [name for name in SYSTEMS if any(
        job['name'] == name and job['conclusion'] == 'success' for job in jobs)]
    artifacts = api(prefix + f'/actions/runs/{run_id}/artifacts?per_page=100')['artifacts']
    images = [item for item in artifacts if item['name'].endswith('-mv200')]
    if (not systems or {item['name'] for item in images} != {s + '-mv200' for s in systems}
            or len(images) != len(systems) or any(item['expired'] for item in images)):
        raise ValueError('Successful image jobs must have a complete, unexpired artifact set')
    lock = api(prefix + '/contents/workspace.lock.json?ref=' + run['head_sha'])
    sources = json.loads(base64.b64decode(lock['content']))
    context = {'repository': repository, 'run_id': run_id, 'run_number': run['run_number'],
               'run_attempt': run['run_attempt'], 'commit': run['head_sha'],
               'url': run['html_url'], 'systems': systems, 'sources': sources}
    CONTEXT.parent.mkdir(parents=True, exist_ok=True)
    CONTEXT.write_text(json.dumps(context, indent=2) + '\n')
    if os.environ.get('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a') as stream:
            stream.write(f'run_id={run_id}\n')
    print('Validated build:', run['html_url'])


def validate_assets(directory, context):
    expected = {system + '-mv200.tar.zst' + suffix
                for system in context['systems'] for suffix in ('', '.sha256')}
    if {path.name for path in directory.iterdir()} != expected:
        raise ValueError('Release files differ from the successful image jobs')
    reports = {}
    common = None
    for system in context['systems']:
        archive = directory / (system + '-mv200.tar.zst')
        checksum = archive.with_name(archive.name + '.sha256')
        if (not archive.is_file() or not checksum.is_file()
                or archive.is_symlink() or checksum.is_symlink()):
            raise ValueError('Release assets must be regular files')
        if checksum.read_text().split() != [digest(archive), archive.name]:
            raise ValueError('Release archive checksum mismatch: ' + system)
        def member(name):
            return json.loads(subprocess.check_output(
                ['tar', '--zstd', '-xOf', str(archive), system + '/' + name], text=True))
        report, manifest = member('ci-validation.json'), member('manifest.json')
        if (report['system'] != system or report['checks'] != 'PASS'
                or report['workspace_commit'] != context['commit']
                or report['sources'] != context['sources']
                or report['hardware_boot_tested'] is not False
                or manifest['system'] != system or manifest['roms'] is not None
                or report['kernel_release'] != manifest['kernel_release']):
            raise ValueError('Image validation or source provenance mismatch: ' + system)
        release = manifest['kernel_release']
        formats = tuple(sorted(manifest['formats']))
        platform_hash = manifest['platform_manifest_sha256']
        if (not re.fullmatch(r'6\.12\.\d+-\d{8}', release)
                or not formats or len(set(formats)) != len(formats)
                or not set(formats) <= {'partitions', 'disk'}
                or not re.fullmatch(r'[0-9a-f]{64}', platform_hash)):
            raise ValueError('Invalid image build metadata: ' + system)
        identity = (release, formats, platform_hash)
        if common is not None and identity != common:
            raise ValueError('Selected systems do not share the same SDK and image formats')
        common = identity
        reports[system] = report
    if common is None:
        raise ValueError('No images to publish')
    return common[0], list(common[1]), reports


def optional_api(path):
    response = subprocess.run(['gh', 'api', path],
                              capture_output=True, text=True)
    if response.returncode:
        if 'HTTP 404' in response.stderr:
            return None
        raise RuntimeError(response.stderr.strip())
    return json.loads(response.stdout)


def existing_release(repository, tag):
    release = optional_api(f'repos/{repository}/releases/tags/{tag}')
    if release is not None:
        return release
    # The by-tag endpoint does not find an unpublished draft. Authenticated
    # release listings include drafts, so retries can finish the same release.
    pages = json.loads(gh('api', '--paginate', '--slurp',
                          f'repos/{repository}/releases?per_page=100'))
    return next((item for page in pages for item in page
                 if item['tag_name'] == tag), None)


def check_uploaded(release, assets):
    remote = {asset['name']: asset for asset in release['assets']}
    if set(remote) != {path.name for path in assets}:
        raise ValueError('Uploaded Release asset set is incomplete or unexpected')
    for path in assets:
        asset = remote[path.name]
        if asset['size'] != path.stat().st_size:
            raise ValueError('Uploaded asset size mismatch: ' + path.name)
        if asset.get('digest') and asset['digest'] != 'sha256:' + digest(path):
            raise ValueError('Uploaded asset digest mismatch: ' + path.name)


def wait_for_release(repository, tag):
    # A newly created draft can briefly be absent from both the tag lookup and
    # authenticated listings. Do not recreate it or dereference a missing result.
    for attempt in range(17):
        release = existing_release(repository, tag)
        if release is not None:
            return release
        if attempt < 16:
            time.sleep(5)
    raise RuntimeError('Created Release is not yet visible; retry publication: ' + tag)


def publish(directory):
    context = json.loads(CONTEXT.read_text())
    release, formats, reports = validate_assets(directory, context)
    repository = context['repository']
    tag = f"mv200-{release}-{context['run_number']}.{context['run_attempt']}"
    title = f"MV200 {release} · {', '.join(context['systems'])}"
    info = dict(context, kernel_release=release, formats=formats, validation=reports)
    (directory / 'build-info.json').write_text(json.dumps(info, indent=2) + '\n')
    (directory / 'workspace.lock.json').write_text(json.dumps(context['sources'], indent=2) + '\n')
    notes = CONTEXT.with_name('release-notes.md')
    lines = [f'公共内核：`{release}`', '', '系统：' + ', '.join(context['systems']), '',
             '镜像格式：' + ', '.join(formats), '',
             '`partitions/` 为 eMMC 分区包；`.img` 为 USB/TF 通用整盘镜像。',
             '下载 `.tar.zst` 和对应 `.sha256`，校验后解包。', '',
             '构建和离线校验已通过；本次未执行硬件启动测试。未注入 ROM 数据。', '',
             f"[构建日志]({context['url']}) · "
             f"[源码提交](https://github.com/{repository}/commit/{context['commit']})", '',
             '源码锁及各镜像校验记录见附件 `workspace.lock.json`、`build-info.json`。']
    notes.write_text('\n'.join(lines) + '\n')
    assets = sorted(directory.iterdir())
    current = existing_release(repository, tag)
    if current is None:
        gh('release', 'create', tag, '--repo', repository, '--target', context['commit'],
           '--title', title, '--notes-file', notes, '--draft')
        current = wait_for_release(repository, tag)
    if current['target_commitish'] != context['commit']:
        raise ValueError('Existing Release targets another source commit')
    tagged = optional_api(f'repos/{repository}/git/ref/tags/{tag}')
    if tagged is not None and api(f'repos/{repository}/commits/{tag}')['sha'] != context['commit']:
        raise ValueError('Release tag targets another source commit')
    if current['draft']:
        gh('release', 'upload', tag, '--repo', repository, '--clobber', *assets)
        current = existing_release(repository, tag)
        check_uploaded(current, assets)
        gh('release', 'edit', tag, '--repo', repository, '--draft=false', '--latest')
        current = existing_release(repository, tag)
    check_uploaded(current, assets)
    if current['draft']:
        raise ValueError('Release remains a draft')
    if api(f'repos/{repository}/commits/{tag}')['sha'] != context['commit']:
        raise ValueError('Published Release tag targets another source commit')
    print('Published:', current['html_url'])
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as stream:
            stream.write(f"[下载镜像：{tag}]({current['html_url']})\n")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('resolve', 'publish'))
    parser.add_argument('--run-id', type=int)
    parser.add_argument('--directory', type=Path, default=ROOT / 'artifacts/release')
    args = parser.parse_args()
    if args.action == 'resolve':
        if args.run_id is None:
            parser.error('resolve requires --run-id')
        resolve(args.run_id)
    else:
        publish(args.directory)
