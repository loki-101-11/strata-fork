# Strata 설치 · Installation

## 사전 조건 · Prerequisites

- Linux x86-64, Radeon RX 7900 XTX 24 GiB (HIP device 0)
- ROCm 7.2.0 HIP SDK, hipBLAS, rocBLAS, hipBLASLt
- Python 3.11–3.13, venv, CMake, C++20, Bash, Git, curl, GNU tar, GNU coreutils
- 권장 디스크 여유 공간 50 GiB 이상 · Recommended free disk space of at least 50 GiB

저장소 루트에서 설치 도구와 배포 파일을 확인합니다.

Check the tools and distribution files from the repository root.

```bash
python3 --version
python3 -m venv --help >/dev/null
cmake --version
git --version
df -h .
sha256sum --quiet -c SHA256SUMS
```

## 설치 · Install

기본 프로필은 `256k`입니다. 512K 설치 시 아래 명령의 `256k`를 `512k`로 바꿉니다. ROCm 경로가 다르면 `ROCM_PATH`를 수정합니다.

The default profile is `256k`. For 512K, substitute `512k` in the commands below. Set `ROCM_PATH` to the local ROCm installation directory.

```bash
ROCM_PATH=/opt/rocm BUILD_JOBS=4 bash setup.sh 256k
```

설치 스크립트는 `.venv`와 프로필별 빌드 폴더를 만들고 [모델 파일](weights/README.md)을 내려받아 변환합니다. 256K에는 [DFlash2](weights/draft.md)도 필요합니다.

The installer creates `.venv` and a profile-specific build directory, then downloads and converts the [model files](weights/README.md). It also prepares [DFlash2](weights/draft.md) for 256K.

## 설치 확인 · Verify the installation

설치 마지막에 아래 검사가 자동으로 실행됩니다. 기존 설치를 다시 확인할 때만 별도로 실행합니다.

Setup runs this check automatically. Run it separately to verify an existing installation.

```bash
.venv/bin/python launcher.py check --profile 256k
```

검사는 모델·변환 파일·실행 파일의 해시와 서버 인수를 확인합니다. 서버를 시작하거나 GPU 추론을 실행하지 않습니다.

The check verifies the model, converted assets, executable hashes and server arguments without starting the server or running GPU inference.
