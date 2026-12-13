#!/usr/bin/env bash
# Build exactly the public source patch in a fresh directory without installing it.
set -euo pipefail

if [[ $# -lt 2 || $# -gt 3 || ( $# -eq 3 && $3 != --prepare-only ) ]]; then
    echo "Usage: bash build.sh <pinned-upstream.tar.gz> <new-build-directory> [--prepare-only]" >&2
    exit 2
fi
here=$(cd -- "$(dirname -- "$0")" && pwd)
archive=$(realpath -- "$1")
output=$(realpath -m -- "$2")
rocm=${ROCM_PATH:-/opt/rocm}
jobs=${BUILD_JOBS:-4}
expected=eb830a7c8941f1a996a962d252e4eaf62cb2ac7b21c16354bcec5d925c58a941
actual=$(sha256sum -- "$archive")
if [[ ${actual%% *} != "$expected" ]]; then
    echo "The source archive SHA-256 differs from the tested upstream snapshot." >&2
    exit 1
fi
if [[ ! "$jobs" =~ ^[1-9][0-9]*$ ]]; then
    echo "BUILD_JOBS must be a positive integer" >&2
    exit 2
fi
mkdir -p -- "$(dirname -- "$output")"
mkdir -- "$output"
source_dir="$output/upstream"
mkdir -- "$source_dir"
tar -xzf "$archive" --strip-components=1 --wildcards -C "$source_dir" \
    '*/engine/*' '*/terminal/*' '*/LICENSE'
(
    unset GIT_DIR GIT_WORK_TREE
    export GIT_CEILING_DIRECTORIES="$output"
    cd -- "$source_dir"
    git apply --whitespace=nowarn "$here/api.patch"
    echo '8a9cb4f7f34c3dc83db6980762c87c9a4723e8b0a1214b711cf6ffd73cf10a9f  terminal/serve/server.py' | sha256sum -c -
    git apply --check --whitespace=nowarn "$here/gfx1100.patch"
    git apply --whitespace=nowarn "$here/gfx1100.patch"
)
python3 - "$source_dir" "$here/base-files.json" "$here/gfx1100.patch" <<'PYHASH'
import hashlib
import json
from pathlib import Path
import sys

source, metadata, patch = map(Path, sys.argv[1:])
manifest = json.loads(metadata.read_text())
def verify(path, expected):
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise SystemExit(f"Unexpected SHA-256 for {path.name}")

verify(patch, manifest["patch_sha256"])
for name, record in manifest["touched_files"].items():
    verify(source / name, record["patched_sha256"])
print(f"Verified patch and {len(manifest['touched_files'])} patched source files")
PYHASH
if [[ ${3:-} == --prepare-only ]]; then
    echo "Prepared $source_dir"
    exit 0
fi
cmake -S "$source_dir/engine" -B "$output" \
    -DCMAKE_BUILD_TYPE=Release "-DCMAKE_HIP_COMPILER=$rocm/llvm/bin/clang++" \
    -DCMAKE_HIP_ARCHITECTURES=gfx1100 "-DCMAKE_PREFIX_PATH=$rocm" \
    -DSTRATA_GEOMETRY=q4_lite -DSTRATA_AMD_COMMUNITY_TUNING=ON \
    -DSTRATA_BUILD_TESTS=OFF -DSTRATA_ENABLE_HIP=ON -DSTRATA_ENABLE_CUDA=OFF
cmake --build "$output" --parallel "$jobs" --target strata
"$output/strata" --version
sha256sum "$output/strata"
echo "512k $(sha256sum < "$output/strata" | cut -c1-64)" > "$output/strata.profile"
