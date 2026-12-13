# 모델 파일과 변환

두 프로필은 같은 GGUF 본체와 MTP 파일을 사용합니다. 256K는 [별도 초안 모델](draft.md)도 필요합니다. 모델은 배포에 포함하지 않습니다. [본체 라이선스](https://huggingface.co/Qwen/Qwen4-35B-A3B/tree/c06f0c19d9411aba77f8d5948f69ae825c7161cb)와 각 배포처의 조건을 확인하세요.

## 파일 선택

[고정 미러](https://huggingface.co/loom-fun/Qwen4-35B-A3B-GGUF/tree/900d704785a9c33062361bf7d773655f99d30fe6)에서 ggml-org 리비전 `139730111990ae9f6dee8c4660d15a3b7a127c95`와 SHA-256이 같은 파일을 받습니다. Q4_K_M이라는 이름이 같아도 분할 개수나 구조가 다르면 사용할 수 없습니다. [파일명·크기·해시](../evidence/public-weights.json)를 확인하세요.

- 본체와 MTP는 합계 34.74 GiB입니다. 변환에는 별도 공간 약 1.45 GiB가 필요합니다. 256K 초안 모델과 변환에는 약 1 GiB를 더 확보하세요.
- 이미 검증된 파일이 있으면 다운로드를 생략하고 `--models`에 해당 디렉터리를 지정하세요. 엔진은 실행 중에도 본체를 읽습니다.
- [기본 설치](../README.md)의 가상 환경과 빌드를 준비한 후 저장소 루트에서 실행하세요. 512K만 빌드했다면 아래 `build-256k/upstream`을 `build-512k/upstream`으로 바꾸세요.

```bash
hf download loom-fun/Qwen4-35B-A3B-GGUF \
  Qwen4-35B-A3B-Q4_K_M.gguf mtp-Qwen4-35B-A3B-Q4_K_M.gguf \
  --revision 900d704785a9c33062361bf7d773655f99d30fe6 --local-dir models
python3 -B weights/prepare.py --strata build-256k/upstream --models models --out assets
```

`prepare.py`는 GGUF 두 파일의 해시를 검사하고 CPU에서 원본 텐서의 위치를 계산합니다. 일부 밀집 가중치를 변환하고 MTP 팩과 40층 × 256개 전문가 배치 파일을 만듭니다. [런타임 파일 14개](runtime-sha256.json) 모두 기준 SHA-256과 일치해야 새 출력 폴더가 생성됩니다. 기존 폴더는 덮어쓰지 않습니다.

`launcher.py check`는 본체 전체와 해당 프로필의 변환 결과, 엔진 해시, 서버 인수를 확인합니다. `serve`와 `bench`는 기동 시 본체의 크기와 변환 파일·엔진 해시를 확인합니다. 본체를 바꾼 경우 반드시 다시 `check`를 실행하세요.
