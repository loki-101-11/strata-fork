#!/usr/bin/env bash
# Apply the Qwen4 256K DFlash2 sources on top of the common gfx1100 patch.
set -euo pipefail
if [[ $# -lt 2 || $# -gt 3 || ( $# -eq 3 && $3 != --prepare-only ) ]]; then
    echo "Usage: bash n904-build.sh <pinned-upstream.tar.gz> <new-build-directory> [--prepare-only]" >&2
    exit 2
fi
here=$(cd -- "$(dirname -- "$0")" && pwd)
build=$(realpath -m -- "$2")
# Treat the extracted source as independent even under a Git checkout.
unset GIT_DIR GIT_WORK_TREE
export GIT_CEILING_DIRECTORIES="$build"
bash "$here/build.sh" "$1" "$build" --prepare-only
source_dir="$build/upstream"
python3 - "$here" "$source_dir" <<'PY'
import hashlib
import json
from pathlib import Path
import subprocess
import sys

here, source = map(Path, sys.argv[1:])
manifest = json.loads((here / "n904-files.json").read_text())
patch = here / "n904.patch"

def verify(path, expected):
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise SystemExit(f"Unexpected SHA-256 for {path.name}")

verify(patch, manifest["patch_sha256"])
subprocess.run(["git", "apply", "--whitespace=nowarn", str(patch)], cwd=source, check=True)
for name, digest in manifest["files"].items():
    verify(source / name, digest)
print(f"Verified {len(manifest['files'])} files for n904")
PY
if [[ ${3:-} == --prepare-only ]]; then
    echo "Prepared n904 in $source_dir"
    exit 0
fi
rocm=${ROCM_PATH:-/opt/rocm}
cmake -S "$source_dir/engine" -B "$build" \
    -DCMAKE_BUILD_TYPE=Release "-DCMAKE_HIP_COMPILER=$rocm/llvm/bin/clang++" \
    -DCMAKE_HIP_ARCHITECTURES=gfx1100 "-DCMAKE_PREFIX_PATH=$rocm" \
    -DSTRATA_GEOMETRY=q4_lite -DSTRATA_AMD_COMMUNITY_TUNING=ON \
    -DSTRATA_BUILD_TESTS=OFF -DSTRATA_ENABLE_HIP=ON -DSTRATA_ENABLE_CUDA=OFF
cmake --build "$build" --parallel "${BUILD_JOBS:-4}" --target strata
"$build/strata" --version
sha256sum "$build/strata"
echo "256k $(sha256sum < "$build/strata" | cut -c1-64)" > "$build/strata.profile"
