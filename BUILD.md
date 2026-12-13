# Qwen4 512K MTP2 on Radeon RX 7900 XTX

For the 256K DFlash2 profile, use the [n904 instructions](engine/n904.md).

This is a Linux x86-64 build for AMD gfx1100, the Qwen4 q4_lite geometry, and ROCm 7.2.0. It applies the tested local kernel changes to the exact public Strata source revision used for the experiment. The patch brings the experimental object files into the CMake build so a clean checkout is sufficient. Building the executable uses the CPU compiler. Running inference requires the GPU.

## Build from the public source archive

Use Python 3.11+, Bash, Git, GNU tar, GNU coreutils, CMake, a C++20 host compiler and the ROCm HIP development installation including hipBLAS, rocBLAS and hipBLASLt. The tested system used CMake 3.28.3, GNU C++ 13.3, and the ROCm 7.2.0 compiler. The instructions assume the current directory contains this guide and the engine subdirectory.

```sh
curl -fL --retry 3 \
  https://codeload.github.com/saatvik-viniak/Strata/tar.gz/ac85058cad203cbd5aa2ea726fe2156a162eb0ef \
  -o strata-ac85058.tar.gz
ROCM_PATH=/opt/rocm BUILD_JOBS=4 bash engine/build.sh \
  strata-ac85058.tar.gz ./build-512k
```

Use a new output directory. The script checks the 49,492,123-byte upstream archive against its recorded SHA-256, extracts a private source tree into that directory, applies the patch, verifies its digest and all 15 resulting source files, verifies the [API adapter](engine/api.patch) and compiles the strata target. The executable is `./build-512k/strata`. Strata's model preparation tools are in `./build-512k/upstream/terminal/tools`. To validate and extract only the source, give the script a separate output directory and append `--prepare-only`.

[Upstream pull request #7774](https://github.com/Niko1221/Strata/pull/7774) · [Pinned source revision](https://github.com/saatvik-viniak/Strata/tree/ac85058cad203cbd5aa2ea726fe2156a162eb0ef) · [Source and patch hashes](engine/base-files.json) · [Upstream MIT license](engine/LICENSE.Strata)

## What this patch changes

The baseline includes Strata's Qwen4 loader, execution engine, multi-token prediction, and GPU kernels. Seven experimental compilation units used in the recorded build cover prompt execution, attention scoring, routed expert arithmetic, recurrent computation, packed attention, expert-group instrumentation and the recurrent gate pair. The patch carries the supporting headers and the adapter that exposes merged GGUF tensor rows to the loader. Some code paths are optional and selected by the profile. The [512K profile](profiles/512k.json) supplies the measured chunk size and environment.

A source rebuild can produce a different executable hash because compiler and linker inputs contain paths and the CMake integration differs from the original experiment's object overlay. The original benchmark executable SHA-256 was `870db648c1143400faeb551643ef8b4c50ea29e8946560b39f392af5e684a739`. Compare actual prompt/output token IDs and measured throughput as well as the source checksums when reporting a replication.

The measured model included a separate multi-token-prediction GGUF. Prepare the main pack, draft pack and expert slots from the pinned model independently, then run `python3 launcher.py check --profile 512k` and `python3 launcher.py serve --profile 512k`. The engine source patch contains no model weights, tuning daemon, or system setting changes. The primary upstream license notice is included in engine/LICENSE.Strata. Keep the upstream third-party notices with their sources if distributing those sources or compiled binaries.

## Attribution and verification

The base is Niko1221 and the Strata contributors' engine, with Qwen4 support from upstream pull request #7774 by saatvik-viniak. The expert translation unit credits ggml/llama.cpp for its dot products, quantizers and block definitions. The included patch builds on that implementation. The bundled ggml notice matches upstream's pinned version `3cf03257f219afbe7334045ff7c6a06ac68c627d`. The source archive also carries the notices for its other dependencies under `engine/third_party/`, including gufo, libstrix and sfnx. These steps build those sources locally. Read the notices for the specific components you bundle if publishing a binary distribution. [Strata license](engine/LICENSE.Strata) · [ggml license](engine/LICENSE.ggml)

On the test machine the pinned archive passed patch application and produced a complete executable in a clean build directory with no unresolved loader symbols. The GPU machine instructions (the embedded device ELF `.text` sections for six compilation units) matched the experiment's original object files byte for byte. All 156 host executable sections of the prompt-processing object also matched. These checks cover the optimized translation units. A full-model check additionally tests loading, execution and output. [Build and code comparison receipt](engine/clean-build.json) · [Prepare the model assets](weights/README.md) · [512K measurements](measurements/README.md)
