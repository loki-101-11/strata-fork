"""Expand one native Flash-Next reference template. Never execute the engine."""
import argparse
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TABLE = {
    "rdna3-iq3-32k": "100200",
    "rdna3-iq4-256k": "100200",
    "swift-iq4-official-256k": "100200",
    "swift-iq4-256k": "100201",
    "swift-iq4-512k": "100201",
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("template", choices=TABLE)
    for name in ("pack", "gguf", "profile", "mtp", "ple", "embedding", "libs", "worker"):
        parser.add_argument("--" + name, type=Path)
    args = parser.parse_args()
    spec = json.loads((ROOT / (args.template + ".json")).read_text())
    table = ROOT / f"gfx1100-hipblaslt-{TABLE[args.template]}.txt"
    paths = {"table": table, **vars(args)}
    if args.template.startswith("swift-") and args.ple is None:
        paths["ple"] = args.gguf

    def expand(value):
        if not value.startswith("{"):
            return value
        name = value[1:-1]
        path = paths.get(name)
        if path is None:
            parser.error(f"{args.template} requires --{name}")
        path = path.expanduser().absolute()
        if name in {"libs", "pack", "mtp"}:
            if not path.is_dir():
                parser.error(f"Expected directory for --{name}")
        elif not path.is_file():
            parser.error(f"Expected file for --{name}")
        if name == "worker" and not os.access(path, os.X_OK):
            parser.error("--worker must be executable")
        return str(path)

    spec["args"] = [expand(v) for v in spec["args"]]
    spec["env"] = {k: expand(v) for k, v in spec["env"].items()}
    print(json.dumps(spec, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
