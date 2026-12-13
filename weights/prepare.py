"""Prepare a native Strata pack from two checksum-pinned public GGUFs. Requires Python 3.11+ and NumPy."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
MODEL = "Qwen4-35B-A3B-Q4_K_M.gguf"
DIGESTS = {
    MODEL: "064e8f1ca0dd253ca8e6ee0120824aec43c005163654e69f7f770bf640197dea",
    "mtp-" + MODEL: "f77f351497d0f9143b8164a20170468715b77265370f75b5bc06e08c78e54330",
}

def check(path, expected):
    with path.open("rb") as source:
        actual = hashlib.file_digest(source, "sha256").hexdigest()
    if actual != expected:
        raise ValueError(f"SHA-256 mismatch for {path.name}: {actual}")

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--strata", required=True, type=Path, help="source tree containing terminal/tools from ac85058")
    parser.add_argument("--models", required=True, type=Path, help="directory holding both GGUFs by their public names")
    parser.add_argument("--out", required=True, type=Path, help="new output directory")
    args = parser.parse_args()
    if not __debug__:
        parser.error("Packing requires assertions. Disable -O.")
    tools = (args.strata / "terminal/tools").resolve(strict=True)
    dest = args.out.absolute()
    if dest.exists() or dest.is_symlink():
        parser.error("--out must be a new path")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(dest.parent).free < 1450 * 1024**2:
        parser.error("allow at least 1,450 MiB free for the generated files")
    for name, digest in DIGESTS.items():
        check(args.models / name, digest)
    env = dict(os.environ, PYTHONPATH=str(tools), PYTHONDONTWRITEBYTECODE="1")
    def invoke(script, *params):
        subprocess.run([sys.executable, "-B", str(script), *map(str,params)], env=env, check=True)
    with tempfile.TemporaryDirectory(prefix=".qwen4-pack-", dir=dest.parent) as temp:
        stage = Path(temp) / "assets"
        stage.mkdir()
        invoke(HERE/"pack_body.py", "--gguf", args.models/MODEL, "--compat-bf16", "--out", stage/"pack")
        invoke(HERE/"pack_mtp.py", "--gguf", args.models/("mtp-"+MODEL), "--out", stage/"mtp")
        invoke(tools/"make_profile.py", "--no-base", "--n-layer", 40, "--n-expert", 256, "--out", stage/"expert-profile.bin")
        # This upstream note embeds the machine's absolute input path. Keep just its public filename.
        note = stage / "pack/compat-bf16.json"
        data = json.loads(note.read_text())
        data["source"] = MODEL
        note.write_text(json.dumps(data, indent=2)+"\n")
        expected = json.loads((HERE/"runtime-sha256.json").read_text())
        for relative, digest in expected.items():
            check(stage / relative, digest)
        if dest.exists() or dest.is_symlink():
            parser.error("--out appeared while packing")
        stage.rename(dest)
        print(f"Verified {len(expected)} runtime files in {dest}")

if __name__ == "__main__":
    main()
