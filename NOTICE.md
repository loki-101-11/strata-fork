# Attribution and scope

This distribution includes the MIT-licensed Qwen4 RX 7900 XTX code, documentation and synthetic benchmark materials. [Project license](LICENSE)

| Component | Origin and notice |
|---|---|
| Strata engine, Qwen4 support and derived portions of the patch or conversion tools | Niko1221 and the Strata contributors, including saatvik-viniak's Qwen4 changes. [Pinned source](https://github.com/saatvik-viniak/Strata/tree/ac85058cad203cbd5aa2ea726fe2156a162eb0ef) · [Strata MIT notice](engine/LICENSE.Strata) |
| Dot products, quantization code and block definitions credited in the expert kernels | ggml and llama.cpp contributors. [Pinned ggml source](https://github.com/ggml-org/ggml/tree/3cf03257f219afbe7334045ff7c6a06ac68c627d) · [ggml MIT notice](engine/LICENSE.ggml) |
| Qwen4-35B-A3B and quantized model files obtained separately | Model by Qwen, GGUFs by ggml-org. Use their exact revisions and accompanying licenses. [Model card and license](https://huggingface.co/Qwen/Qwen4-35B-A3B/tree/c06f0c19d9411aba77f8d5948f69ae825c7161cb) · [Pinned GGUF mirror](https://huggingface.co/loom-fun/Qwen4-35B-A3B-GGUF/tree/900d704785a9c33062361bf7d773655f99d30fe6) |
| DFlash2 draft model, downloaded separately for 256K | [RadixArk model and terms](https://huggingface.co/RadixArk/Qwen4-35B-A3B-Dflash2/tree/cb9d9b21871526620506c9a6fb4d3f5ffff1bdc7) |

The build uses the pinned upstream source archive downloaded in the build guide. Its bundled libraries retain their own notices. The source patch keeps the original code comments and attributions. See the build guide for the upstream dependency locations. [Build and attribution details](BUILD.md)
