#!/usr/bin/env bash
# Use a fresh project directory. Never installs system packages or starts a model.
set -euo pipefail
cd -- "$(dirname -- "$0")"
umask 077
profile=${1:-256k}
case "$profile" in
    256k) builder=engine/n904-build.sh ;;
    512k) builder=engine/build.sh ;;
    *) echo 'Usage: bash setup.sh [256k|512k]' >&2; exit 2 ;;
esac
for tool in python3 curl git cmake tar sha256sum; do command -v "$tool" >/dev/null; done
python3 -c 'import sys; sys.exit(0 if (3,11) <= sys.version_info[:2] <= (3,13) else "Use Python 3.11 to 3.13")'
test -x "${ROCM_PATH:-/opt/rocm}/llvm/bin/clang++" || { echo 'Check ROCM_PATH and HIP SDK' >&2; exit 1; }
sha256sum --quiet -c SHA256SUMS
if [[ ! -d .venv ]]; then python3 -m venv .venv; fi
py=.venv/bin/python
"$py" -m pip install -r requirements.txt 'huggingface_hub[cli]==0.34.4'
archive=strata-ac85058.tar.gz
if [[ ! -e "$archive" ]]; then
    curl -fL --retry 3 https://codeload.github.com/saatvik-viniak/Strata/tar.gz/ac85058cad203cbd5aa2ea726fe2156a162eb0ef -o "$archive.part"
    echo 'eb830a7c8941f1a996a962d252e4eaf62cb2ac7b21c16354bcec5d925c58a941  strata-ac85058.tar.gz.part' | sha256sum -c -
    mv -- "$archive.part" "$archive"
fi
build="build-$profile"
if [[ ! -f "$build/strata.profile" ]]; then
    bash "$builder" "$archive" "$build"
fi
if [[ ! -d assets ]]; then
    if [[ ! -f models/Qwen4-35B-A3B-Q4_K_M.gguf || ! -f models/mtp-Qwen4-35B-A3B-Q4_K_M.gguf ]]; then
        .venv/bin/hf download loom-fun/Qwen4-35B-A3B-GGUF \
            Qwen4-35B-A3B-Q4_K_M.gguf mtp-Qwen4-35B-A3B-Q4_K_M.gguf \
            --revision 900d704785a9c33062361bf7d773655f99d30fe6 --local-dir models
    fi
    "$py" -B weights/prepare.py --strata "$build/upstream" --models models --out assets
fi
if [[ "$profile" == 256k ]]; then
    if [[ ! -d assets/draft && ( ! -f models/dflash2/model.safetensors || ! -f models/dflash2/config.json ) ]]; then
        .venv/bin/hf download RadixArk/Qwen4-35B-A3B-Dflash2 model.safetensors config.json \
            --revision cb9d9b21871526620506c9a6fb4d3f5ffff1bdc7 --local-dir models/dflash2
    fi
    "$py" -B weights/draft.py --strata "$build/upstream" --models models/dflash2 --assets assets
fi
"$py" -B launcher.py check --profile "$profile"
echo "Ready. Start manually with .venv/bin/python launcher.py serve --profile $profile"
