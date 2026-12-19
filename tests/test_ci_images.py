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


if __name__ == '__main__':
    unittest.main()
