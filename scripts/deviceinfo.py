#!/usr/bin/env python3
"""Generate, validate and decode HiSilicon eMMC deviceinfo images.

The binary layout matches the SDK ``mkdeviceinfo`` tool: a 512 KiB buffer
filled with 0xFF that starts with six consecutive NUL-terminated fields:

    MAC (12 hex digits, no separators)
    SN  (%08x)
    MAGICNUM=deviceinfo
    LENGTH=%08x          (bytes used up to and including the final NUL)
    OUI=%08x
    HW=%08x

The image is written to a standalone 512 KiB file; the 4 MiB ``deviceinfo``
partition is padded with 0xFF by the packaging tools.
"""
import argparse
import re
import sys
from pathlib import Path

IMAGE_SIZE = 512 * 1024
FILL = 0xFF
MAGIC = "MAGICNUM=deviceinfo"
FIELDS = ("MAC", "SN", "OUI", "HW")
DEFAULTS = {
    "MAC": "FFFFFFFFFFFF",
    "SN": "1d000021",
    "OUI": "00000003",
    "HW": "00000001",
}
HEX8 = re.compile(r"^[0-9a-fA-F]{8}$")
MAC12 = re.compile(r"^[0-9a-fA-F]{12}$")
MAC_COLON = re.compile(r"^(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}$")


class DeviceInfoError(ValueError):
    """Raised for malformed configuration or deviceinfo images."""


def normalize_mac(value):
    """Return the 12 uppercase hex digits for *value* (colons optional)."""
    text = value.strip()
    if MAC_COLON.match(text):
        text = text.replace(":", "")
    elif not MAC12.match(text):
        raise DeviceInfoError("MAC must be 12 hex digits or six colon-separated octets: %r" % value)
    digits = text.upper()
    octets = [int(digits[i:i + 2], 16) for i in range(0, 12, 2)]
    if all(item == 0 for item in octets):
        raise DeviceInfoError("MAC must not be the all-zero address")
    if octets[0] & 0x01 and digits != "FFFFFFFFFFFF":
        raise DeviceInfoError("MAC must not be a multicast address")
    return digits


def normalize_hex8(name, value):
    text = value.strip()
    if text.lower().startswith("0x"):
        text = text[2:]
    if not HEX8.match(text):
        raise DeviceInfoError("%s must be 8 hex digits: %r" % (name, value))
    return text.lower()


def parse_text(path):
    """Parse KEY=VALUE lines. Unknown, duplicate or missing keys are errors."""
    values = {}
    for number, raw in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise DeviceInfoError("%s:%d: expected KEY=VALUE" % (path, number))
        key, value = line.split("=", 1)
        key = key.strip().upper()
        value = value.strip()
        if key not in FIELDS:
            raise DeviceInfoError("%s:%d: unknown key %r" % (path, number, key))
        if key in values:
            raise DeviceInfoError("%s:%d: duplicate key %s" % (path, number, key))
        values[key] = value
    missing = [key for key in FIELDS if key not in values]
    if missing:
        raise DeviceInfoError("%s: missing keys: %s" % (path, ", ".join(missing)))
    return values


def canonical(values):
    """Normalize a mapping to the on-image representation."""
    missing = [key for key in FIELDS if key not in values]
    if missing:
        raise DeviceInfoError("missing keys: " + ", ".join(missing))
    unknown = sorted(set(values) - set(FIELDS))
    if unknown:
        raise DeviceInfoError("unknown keys: " + ", ".join(unknown))
    return {
        "MAC": normalize_mac(values["MAC"]),
        "SN": normalize_hex8("SN", values["SN"]),
        "OUI": normalize_hex8("OUI", values["OUI"]),
        "HW": normalize_hex8("HW", values["HW"]),
    }


def encode(values):
    """Encode canonical values into the full 512 KiB deviceinfo buffer."""
    fields = canonical(values)
    buffer = bytearray([FILL]) * IMAGE_SIZE
    position = 0

    def put(text):
        nonlocal position
        raw = text.encode("ascii") + b"\0"
        buffer[position:position + len(raw)] = raw
        position += len(raw)
        return position

    put(fields["MAC"])
    put(fields["SN"])
    put(MAGIC)
    length_offset = position
    put("LENGTH=12345678")  # fixed-width placeholder, rewritten below
    put("OUI=%08x" % int(fields["OUI"], 16))
    put("HW=%08x" % int(fields["HW"], 16))
    length = "LENGTH=%08x" % position
    raw = length.encode("ascii") + b"\0"
    buffer[length_offset:length_offset + len(raw)] = raw
    return bytes(buffer)


