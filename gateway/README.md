# LAN에서 Qwen4 API 사용하기

같은 PC에서만 쓴다면 [기본 서버](../README.md)만 실행하면 됩니다. 다른 기기에서 쓸 때는 이 Rust 게이트웨이가 HTTPS와 클라이언트 인증, 대기열을 맡습니다. 운영용 Strata Edge에서 한 모델을 중계하는 데 필요한 코드만 분리했습니다. 관리 화면, 자동 모델 전환, 기기별 레지스트리, 요청 로그는 포함하지 않습니다.

- 클라이언트에는 게이트웨이 전용 키를 발급합니다. 게이트웨이가 로컬 서버에 접속할 때만 별도의 서버 키를 사용합니다.
- 중계 대상은 로컬 서버의 127.0.0.1 포트 18150으로 고정합니다. 클라이언트가 요청에 넣은 헤더나 쿠키, 쿼리 문자열은 전달하지 않습니다.
- HTTPS로 모델 목록을 조회하거나 일반·스트리밍 채팅을 보낼 수 있습니다. 생성은 한 번에 1건, 대기는 최대 8건입니다. 대기열이 차면 HTTP 429를 반환합니다. 스트림이 끝나거나 클라이언트가 끊어지면 대기열에서 다음 요청을 꺼냅니다.

## 1. 빌드와 테스트

Linux에서 Rust 1.89 이상과 OpenSSL 3을 준비합니다. 저장소 루트에서 실행하세요. 첫 빌드 시 Cargo에서 의존성을 내려받습니다. 테스트는 임시 루프백 모의 서버를 사용합니다.

~~~bash
cargo test --locked --manifest-path gateway/Cargo.toml
cargo build --locked --release --manifest-path gateway/Cargo.toml
~~~

## 2. 로컬 전용 설정 만들기

먼저 기본 서버를 포트 18150에서 실행해 두세요. 아래 예시는 로컬 서버가 생성한 .local/api.key 파일을 사용합니다. 서버를 다른 키 파일로 시작했다면 .local/edge/config.json의 upstream_key_file을 변경하세요. 상대경로의 기준은 설정 파일이 있는 폴더입니다. 키 파일은 현재 사용자 소유의 일반 파일로 두고 권한은 0600으로 설정합니다. 서버 키는 영문, 숫자, 밑줄, 하이픈으로 구성한 한 줄 32~128자입니다. 클라이언트 키에는 아래 명령이 생성하는 64자리 16진수 값을 사용합니다.

다음 초기화 명령은 처음 한 번만 실행합니다. .local/edge가 존재하면 멈춥니다.

~~~bash
(
  set -eu
  umask 077
  test -f .local/api.key
  mkdir .local/edge
  cp gateway/config.example.json .local/edge/config.json
  cd .local/edge
  openssl rand -hex 32 >client.key
  openssl req -new -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 \
    -nodes -days 30 -subj /CN=strata-edge -addext subjectAltName=IP:127.0.0.1 \
    -keyout server.key -out server.crt
)
~~~

서버 설정과 인증서, 키를 검사한 뒤 게이트웨이를 시작합니다. 검사 명령은 포트를 열거나 모델을 불러오지 않습니다.

~~~bash
gateway/target/release/strata-edge --config .local/edge/config.json --check
gateway/target/release/strata-edge --config .local/edge/config.json
~~~

다른 터미널에서 저장소 루트로 이동해 다음 명령으로 모델 ID를 확인합니다. 클라이언트가 키 파일을 직접 읽으므로 터미널에 키가 표시되지 않습니다.

~~~bash
python3 - <<'PY'
from pathlib import Path
import json, ssl, urllib.request
edge = Path(".local/edge")
config = json.loads((edge / "config.json").read_text())
ctx = ssl.create_default_context(cafile=str(edge / config["tls"]["chain"]))
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=ctx))
url = f"https://{config['host']}:{config['port']}/v1/models"
key = (edge / config["api_key_file"]).read_text().strip()
request = urllib.request.Request(url)
request.add_unredirected_header("Authorization", "Bearer " + key)
with opener.open(request, timeout=15) as response:
    print([m["id"] for m in json.load(response)["data"]])
PY
~~~

## 3. 사설망 기기 연결

1. 게이트웨이를 Ctrl+C로 종료합니다. 기본 서버는 루프백 주소에 계속 둡니다.
2. .local/edge/config.json에서 host에 서버의 사설 IPv4 주소를 넣습니다. allowed_networks에는 서버와 허용할 기기 주소만 포함하는 CIDR 목록을 넣습니다. 주소를 각각 /32로 지정할 수 있습니다. 전체 인터페이스 바인딩과 공인 주소는 거부합니다.
3. 해당 IP가 인증서의 subjectAltName에 들어 있는 인증서와 개인 키를 준비합니다. 위 인증서 생성 명령의 IP를 교체하고 새 파일명으로 발급한 뒤 tls.chain과 tls.private_key를 새 이름으로 바꿉니다. 직접 서명한 시험용 인증서는 30일 뒤 만료됩니다.
4. 설정을 다시 검사하고 게이트웨이를 시작합니다. 신뢰하는 기기에만 공개 인증서와 client.key를 안전하게 전달합니다. 서버 개인 키와 로컬 서버의 API 키는 서버에 보관합니다.
5. 클라이언트에서 공개 인증서를 신뢰하도록 설정하고 Base URL에 `https://<서버 IP>:18110/v1`, API 키에 client.key의 값, 모델에 목록에서 확인한 ID를 지정합니다. 인증서 검사를 끄지 마세요. 클라이언트들이 한 키를 공유하므로 접근 권한을 회수하려면 키를 교체하고 게이트웨이를 다시 실행하세요.

HTTP 401이면 두 지점의 키를 각각 확인하세요. HTTP 503이면 먼저 기본 서버가 포트 18150에 떠 있는지 확인합니다. HTTPS 인증서 오류가 발생하면 접속 IP와 인증서의 주소 및 유효기간을 대조하세요. 설정과 키는 저장소에 커밋하지 마세요.
