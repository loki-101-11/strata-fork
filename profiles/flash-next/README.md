# Qwen3.8 Flash-Next 네이티브 설정

이 폴더는 이미 Flash-Next 엔진과 모델을 준비한 사용자를 위한 설정 예시입니다. [기본 설치](../../README.md)에서 빌드하는 Qwen4용 `q4_lite` 엔진과 가중치는 이 설정에 호환되지 않습니다. 아래 엔진 바이너리, 모델 팩, 보조 파일은 별도로 준비해야 합니다.

모든 설정은 RX 7900 XTX에서 INT8 KV와 MTP 4토큰을 사용합니다. 문맥은 입력과 출력의 합산 한도입니다.

| 템플릿 | 본체와 문맥 | 엔진 및 주요 설정 | hipBLASLt |
|---|---|---|---|
| [rdna3-iq3-32k](rdna3-iq3-32k.json) | UD-IQ3_XXS 32K | RDNA3 최적화, 전문가 슬롯 4,096개, 대화 캐시 꺼짐 | 100200 |
| [rdna3-iq4-256k](rdna3-iq4-256k.json) | UD-IQ4_XS 256K | RDNA3 최적화, 대화 RAM 캐시 8 GiB·2슬롯 | 100200 |
| [swift-iq4-256k](swift-iq4-256k.json) | Swift 1.5 IQ4_XS 256K | 로컬 최적화, 스키마 처리용 실행 파일 필요 | 100201 |
| [swift-iq4-512k](swift-iq4-512k.json) | Swift 1.5 IQ4_XS 512K | 로컬 최적화, YaRN 2배 확장 | 100201 |
| [swift-iq4-official-256k](swift-iq4-official-256k.json) | Swift 1.5 IQ4_XS 256K | [공식 HIP 엔진 0.1.59](https://github.com/Niko1221/Strata/releases/tag/v0.2.13) | 100200 |

## 로컬 경로 채우기

저장소 루트에서 아래 예시의 경로를 실제 위치에 맞춰 실행하세요. `--profile`은 전문가 배치 파일, `--mtp`는 초안 모델 디렉터리입니다. 분할 GGUF는 모든 조각을 같은 폴더에 두고 첫 파일을 지정합니다.

```bash
python3 -B profiles/flash-next/resolve.py swift-iq4-512k \
  --pack ./assets/pack --mtp ./assets/mtp \
  --profile ./assets/expert-profile-fixed.bin \
  --gguf ./models/Swift-1.5-Qwen3.8-Flash-Next-IQ4_XS-00001-of-00003.gguf
```

- Swift는 첫 조각에서 PLE를 읽습니다. 로컬 256K만 `--worker`에 호환되는 스키마 처리 실행 파일을 추가합니다.
- RDNA3는 `--libs`에 엔진 전용 라이브러리 디렉터리를 지정합니다. IQ3은 `--ple`에 GGUF 네 번째 조각, `--embedding`에 별도 BF16 임베딩 GGUF를 지정합니다. IQ4는 `--ple`에 호환되는 별도 PLE GGUF가 필요합니다.
- [경로 변환기](resolve.py)가 파일과 폴더의 존재를 확인하고 gfx1100용 [100200](gfx1100-hipblaslt-100200.txt) 또는 [100201](gfx1100-hipblaslt-100201.txt) 표를 연결한 뒤 JSON을 표준 출력에 표시합니다. 로컬 절대경로가 포함되므로 출력은 공개하지 마세요.

도구는 추론을 실행하지 않습니다. 사용 전에 GPU와 hipBLASLt 버전, 메모리 여유, 모델과 엔진의 호환성을 확인하세요. `measured_executable_sha256`은 측정에 사용한 실행 파일의 해시입니다. `env`는 해당 엔진 프로세스에만 적용하고 `args`는 순서를 유지해 전달합니다. `sampling`이 있는 경우 요청 생성 시 적용합니다.
