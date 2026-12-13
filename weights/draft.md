# Qwen4 256K용 DFlash2 준비

256K 프로필은 본체와 함께 [RadixArk의 초안 모델](https://huggingface.co/RadixArk/Qwen4-35B-A3B-Dflash2/tree/cb9d9b21871526620506c9a6fb4d3f5ffff1bdc7)을 사용합니다. 512K MTP2만 사용할 경우 이 단계를 건너뜁니다.

저장소 루트에서 [본체 준비](README.md)를 마친 뒤 같은 가상 환경에서 실행합니다. 아래 명령은 [256K 빌드](../engine/n904.md)의 소스 디렉터리와 본체 출력 디렉터리 assets를 사용합니다. 모델 파일 약 754 MiB와 변환 결과 약 213 MiB를 합쳐 1 GiB 이상의 여유 공간을 확보하세요.

~~~bash
hf download RadixArk/Qwen4-35B-A3B-Dflash2 model.safetensors config.json \
  --revision cb9d9b21871526620506c9a6fb4d3f5ffff1bdc7 --local-dir models/dflash2
python3 -B weights/draft.py --strata build-256k/upstream \
  --models models/dflash2 --assets assets
~~~

[변환기](draft.py)는 CPU에서 원본 두 파일과 Strata 도구, 어휘 파일의 SHA-256을 대조합니다. 모델을 내려받은 뒤에는 네트워크 연결이 필요 없습니다. 출력 두 파일이 모두 일치할 때만 결과 디렉터리를 생성합니다. 같은 명령을 다시 실행하면 기존 결과의 해시만 확인합니다.

| 생성 파일 | 역할 | SHA-256 |
|---|---|---|
| assets/draft/flash4.pack | 초안 모델과 후보 선택기를 Q4_0으로 변환한 DF2P 팩 | 1996046c2443feb8b1bb968d5592d0b3f68506b0adb44d935edeff815ed68beb |
| assets/draft/enko.bin | 영문 기본 목록에 한글과 UTF-8 조각을 추가한 47,972개 초안 토큰 ID | 36a6adc82f1151a6ebcd7eaf63f9e2b2ca73b0a41743fb37929a3646c894e202 |

어휘를 제한하는 범위는 초안 생성 단계입니다. 본체는 전체 어휘로 검증합니다. 해시 불일치가 표시되면 고정 리비전과 입력 경로를 확인하세요. 기존 결과에 오류가 있으면 해당 디렉터리를 다른 이름으로 옮긴 뒤 재실행하세요.
