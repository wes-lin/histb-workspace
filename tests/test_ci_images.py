"""Cache reuse must follow the SDK inputs, not application-only changes."""
import copy
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('ci_images', ROOT / 'scripts/ci/images.py')
images = importlib.util.module_from_spec(spec)
spec.loader.exec_module(images)


class ImageCacheTests(unittest.TestCase):
    def test_sdk_changes_invalidate_cache_but_application_changes_do_not(self):
        lock = {'repositories': {name: {'revision': name + '-v1'}
                                 for name in ('sdk', 'linux', 'hisielec')}}
        key = images.cache_identity(lock, 'recipe-v1', '/runner/work')
        app = copy.deepcopy(lock)
        app['repositories']['hisielec']['revision'] = 'application-v2'
        self.assertEqual(key, images.cache_identity(app, 'recipe-v1', '/runner/work'))
        for component in ('sdk', 'linux'):
            changed = copy.deepcopy(lock)
            changed['repositories'][component]['revision'] = 'changed'
            self.assertNotEqual(key, images.cache_identity(changed, 'recipe-v1', '/runner/work'))
        self.assertNotEqual(key, images.cache_identity(lock, 'recipe-v2', '/runner/work'))
        self.assertNotEqual(key, images.cache_identity(lock, 'recipe-v1', '/different/work'))

    def test_sdk_key_ignores_ci_scripts_but_tracks_pinned_tools(self):
        lock = {'repositories': {'sdk': {'revision': 's' * 40}, 'linux': {'revision': 'l' * 40}}}
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            (root / 'scripts/ci').mkdir(parents=True)
            lock_file = root / 'scripts/ci/SOURCES.lock'
            lock_file.write_text('tools-v1\n')
            with patch.object(images.workspace, 'manifest', return_value=lock), \
                 patch.object(images, 'ROOT', root):
                original = images.sdk_key()
                lock_file.write_text('tools-v2\n')
                self.assertNotEqual(original, images.sdk_key())
                lock_file.write_text('tools-v1\n')
                self.assertEqual(original, images.sdk_key())

    def test_corrupt_or_unrelated_sdk_cache_is_rejected_before_extraction(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            cache = root / 'cache'
            cache.mkdir()
            (cache / 'sdk-environment.tar.zst').write_bytes(b'corrupt archive')
            for key, sha in [('other-source', '0' * 64), ('expected-source', '0' * 64)]:
                (cache / 'metadata.json').write_text(json.dumps({
                    'key': key, 'workspace': str(root), 'sha256': sha}))
                with patch.object(images, 'ROOT', root), patch.object(images, 'CACHE', cache), \
                     patch.object(images, 'sdk_key', return_value='expected-source'), \
                     patch.object(images, 'run', side_effect=AssertionError('must not extract')):
                    with self.assertRaises(ValueError):
                        images.restore_sdk()

    def test_debian_base_key_follows_config_script_rootfs_and_period(self):
        with tempfile.TemporaryDirectory() as name:
            repo = Path(name)
            (repo / 'configs/base').mkdir(parents=True)
            (repo / 'scripts').mkdir()
            (repo / 'rootfs/etc').mkdir(parents=True)
            (repo / 'configs/base/bookworm.json').write_text('{"suite": "bookworm"}')
            (repo / 'scripts/make_base.py').write_text('# script\n')
            (repo / 'rootfs/etc/hostname').write_text('base\n')
            key = images.debian_base_key(repo, period='202612')
            self.assertEqual(key, images.debian_base_key(repo, period='202612'))
            self.assertNotEqual(key, images.debian_base_key(repo, period='202701'))
            (repo / 'rootfs/etc/hostname').write_text('changed\n')
            self.assertNotEqual(key, images.debian_base_key(repo, period='202612'))

    def test_hisielec_base_key_includes_parent_digest_and_packages(self):
        # Resolve through the workspace manifest: a clean CI checkout only has
        # sources/hisielec (symlink or checkout), never the legacy HisiELEC dir.
        hisielec = images.workspace.repository('hisielec')
        first = images.hisielec_base_key(hisielec, 'parent-a', period='202612')
        self.assertEqual(first, images.hisielec_base_key(hisielec, 'parent-a', period='202612'))
        self.assertNotEqual(first, images.hisielec_base_key(hisielec, 'parent-b', period='202612'))
        self.assertIn('fonts-wqy-microhei', images.hisielec_packages(hisielec))

    def test_source_key_uses_only_the_system_lock_files(self):
        with tempfile.TemporaryDirectory() as name:
            repo = Path(name)
            for relative in ('sources.lock.json', 'scripts/build-depends.sh',
                             'scripts/prepare-kodi.sh', 'SOURCES.lock',
                             'port/ppsspp-sources.json', 'port/env.sh'):
                target = repo / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(relative + '\n')
            hisielec = images.source_key('hisielec', repo)
            emuelec = images.source_key('emuelec', repo)
            self.assertNotEqual(hisielec, emuelec)
            (repo / 'SOURCES.lock').write_text('changed\n')
            self.assertEqual(hisielec, images.source_key('hisielec', repo))
            self.assertNotEqual(emuelec, images.source_key('emuelec', repo))

    def test_auto_selection_maps_changed_repositories_to_systems(self):
        base = {name: {'revision': name + '-v1'}
                for name in ('sdk', 'linux', 'debian', 'hisielec', 'emuelec', 'sdlpal')}
        with patch.object(images.workspace, 'manifest', return_value={'repositories': base}):
            self.assertEqual(images.select_systems(None), ['debian', 'hisielec', 'emuelec'])
            self.assertEqual(images.select_systems({'repositories': base}),
                             ['debian', 'hisielec', 'emuelec'])
            changed = copy.deepcopy(base)
            changed['emuelec']['revision'] = 'emuelec-v2'
            self.assertEqual(images.select_systems({'repositories': changed}), ['emuelec'])
            changed['hisielec']['revision'] = 'hisielec-v2'
            self.assertEqual(images.select_systems({'repositories': changed}), ['hisielec', 'emuelec'])
            changed['debian']['revision'] = 'debian-v2'
            self.assertEqual(images.select_systems({'repositories': changed}),
                             ['debian', 'hisielec', 'emuelec'])
            for kernel in ('sdk', 'linux'):
                changed = copy.deepcopy(base)
                changed[kernel]['revision'] = 'kernel-v2'
                self.assertEqual(images.select_systems({'repositories': changed}),
                                 ['debian', 'hisielec', 'emuelec'])
            changed = copy.deepcopy(base)
            changed['sdlpal']['revision'] = 'sdlpal-v2'
            self.assertEqual(images.select_systems({'repositories': changed}),
                             ['debian', 'hisielec', 'emuelec'])

    def test_hisi_base_key_uses_verified_parent_receipt(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            image = root / 'parent.img'
            image.write_bytes(b'parent image')
            receipt = image.with_suffix('.json')
            receipt.write_text(json.dumps({'sha256': images.digest(image)}))
            self.assertEqual(images.parent_base_digest(receipt), images.digest(image))
            image.write_bytes(b'tampered')
            with self.assertRaises(ValueError):
                images.parent_base_digest(receipt)


if __name__ == '__main__':
    unittest.main()
