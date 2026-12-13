# Strata Fork · Radeon RX 7900 XTX

Run **Qwen4-35B-A3B Q4_K_M** on a single Radeon RX 7900 XTX with Strata HIP for Linux. The server supports OpenAI-compatible chat completions and streaming. The two profiles share the same base weights. Run one profile at a time.

[한국어](README.md) · [Installation](#installation) · [Performance and test conditions](#performance-and-test-conditions) · [LAN access](gateway/README.md)

Agents should follow [AGENTS.md](AGENTS.md) for installation.

| Profile | Context limit, including output | Drafting | Recommended use |
| --- | ---: | --- | --- |
| [256k](profiles/256k.json) | 262,144 tokens | DFlash2, up to 6 tokens | Chat, coding and document analysis |
| [512k](profiles/512k.json) | 524,288 tokens | MTP, up to 2 tokens | Tasks where the prompt and answer together exceed 256K |

Both profiles process prompts in chunks of 8,192 tokens. The engine groups tokens by expert for GPU processing and fuses gate operations in recurrent layers. As the context grows, the INT8 KV cache can use some of the VRAM allocated to expert weights. The 256K profile starts with all 10,240 experts on the GPU. The main model verifies tokens proposed by the draft model.

## Installation

### Prerequisites

- Linux x86-64 and a single Radeon RX 7900 XTX with 24 GiB of VRAM, mapped to HIP device 0.
- ROCm 7.2.0 development tools including hipBLAS, rocBLAS and hipBLASLt.
- Python 3.11–3.13 with venv, CMake, a C++20 compiler, Bash, Git, curl, GNU tar and coreutils.
- At least 50 GiB of free disk space is recommended for a fresh install. The test system had 88 GiB of RAM. At launch, the server checks for at least 62 GiB of available RAM and less than 1 GiB of VRAM already in use.

### 1. Prepare the model and engine

Review the [weight files and terms](weights/README.md) and the [256K draft model](weights/draft.md). A fresh 256K install downloads about 35.5 GiB of model files plus build dependencies. Clone with an account that has read access. If you have the source archive, extract it and run only the last command from the extracted directory.

```bash
git clone https://github.com/loki-101-11/strata-fork.git
cd strata-fork
bash setup.sh 256k
```

The installer creates a virtual environment and build directory inside the repository, applies the patches to a [pinned Strata revision](https://github.com/saatvik-viniak/Strata/tree/ac85058cad203cbd5aa2ea726fe2156a162eb0ef), compiles the engine and converts the weights. It verifies file hashes and server arguments, then exits. For manual builds, see the [256K guide](engine/n904.md) or the [512K guide](BUILD.md).

### 2. Start the server

Confirm that HIP device 0 is the intended card and that it is idle. Press Ctrl+C in this terminal to stop the server.

```bash
.venv/bin/python launcher.py serve --profile 256k
```

### 3. Check chat access

Open a second terminal in the same repository. The smoke test checks the model ID and expects the answer `5`.

```bash
.venv/bin/python launcher.py smoke --profile 256k
```

| Client setting | Value |
| --- | --- |
| Base URL | `http://127.0.0.1:18150/v1` |
| API key | The server generates `.local/api.key` on first launch. Keep its contents private. |
| Model ID | `qwen4-35b-a3b-q4-strata-256k` or `qwen4-35b-a3b-q4-strata-512k` |
| Endpoints | `GET /v1/models` and `POST /v1/chat/completions` |
| Defaults | Temperature 0.7, top-p 0.8, top-k 20, min-p 0, presence penalty 1.5, reasoning off |

For 512K, replace `256k` with `512k` in all three steps. Installing both profiles reuses the base weights and converted assets. Stop the current server before starting the other profile.

The server listens on loopback only. To connect from another device, use the [authenticated HTTPS gateway](gateway/README.md). See also [operations and troubleshooting](docs/OPERATIONS.md) and [five separate Flash-Next reference profiles](profiles/flash-next/README.md).

## Performance and test conditions

The test system used a Ryzen 7 8845HS, 88 GiB of RAM, one Radeon RX 7900 XTX with 24 GiB of VRAM, ROCm 7.2.0 and a Strata 0.1.73-based HIP engine. It handled one request at a time with **zero reused input tokens** in every row below. Each column reports its own median. Timings exclude model loading.

| Profile and interface | Input → output tokens | Runs | Prefill (tok/s) | Decode (tok/s) | First token | Total time |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 256K native | 32,768 → 512 | 21 | 8,528.89 | 226.75 | 3.852 s | 6.102 s |
| 256K native, independent repeat | 32,768 → 512 | 14 | 8,497.27 | 226.09 | 3.866 s | 6.122 s |
| 256K native, long input | 261,120 → 512 | 1 | 5,981.50 | 154.07 | 43.682 s | 46.986 s |
| 512K chat API, retrieval | 523,529 → 25 | 1 | 3,750.32 | 77.47 | 139.843 s | 140.146 s |

- The 256K generation tests used temperature 1, top-p 0.95, top-k 20 and seed 1701. The two 32K series used the same synthetic input. Each engine launch included an 8,192-token warmup followed by seven measured requests. The first series used three launches and the repeat used two.
- The 512K retrieval test used temperature 0, top-k 1 and seed 42. Its single short answer, different sampling settings and API timing make direct comparison with the 256K generation tests unreliable.
- These measurements come from the benchmark engines. GPU instructions were checked against a source rebuild. Measure throughput separately on your own build.

[Per-request results and verification](measurements/README.md) · [Repeat the 32K benchmark](bench/README.md) · [License](LICENSE) · [Third-party notices](NOTICE.md)
