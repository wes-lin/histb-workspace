"""Exercise ordering, environment isolation, reuse validation and failure handling."""
import argparse
import importlib.util
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

WORKSPACE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('histb_build', WORKSPACE / 'scripts/build.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
SDK = module.SDK


class BuildGraphTests(unittest.TestCase):
    def args(self, root, **overrides):
        # Mirror the parser defaults in scripts/build.py.  Keep this in sync when
        # a new option is added there, otherwise Build() raises AttributeError.
        return argparse.Namespace(**(dict(work_root=root, jobs=2, plan=False, reuse_sdk=False,
                                         reuse_kodi=False, reuse_emuelec=False, rebuild_base=False,
                                         outputs=['partitions', 'disk'],
                                         debian_slim='1', debian_rtl8188fu='0',
                                         debian_size_mib='auto', debian_root_password_file='',
                                         debian_extra_packages=[],
                                         emuelec_skip_alsa='0', emuelec_tf_package='1',
                                         emuelec_roms_tar='',
                                         hisielec_slim='1', hisielec_base_size_mib=1024) | overrides))

    def test_all_builds_sdk_once_and_hisielec_after_debian_and_kodi(self):
        order = module.ordered(['all', 'hisielec', 'emuelec'])
        self.assertEqual(order.count('sdk'), 1)
        self.assertLess(order.index('sdk'), order.index('debian'))
        self.assertLess(order.index('debian-base'), order.index('hisielec-base'))
        self.assertNotIn('debian', module.ordered(['hisielec']))
        self.assertLess(order.index('sdk'), order.index('emuelec'))
        self.assertLess(order.index('hisielec-base'), order.index('hisielec'))
        self.assertLess(order.index('kodi'), order.index('hisielec'))
        self.assertNotIn('debian', module.ordered(['emuelec']))
        emuelec_order = module.ordered(['emuelec'])
        for port in ('sdlpal', 'revc', 'nfs3'):
            self.assertNotIn(port, emuelec_order)
        ports_order = module.ordered(['sdlpal', 'revc', 'nfs3'])
        self.assertLess(ports_order.index('runtime'), ports_order.index('sdlpal'))
        self.assertLess(ports_order.index('runtime'), ports_order.index('revc'))
        self.assertLess(ports_order.index('runtime'), ports_order.index('nfs3'))

    def test_every_consumer_gets_the_same_isolated_candidate(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {'HISTB_PLATFORM_WORK': temp + '/isolated'}):
            build = module.Build(self.args(temp))
            self.assertEqual(build.env['HISTB_612_IMAGES'], str(build.candidate))
            self.assertEqual(build.env['HISTB_612_MODULES'], str(build.candidate / 'modules'))
            self.assertEqual(build.env['HISIELEC_SDK'], str(SDK))
            self.assertEqual(build.env['HISTB_KERNEL_SERIES'], '6.12')
            self.assertEqual(build.env['HISTB_TARGET'], 'mv200')

    def test_sdk_failure_stops_before_package_or_consumer(self):
        with tempfile.TemporaryDirectory() as temp:
            build = module.Build(self.args(temp))
            with patch.object(build, 'run', side_effect=subprocess.CalledProcessError(1, 'compiler')) as run:
                with self.assertRaises(subprocess.CalledProcessError):
                    for target in module.ordered(['emuelec']):
                        build.execute(target)
                self.assertEqual(run.call_count, 1)

    def test_reuse_sdk_still_validates_candidate(self):
        with tempfile.TemporaryDirectory() as temp:
            build = module.Build(self.args(temp, reuse_sdk=True))
            with patch.object(build, 'run') as run:
                build.execute('sdk')
                self.assertEqual(run.call_count, 1)
                self.assertIn('check', run.call_args.args)
                self.assertIn(build.candidate, run.call_args.args)

    def test_base_reuse_rejects_corruption_changed_profile_and_parent(self):
        with tempfile.TemporaryDirectory() as temp:
            build = module.Build(self.args(temp))
            image, parent = Path(temp) / 'base.img', Path(temp) / 'parent.img'
            image.write_bytes(b'base'); parent.write_bytes(b'parent')
            config = {'suite': 'bookworm', 'root_password': 'test'}
            meta = {'profile': {'suite': 'bookworm'}, 'sha256': module.digest(image),
                    'config_sha256': hashlib.sha256((json.dumps(config, indent=2) + '\n').encode()).hexdigest(),
                    'script_sha256': module.digest(build.debian / 'scripts/make_base.py'),
                    'parent_sha256': module.digest(parent)}
            image.with_suffix('.json').write_text(json.dumps(meta))
            self.assertTrue(build.base_current(image, config, parent))
            self.assertFalse(build.base_current(image, dict(config, suite='trixie'), parent))
            self.assertFalse(build.base_current(image, dict(config, root_password='changed'), parent))
            parent.write_bytes(b'changed')
            self.assertFalse(build.base_current(image, config, parent))
            image.write_bytes(b'corrupt')
            self.assertFalse(build.base_current(image, config, parent))

    def test_failed_base_creation_preserves_previous_image_and_receipt(self):
        with tempfile.TemporaryDirectory() as temp:
            build = module.Build(self.args(temp))
            image = Path(temp) / 'base.img'; image.write_bytes(b'last successful image')
            receipt = image.with_suffix('.json'); receipt.write_text('previous receipt')
            with patch.object(build, 'run', side_effect=subprocess.CalledProcessError(1, 'apt')):
                with self.assertRaises(subprocess.CalledProcessError):
                    build.build_base(image, {'suite': 'bookworm'}, 500)
            self.assertEqual(image.read_bytes(), b'last successful image')
            self.assertEqual(receipt.read_text(), 'previous receipt')
            self.assertFalse(image.with_name('base.build-profile.json').exists())

    def test_plan_writes_nothing_and_all_project_entries_reach_the_graph(self):
        with tempfile.TemporaryDirectory() as temp:
            for project in (module.repository('debian'), module.repository('hisielec'), module.repository('emuelec')):
                result = subprocess.run(['bash', str(project / 'build.sh'),
                                         '--plan', '--work-root', temp], text=True, capture_output=True, check=True)
                self.assertIn('MV200 / Linux 6.12: sdk', result.stdout)
            self.assertEqual(list(Path(temp).iterdir()), [])

    def test_make_multiple_system_targets_share_one_invocation(self):
        result = subprocess.run(['make', '-n', '-f', str(SDK / 'Makefile.systems'),
                                 'debian', 'emuelec', 'OUTPUTS=disk', 'REUSE_SDK=1'],
                                text=True, capture_output=True, check=True)
        self.assertEqual(result.stdout.count('/build.sh"'), 1)
        self.assertIn('debian emuelec', result.stdout)
        self.assertIn('--outputs disk', result.stdout)
        self.assertIn('--reuse-sdk', result.stdout)

    def test_standalone_port_targets_remain_optional_builds(self):
        self.assertEqual(module.ordered(['nfs3']), ['sdk', 'runtime', 'nfs3'])
        self.assertEqual(module.ordered(['sdlpal']), ['sdk', 'runtime', 'sdlpal'])
        self.assertEqual(module.ordered(['revc']), ['sdk', 'runtime', 'revc'])
        self.assertEqual(module.ordered(['emuelec']), ['sdk', 'emuelec'])

    def test_make_configuration_selects_systems_and_output_formats(self):
        with tempfile.TemporaryDirectory() as temporary:
            config = Path(temporary) / 'config.mk'
            config.write_text('SYSTEMS = emuelec\nOUTPUTS = rootfs\n')
            result = subprocess.run(['make', '-f', str(SDK / 'Makefile.systems'), 'plan',
                                     'CONFIG=' + str(config), 'WORK_ROOT=' + temporary],
                                    text=True, capture_output=True, check=True)
            self.assertIn('sdk -> emuelec', result.stdout)
            self.assertNotIn('sdlpal', result.stdout)
            self.assertNotIn('revc', result.stdout)
            self.assertNotIn('nfs3', result.stdout)
            self.assertIn('Image outputs: rootfs', result.stdout)
            self.assertNotIn('[debian]', result.stdout)
            self.assertEqual(build_outputs := list(Path(temporary).iterdir()), [config])


if __name__ == '__main__':
    unittest.main()
