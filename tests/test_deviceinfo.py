"""The deviceinfo generator must match the SDK mkdeviceinfo layout byte for byte."""
import importlib.util
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('deviceinfo', ROOT / 'scripts/deviceinfo.py')
deviceinfo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(deviceinfo)

DEFAULT_TEXT = """\
# comment
MAC=FFFFFFFFFFFF
SN=1d000021
OUI=00000003
HW=00000001
"""


class DeviceInfoTests(unittest.TestCase):
    def test_default_layout_matches_mkdeviceinfo(self):
        image = deviceinfo.encode(deviceinfo.canonical(deviceinfo.parse_text(
            self.write(DEFAULT_TEXT))))
        self.assertEqual(len(image), 512 * 1024)
        expected = (b'FFFFFFFFFFFF\0' b'1d000021\0' b'MAGICNUM=deviceinfo\0'
                    b'LENGTH=00000053\0' b'OUI=00000003\0' b'HW=00000001\0')
        self.assertEqual(image[:len(expected)], expected)
        self.assertEqual(set(image[len(expected):]), {0xFF})
        parsed = deviceinfo.decode_bytes(image)
        self.assertEqual(parsed['length'], 0x53)
        self.assertEqual(parsed['fields'], {
            'MAC': 'FFFFFFFFFFFF', 'SN': '1d000021', 'OUI': '00000003', 'HW': '00000001'})

    def test_custom_values_and_colon_mac(self):
        text = 'MAC=aa:bb:cc:dd:ee:ff\nSN=0xdeadbeef\nOUI=0x00000007\nHW=2\n'
        with self.assertRaises(deviceinfo.DeviceInfoError):
            deviceinfo.canonical(deviceinfo.parse_text(self.write(text)))
        image = deviceinfo.encode(deviceinfo.canonical(deviceinfo.parse_text(
            self.write('MAC=aa:bb:cc:dd:ee:ff\nSN=0xDEADBEEF\nOUI=0x00000007\nHW=00000002\n'))))
        fields = deviceinfo.decode_bytes(image)['fields']
        self.assertEqual(fields, {
            'MAC': 'AABBCCDDEEFF', 'SN': 'deadbeef', 'OUI': '00000007', 'HW': '00000002'})
        self.assertIn(b'AABBCCDDEEFF\0deadbeef\0MAGICNUM=deviceinfo\0', image)

    def test_length_changes_with_field_width(self):
        image = deviceinfo.encode({'MAC': '001122334455', 'SN': '00000001',
                                   'OUI': '00000003', 'HW': '00000001'})
        self.assertEqual(deviceinfo.decode_bytes(image)['length'], 0x53)

    def test_rejects_bad_mac_and_bad_text(self):
        for mac in ('000000000000', '0000:00:00:00:00', '01005e000001', 'GGGGGGGGGGGG'):
            with self.subTest(mac=mac), self.assertRaises(deviceinfo.DeviceInfoError):
                deviceinfo.normalize_mac(mac)
        for text in ('MAC=001122334455\nSN=00000001\nOUI=00000003\n',
                     'MAC=001122334455\nMAC=001122334456\nSN=1\nOUI=1\nHW=1\n',
                     'MAC=001122334455\nSN=00000001\nOUI=00000003\nHW=00000001\nFOO=1\n'):
            with self.subTest(text=text), self.assertRaises(deviceinfo.DeviceInfoError):
                deviceinfo.canonical(deviceinfo.parse_text(self.write(text)))

    def test_decode_rejects_corrupt_images(self):
        good = bytearray(deviceinfo.encode(deviceinfo.DEFAULTS))
        bad_magic = bytearray(good)
        bad_magic[22:30] = b'XXXXXXXX'
        bad_length = bytearray(good)
        bad_length[52:60] = b'00000099'
        dirty = bytearray(good)
        dirty[-1] = 0x00
        short = good[:1024]
        for label, data in [('magic', bad_magic), ('length', bad_length),
                            ('dirty', dirty), ('short', short)]:
            with self.subTest(label=label), self.assertRaises(deviceinfo.DeviceInfoError):
                deviceinfo.decode_bytes(bytes(data))

    def test_cli_generate_validate_decode(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / 'deviceinfo.txt'
            source.write_text(DEFAULT_TEXT)
            image = root / 'deviceinfo.img'
            result = subprocess.run(
                ['python3', str(ROOT / 'scripts/deviceinfo.py'), 'generate',
                 '--input', str(source), '--output', str(image)],
                capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(image.stat().st_size, 512 * 1024)
            decoded = subprocess.run(
                ['python3', str(ROOT / 'scripts/deviceinfo.py'), 'decode', '--image', str(image)],
                capture_output=True, text=True)
            self.assertEqual(decoded.returncode, 0, decoded.stderr)
            self.assertIn('MAC=FFFFFFFFFFFF', decoded.stdout)
            self.assertIn('SN=1d000021', decoded.stdout)
            self.assertIn('LENGTH=0x53', decoded.stdout)
            checked = subprocess.run(
                ['python3', str(ROOT / 'scripts/deviceinfo.py'), 'validate', '--image', str(image)],
                capture_output=True, text=True)
            self.assertEqual(checked.returncode, 0, checked.stderr)

    def write(self, text):
        temp = tempfile.NamedTemporaryFile('w', suffix='.txt', delete=False)
        self.addCleanup(Path(temp.name).unlink)
        with temp:
            temp.write(text)
        return temp.name


if __name__ == '__main__':
    unittest.main()
