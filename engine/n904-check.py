"""Compare the embedded gfx1100 machine code against the measured n904 build.

Only reads ELF data. The executable is never launched, and no GPU is needed.
The digest covers device .text sections including duplicates, ignoring link order.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import struct


def section(image, name, machine):
    """Read one section of a little-endian ELF64 executable."""
    if image[:6] != b"\x7fELF\x02\x01" or struct.unpack_from("<H", image, 18)[0] != machine:
        raise ValueError("Expected an ELF64 image of the correct architecture")
    offset, = struct.unpack_from("<Q", image, 40)
    stride, count, strings_idx = struct.unpack_from("<HHH", image, 58)
    if stride != 64 or not 0 < strings_idx < count or offset + count * stride > len(image):
        raise ValueError("Invalid section table")

    def entry(i):
        return struct.unpack_from("<IIQQQQ", image, offset + i * stride)

    def payload(i):
        start, size = entry(i)[4:6]
        if size == 0 or start + size > len(image):
            raise ValueError("Empty or truncated ELF section")
        return image[start:start + size]

    strings = bytes(payload(strings_idx))
    for i in range(count):
        if strings.startswith(name + b"\x00", entry(i)[0]):
            return payload(i)
    raise ValueError(f"Missing ELF section {name!r}")


def fingerprint(path):
    fatbin = section(memoryview(path.read_bytes()), b".hip_fatbin", 62)  # EM_X86_64
    digests = []
    for match in re.finditer(rb"\x7fELF\x02\x01", fatbin):
        instructions = section(fatbin[match.start():], b".text", 224)  # EM_AMDGPU
        digests.append(hashlib.sha256(instructions).digest())
    if not digests:
        raise ValueError("No uncompressed GPU images found")
    return {
        "images": len(digests),
        "sorted_text_digest_sha256": hashlib.sha256(b"".join(sorted(digests))).hexdigest(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    args = parser.parse_args()
    receipt = Path(__file__).with_name("n904-build.json")
    try:
        expected = json.loads(receipt.read_text())["reference_device_code"]
        actual = fingerprint(args.executable)
    except (OSError, ValueError, KeyError, struct.error) as exc:
        parser.error(str(exc))
    print(json.dumps(actual, indent=2))
    if actual != expected:
        raise SystemExit("Device code differs. Check compiler, flags and source revision.")
    print("Embedded GPU instruction hashes match the n904 reference.")


if __name__ == "__main__":
    main()
