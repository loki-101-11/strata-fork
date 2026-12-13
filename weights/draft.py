"""Prepare the two Qwen4 256K draft assets offline using the pinned Strata tools."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import struct
import tempfile


WEIGHT_SHA = "50dd263ecee4e8e8ec26c1a7c3d3b9630450305483c35cad2f4b60cb7ad3dc9d"
OUTPUT_SHA = {
    "flash4.pack": "1996046c2443feb8b1bb968d5592d0b3f68506b0adb44d935edeff815ed68beb",
    "enko.bin": "36a6adc82f1151a6ebcd7eaf63f9e2b2ca73b0a41743fb37929a3646c894e202",
}


def check(path, expected):
    with path.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != expected:
        raise ValueError(f"SHA-256 mismatch for {path.name}: {actual}")


def load_tool(source, expected):
    check(source, expected)
    spec = importlib.util.spec_from_file_location(source.stem, source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def vocabulary(strata, assets, output):
    """Append Hangul tokens and partial UTF-8 sequences to Strata's English draft list."""
    en = strata / "engine/src/split/data/draft_vocab_en.bin"
    vocab = assets / "pack/tokenizer/vocab.json"
    check(en, "369151522226a5edaa5f12cfd1e2ae7db8f4fbdbd222f3dcf327dced9597fb25")
    check(vocab, "4ba64f0332abcfb0b600b7df1537d1e836e68009d5fb7cdb77339738dc6365c4")
    tok = load_tool(strata / "terminal/tools/strata_tokenizer.py",
                    "36b66ab36fc926da46282e6c7a8b28aa45a0e11601b9bdfbc9fead39610032a5")
    original = struct.unpack("<40525i", en.read_bytes())
    additions = set()
    hangul = re.compile("[\u1100-\u11ff\u3130-\u318f\uac00-\ud7af]")
    for token, index in json.loads(vocab.read_text(encoding="utf-8")).items():
        try:
            raw = bytes(tok.UNICODE_TO_BYTE[c] for c in token)
        except KeyError:
            continue
        try:
            if hangul.search(raw.decode("utf-8")):
                additions.add(index)
        except UnicodeDecodeError:
            additions.add(index)
    ids = [*original, *sorted(additions.difference(original))]
    output.write_bytes(struct.pack("<47972i", *ids))


def pack_draft(strata, models, output):
    weights = models / "model.safetensors"
    config = models / "config.json"
    check(weights, WEIGHT_SHA)
    check(config, "62812584d0cb5a1824a8141d7996cd546a97df952fe785a8e6e0c07e96a0801f")
    converter = load_tool(strata / "terminal/tools/dflash2_pack.py",
                          "5d6778218595caea070a96c3ccc99a798b77a6df6be76fe386cedfab4a57cf71")
    converter.pack(weights, config, output, q4=True, q4_selector=True, say=lambda _: None)
    # The upstream converter always writes a Flash-Next source label.
    # Replace just that line and preserve the original data offset.
    with output.open("r+b") as stream:
        magic, version, size = struct.unpack("<4sII", stream.read(12))
        if magic != b"DF2P" or version != 1 or not 0 < size < 65536:
            raise ValueError("Unexpected DFlash2 header")
        header = stream.read(size).decode("ascii").strip()
        label = "cfg source RadixArk/Qwen4-35B-A3B-Dflash2_" + WEIGHT_SHA[:12]
        header, count = re.subn(r"^cfg source incoai/.+$", label, header, flags=re.MULTILINE)
        updated = (header + "\n").encode("ascii")
        if count != 1 or len(updated) > size or header.count("\nt ") != 81:
            raise ValueError("Unexpected DFlash2 index")
        stream.seek(12)
        stream.write(updated.ljust(size, b" "))


def verify(directory):
    for name, expected in OUTPUT_SHA.items():
        check(directory / name, expected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--strata", required=True, type=Path, help="pinned Strata source tree")
    parser.add_argument("--models", required=True, type=Path, help="RadixArk model directory")
    parser.add_argument("--assets", required=True, type=Path, help="output of weights/prepare.py")
    args = parser.parse_args()
    dest = args.assets / "draft"
    if dest.exists() or dest.is_symlink():
        verify(dest)
        print("Verified existing flash4.pack and enko.bin")
        return
    if not __debug__:
        parser.error("The upstream packer requires Python assertions. Disable -O.")
    with tempfile.TemporaryDirectory(dir=args.assets, prefix=".dflash2-") as temp:
        stage = Path(temp) / "draft"
        stage.mkdir(mode=0o700)
        vocabulary(args.strata, args.assets, stage / "enko.bin")
        pack_draft(args.strata, args.models, stage / "flash4.pack")
        verify(stage)
        if dest.exists() or dest.is_symlink():
            raise FileExistsError(dest)
        stage.rename(dest)
    print("Prepared and verified flash4.pack and enko.bin")


if __name__ == "__main__":
    main()
