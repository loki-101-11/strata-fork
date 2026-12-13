# 에이전트용 Strata 설치

이 저장소는 Linux x86-64, 단일 gfx1100 장치용이다. 기본 프로필은 256k다. 512k를 요청받은 경우 아래 명령에서 프로필을 일관되게 바꾼다. 설치와 검증에 기존 서비스 설정, SSH 키, 시스템 단위 변경은 필요하지 않다.

## 1. 사전 확인

저장소 루트에서 확인한다. 가중치와 GPU는 오프라인 검사에 필요 없다.

```bash
python3 --version
cmake --version
git --version
df -h .
grep -E 'MemTotal|MemAvailable' /proc/meminfo
sha256sum --quiet -c SHA256SUMS
python3 -B -m unittest discover -s tests -v
python3 -B -m unittest -v bench.test_run
python3 -B measurements/verify.py
```

- Python 3.11~3.13, venv, curl, tar, GNU coreutils, C++20, ROCm 7.2.0 HIP SDK와 hipBLAS, rocBLAS, hipBLASLt가 필요하다. 새 설치라면 50 GiB 이상 여유를 권장한다. 모델 라이선스와 [다운로드 범위](weights/README.md)를 확인한다.
- 장치 0이 RX 7900 XTX인지 `rocminfo` 및 `amd-smi` 등으로 확인한다. 다른 계산 작업, 기존 모델, 대기 중인 작업과 포트 충돌을 확인한다. 사용 중이면 해당 작업을 유지하고 설치와 오프라인 검증까지만 진행한다.
- 다른 설치의 API 키, 설정, 실행 중인 셸과 세션을 재사용하거나 교체하지 않는다. 작업 디렉터리와 `.local`은 다른 사용자가 쓰지 못하게 한다.

## 2. 설치

```bash
ROCM_PATH=/opt/rocm BUILD_JOBS=4 bash setup.sh 256k
```

이 명령은 설치 마지막에 `.venv/bin/python launcher.py check --profile 256k`를 수행한다. 사용자 요청이 설치 준비에 한정되면 여기까지 진행한다. 해시 오류는 파일명과 리비전을 확인하고 원인을 먼저 해결한다. 중단된 빌드는 기존 폴더를 보존하고 새 디렉터리에서 재시도한다. 직접 준비한 파일의 경로는 [운영 안내](docs/OPERATIONS.md)를 따른다.

## 3. 실행과 검증

가용 RAM 62 GiB 이상, GPU 사용 메모리 1 GiB 미만, 단일 대상 GPU가 유휴 상태일 때 실행한다. 실행기는 HIP와 ROCR 장치 번호 0을 사용한다. 장치 매핑이 다르거나 알 수 없으면 로드하지 않는다.

```bash
.venv/bin/python launcher.py serve --profile 256k
```

서버가 준비되면 별도 터미널에서 아래 두 명령을 실행한다. 기본 포트 기준 첫 검사는 401, 두 번째 검사는 모델 목록과 인증 채팅을 확인하고 5를 출력해야 한다.

```bash
test "$(curl -s -o /dev/null -w '%{http_code}' --noproxy '*' http://127.0.0.1:18150/v1/models)" = 401
.venv/bin/python launcher.py smoke --profile 256k
```

- 요청한 경우에만 [LAN 게이트웨이](gateway/README.md)를 설정한다. 키와 개인 인증서, 환경변수 전체, 모델 경로가 포함된 로그는 노출하지 않는다.
- 서버를 유지할지 사용자의 의도를 따른다. 검사용으로만 시작했다면 직접 만든 서버에만 Ctrl+C를 보내고 포트와 GPU 반환을 확인한다.
- [벤치마크](bench/README.md)는 별도의 GPU 작업이다. 실행 요청이 있을 때만 서버와 겹치지 않게 수행한다. 준비, 빌드, 모델 해시, 실제 답변, 새로 측정한 속도, 미확인 범위를 구분해 보고한다.