def decode_bytes(data, *, strict=True):
    """Parse the leading NUL-terminated fields of an image buffer."""
    if len(data) < IMAGE_SIZE:
        raise DeviceInfoError("image is %d bytes, expected at least %d" % (len(data), IMAGE_SIZE))
    head = data[:IMAGE_SIZE]
    strings = []
    start = 0
    for _ in range(6):
        end = head.find(b"\0", start)
        if end < 0:
            raise DeviceInfoError("unterminated field at offset %d" % start)
        raw = head[start:end]
        try:
            strings.append(raw.decode("ascii"))
        except UnicodeDecodeError:
            raise DeviceInfoError("non-ASCII field at offset %d" % start)
        start = end + 1
    mac, sn, magic, length_field, oui, hw = strings
    if magic != MAGIC:
        raise DeviceInfoError("bad magic field %r, expected %r" % (magic, MAGIC))
    if not length_field.startswith("LENGTH="):
        raise DeviceInfoError("bad length field %r" % length_field)
    try:
        declared = int(length_field.split("=", 1)[1], 16)
    except ValueError:
        raise DeviceInfoError("bad length value %r" % length_field)
    if declared != start:
        raise DeviceInfoError("declared length 0x%x does not match field size 0x%x" % (declared, start))
    if declared > IMAGE_SIZE:
        raise DeviceInfoError("declared length 0x%x exceeds image size" % declared)
    if strict:
        trailing = head[declared:]
        if any(byte != FILL for byte in trailing):
            raise DeviceInfoError("unused image area after 0x%x is not 0xFF" % declared)
        if len(data) > IMAGE_SIZE and any(byte != FILL for byte in data[IMAGE_SIZE:]):
            raise DeviceInfoError("partition data after 512 KiB is not 0xFF")
    result = {
        "MAC": normalize_mac(mac),
        "SN": normalize_hex8("SN", sn),
    }
    if not oui.startswith("OUI=") or not hw.startswith("HW="):
        raise DeviceInfoError("bad OUI/HW field")
    result["OUI"] = normalize_hex8("OUI", oui.split("=", 1)[1])
    result["HW"] = normalize_hex8("HW", hw.split("=", 1)[1])
    return {
        "fields": result,
        "raw": {
            "MAC": mac,
            "SN": sn,
            "MAGICNUM": magic,
            "LENGTH": length_field,
            "OUI": oui,
            "HW": hw,
        },
        "length": declared,
    }


def read_image(path):
    return Path(path).read_bytes()


def generate_command(args):
    values = canonical(parse_text(args.input))
    image = encode(values)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(output.name + ".tmp")
    temporary.write_bytes(image)
    temporary.replace(output)
    print("deviceinfo image: %s (%d bytes)" % (output, len(image)))
    print("MAC=%s SN=%s OUI=%s HW=%s LENGTH=0x%x" % (
        values["MAC"], values["SN"], values["OUI"], values["HW"], 0x53))
    return 0


def validate_command(args):
    try:
        parsed = decode_bytes(read_image(args.image))
    except DeviceInfoError as error:
        print("invalid deviceinfo image: %s" % error, file=sys.stderr)
        return 1
    print("valid: LENGTH=0x%x MAC=%s SN=%s OUI=%s HW=%s" % (
        parsed["length"], parsed["fields"]["MAC"], parsed["fields"]["SN"],
        parsed["fields"]["OUI"], parsed["fields"]["HW"]))
    return 0


def decode_command(args):
    try:
        parsed = decode_bytes(read_image(args.image))
    except DeviceInfoError as error:
        print("invalid deviceinfo image: %s" % error, file=sys.stderr)
        return 1
    for key in ("MAC", "SN", "OUI", "HW"):
        print("%s=%s" % (key, parsed["fields"][key]))
    print("LENGTH=0x%x" % parsed["length"])
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    generate = commands.add_parser("generate", help="build a 512 KiB deviceinfo image from text")
    generate.add_argument("--input", required=True, help="KEY=VALUE text file (MAC/SN/OUI/HW)")
    generate.add_argument("--output", required=True, help="destination image path")
    generate.set_defaults(handler=generate_command)
    validate = commands.add_parser("validate", help="verify an existing image")
    validate.add_argument("--image", required=True)
    validate.set_defaults(handler=validate_command)
    decode = commands.add_parser("decode", help="print fields from an existing image")
    decode.add_argument("--image", required=True)
    decode.set_defaults(handler=decode_command)
    args = parser.parse_args(argv)
    try:
        return args.handler(args)
    except (OSError, DeviceInfoError) as error:
        print("deviceinfo: %s" % error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
