"""Publication must reject failed builds and altered or unrelated images."""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('publisher', ROOT / 'scripts/ci/publish-release.py')
publisher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(publisher)


class SourceBuildTests(unittest.TestCase):
    def test_only_successful_main_image_workflows_are_accepted(self):
        run = {'status': 'completed', 'conclusion': 'success', 'workflow_id': 10,
               'event': 'workflow_dispatch', 'head_branch': 'main', 'head_sha': 'a' * 40,
               'head_repository': {'full_name': 'owner/workspace'}}
        publisher.validate_run(run, 10, 'owner/workspace')
        for key, value in [('status', 'in_progress'), ('conclusion', 'failure'),
                           ('workflow_id', 11), ('event', 'pull_request'),
                           ('head_branch', 'feature'), ('head_sha', 'invalid'),
                           ('head_repository', {'full_name': 'someone/fork'})]:
            wrong = copy.deepcopy(run)
            wrong[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                publisher.validate_run(wrong, 10, 'owner/workspace')


@unittest.skipUnless(shutil.which('tar') and shutil.which('zstd'), 'tar and zstd are required')
class ReleaseArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.assets = self.root / 'assets'
        self.assets.mkdir()
        self.context = {'systems': ['debian'], 'commit': 'a' * 40,
                        'sources': {'repositories': {'sdk': {'revision': 'b' * 40}}}}

    def archive(self, system, platform='c' * 64):
        tree = self.root / system
        tree.mkdir(exist_ok=True)
        report = {'system': system, 'checks': 'PASS', 'workspace_commit': self.context['commit'],
                  'sources': self.context['sources'], 'hardware_boot_tested': False,
                  'kernel_release': '6.12.0-20261219'}
        manifest = {'system': system, 'roms': None, 'kernel_release': report['kernel_release'],
                    'formats': ['partitions', 'disk'], 'platform_manifest_sha256': platform}
        (tree / 'ci-validation.json').write_text(json.dumps(report))
        (tree / 'manifest.json').write_text(json.dumps(manifest))
        archive = self.assets / (system + '-mv200.tar.zst')
        subprocess.run(['tar', '--zstd', '-cf', str(archive), '-C', str(self.root), system], check=True)
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        archive.with_name(archive.name + '.sha256').write_text(digest + '  ' + archive.name + '\n')
        return archive

    def test_checks_provenance_from_real_compressed_archives(self):
        self.archive('debian')
        release, formats, reports = publisher.validate_assets(self.assets, self.context)
        self.assertEqual(release, '6.12.0-20261219')
        self.assertEqual(set(formats), {'partitions', 'disk'})
        self.assertEqual(set(reports), {'debian'})

    def test_corruption_is_rejected_before_any_release_mutation(self):
        archive = self.archive('debian')
        archive.write_bytes(b'altered image')
        context = self.root / 'context.json'
        context.write_text(json.dumps(self.context))
        with patch.object(publisher, 'CONTEXT', context), \
             patch.object(publisher, 'gh', side_effect=AssertionError('must not publish')):
            with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
                publisher.publish(self.assets)

    def test_another_source_commit_is_rejected(self):
        self.archive('debian')
        self.context['commit'] = 'd' * 40
        with self.assertRaisesRegex(ValueError, 'provenance mismatch'):
            publisher.validate_assets(self.assets, self.context)

    def test_selected_systems_must_share_the_exact_sdk(self):
        self.archive('debian')
        self.archive('hisielec', platform='d' * 64)
        self.context['systems'].append('hisielec')
        with self.assertRaisesRegex(ValueError, 'same SDK'):
            publisher.validate_assets(self.assets, self.context)

    def test_missing_system_or_extra_file_is_rejected(self):
        self.archive('debian')
        self.context['systems'].append('hisielec')
        with self.assertRaisesRegex(ValueError, 'Release files differ'):
            publisher.validate_assets(self.assets, self.context)
        self.context['systems'].remove('hisielec')
        (self.assets / 'unexpected.txt').write_text('unrelated')
        with self.assertRaisesRegex(ValueError, 'Release files differ'):
            publisher.validate_assets(self.assets, self.context)


if __name__ == '__main__':
    unittest.main()
