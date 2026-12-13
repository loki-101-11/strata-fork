"""Launch one pinned Qwen4 profile, or verify the installation without using the GPU."""
import argparse
import fcntl
import hashlib
import importlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import tempfile
import http.client

ROOT = Path(__file__).resolve().parent
LOCAL = ROOT / ".local"
MODEL = "Qwen4-35B-A3B-Q4_K_M.gguf"
SERVER = "8a9cb4f7f34c3dc83db6980762c87c9a4723e8b0a1214b711cf6ffd73cf10a9f"
TABLE = "aee993e678a75ae5ff4550b76d8d6cd3fd809ff5ed8bd746d7a0475d01fba7b3"
DRAFT = {
    "draft/flash4.pack": "1996046c2443feb8b1bb968d5592d0b3f68506b0adb44d935edeff815ed68beb",
    "draft/enko.bin": "36a6adc82f1151a6ebcd7eaf63f9e2b2ca73b0a41743fb37929a3646c894e202",
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def verify(path, expected):
    with path.open("rb") as f:
        require(hashlib.file_digest(f, "sha256").hexdigest() == expected, f"SHA-256 mismatch: {path.name}")


def profile(name):
    data = json.loads((ROOT / "profiles" / (name + ".json")).read_text())
    args = data["args"]
    total = {"256k": 262144, "512k": 524288}[name]
    expected = {"--max-context": str(total + 8), "--kv": "int8", "--prefill": "8192",
                "--spec": "6" if name == "256k" else "2"}
    require(data["context"] == total and data["model_name"] == "qwen4-35b-a3b-q4-strata-" + name
            and all(args.count(k) == 1 and args[args.index(k)+1] == v for k, v in expected.items())
            and ("--draft-model" in args) == (name == "256k")
            and data["drafting"] == ("dflash2" if name == "256k" else "mtp"), "Profile mismatch")
    return data


def check_build(build, name):
    label, checksum = (build / "strata.profile").read_text().split()
    require(label == name, "Choose the matching build for this profile")
    require(os.access(build / "strata", os.X_OK), "Engine is not executable")
    verify(build / "strata", checksum)
    verify(build / "upstream/terminal/serve/server.py", SERVER)


def configure(args, directory):
    build = (args.build or ROOT / ("build-" + args.profile)).resolve()
    data = profile(args.profile)
    check_build(build, args.profile)
    assets = args.assets.resolve()
    gguf = args.models.absolute() / MODEL
    weights = json.loads((ROOT / "evidence/public-weights.json").read_text())["files"][MODEL]
    require(gguf.stat().st_size == int(weights["bytes"]), "Wrong Q4_K_M GGUF size")
    if args.action == "check":
        verify(gguf, weights["sha256"])
    digests = json.loads((ROOT / "weights/runtime-sha256.json").read_text())
    if args.profile == "256k":
        digests.update(DRAFT)
    for filename, checksum in digests.items():
        verify(assets / filename, checksum)
    table = ROOT / "profiles/table-upmix.txt"
    verify(table, TABLE)
    files = dict(pack=assets/"pack", mtp=assets/"mtp", profile=assets/"expert-profile.bin",
                 gguf=gguf, draft=assets/"draft/flash4.pack", vocab=assets/"draft/enko.bin")
    private = {"XDG_CACHE_HOME": "cache", "XDG_CONFIG_HOME": "config", "XDG_DATA_HOME": "data",
               "XDG_STATE_HOME": "state", "MIOPEN_USER_DB_PATH": "miopen", "AMD_COMGR_CACHE_DIR": "comgr"}
    env = dict(data["env"], STRATA_HIPBLASLT_TUNING=str(table), STRATA_SETTINGS_FILE=str(directory/"settings.json"),
               PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1")
    for key, folder in private.items():
        (directory / folder).mkdir(mode=0o700)
        env[key] = str(directory / folder)
    (directory / "settings.json").write_text("{}\n")
    return dict(model_name=data["model_name"], sampling=data["sampling"], drafting=data["drafting"],
                exe=str(build/"strata"), cwd=str(directory), upstream=str(build/"upstream/terminal"),
                args=[s.format_map(files) for s in data["args"]], env=env,
                tokenizer=str(assets/"pack/tokenizer"), log=str(directory/"engine.log"),
                host="127.0.0.1", parallel=1, backend="hip", arch="qwen4exp", qwen4_35b_verified_profile=True,
                lazy_load=False, idle_unload_s=0, open_browser=False, aliases=[], reasoning_effort="none")


def read_key(path, create=False):
    if create and not path.exists():
        with open(path, "x", encoding="ascii", opener=lambda p, f: os.open(p, f, 0o600)) as f:
            f.write(secrets.token_hex(32) + "\n")
    with open(path, "r", encoding="ascii", opener=lambda p, f: os.open(p, f | os.O_NOFOLLOW | os.O_NONBLOCK)) as f:
        info = os.fstat(f.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.getuid() and not info.st_mode & 0o077,
                "Use an owner-only regular key file (chmod 600)")
        key = f.read(1024).strip()
        require(not f.read(1) and re.fullmatch(r"[a-zA-Z0-9_-]{32,128}", key), "Invalid API key file")
    return key


def admit_gpu():
    mem = Path("/proc/meminfo").read_text()
    available = int(re.search(r"^MemAvailable:\s+(\d+)", mem, re.M)[1]) / 2**20
    require(available >= 62, f"Need 62 GiB available RAM, found {available:.1f} GiB")
    cards = []
    for total in Path("/sys/class/drm").glob("card[0-9]*/device/mem_info_vram_total"):
        if int(total.read_text()) >= 23 * 2**30:
            cards.append(total.parent)
    require(len(cards) == 1, "Expected a single large Radeon device. Check the GPU and device 0 mapping")
    used = int((cards[0] / "mem_info_vram_used").read_text())
    require(used < 2**30, "GPU already has at least 1 GiB in use. Check your workloads before launching")


def load_server(cfg):
    sys.path.insert(0, cfg["upstream"])
    server = importlib.import_module("serve.server")
    require(Path(server.__file__).resolve() == Path(cfg["upstream"])/"serve/server.py"
            and server.CTX_SLACK == 8 and server.engine_args(cfg) == cfg["args"], "Unexpected Strata API")
    return server


def restrict_api(server):
    original = server.make_handler
    def handler(service):
        class API(original(service)):
            def allowed(self, path):
                return (self.path.split("?", 1)[0] == path and "Origin" not in self.headers
                        and not any(k.lower().startswith("sec-fetch-") for k in self.headers))

            def do_GET(self):
                if self.allowed("/v1/models"):
                    return super().do_GET()
                self.send_error(404)

            def do_POST(self):
                if self.allowed("/v1/chat/completions"):
                    return super().do_POST()
                self.send_error(404)
        return API
    server.make_handler = handler


def serve(server, cfg, key, port):
    restrict_api(server)
    config = Path(cfg["cwd"]) / "runtime.json"
    config.write_text(json.dumps(dict(cfg, api_key=key)))
    return server.main(["--engine", "strata", "--config", str(config), "--offline", "--strict-model",
                        "--host", "127.0.0.1", "--port", str(port)])


def smoke(args):
    model = profile(args.profile)["model_name"]
    key = read_key(args.key_file)
    def request(endpoint, payload=None):
        conn = http.client.HTTPConnection("127.0.0.1", args.port, timeout=240)
        try:
            conn.request("POST" if payload else "GET", "/v1/" + endpoint,
                         body=json.dumps(payload).encode() if payload else None,
                         headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
            response = conn.getresponse()
            require(response.status == 200, f"{endpoint} returned HTTP {response.status}")
            return json.load(response)
        finally:
            conn.close()
    require(model in [x["id"] for x in request("models")["data"]], "Expected profile is not served")
    body = request("chat/completions", {"model": model, "messages": [{"role": "user", "content": args.prompt or "2 + 3은 얼마인가요? 숫자만 답하세요."}],
                                       "max_tokens": 128, "temperature": 0, "stream": False})
    content = body["choices"][0]["message"]["content"]
    require(isinstance(content, str) and content.strip(), "No answer returned")
    print(content)
    if args.prompt is None:
        require(content.strip() == "5", "Expected exactly 5 for the smoke prompt")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "serve", "smoke", "bench"))
    parser.add_argument("--profile", choices=("256k", "512k"), default="256k")
    parser.add_argument("--build", type=Path)
    parser.add_argument("--models", type=Path, default=ROOT/"models")
    parser.add_argument("--assets", type=Path, default=ROOT/"assets")
    parser.add_argument("--key-file", type=Path, default=LOCAL/"api.key")
    parser.add_argument("--port", type=int, default=18150)
    parser.add_argument("--prompt")
    args = parser.parse_args()
    require(1024 <= args.port <= 65535, "Choose a port between 1024 and 65535")
    os.umask(0o077)
    if args.action == "smoke":
        return smoke(args)
    if args.action == "bench":
        require(args.profile == "256k", "The native benchmark is for 256k")
    LOCAL.mkdir(mode=0o700, exist_ok=True)
    require(not LOCAL.is_symlink() and LOCAL.stat().st_uid == os.getuid()
            and not LOCAL.stat().st_mode & 0o077, "Use a private .local directory (chmod 700)")
    with (LOCAL / "gpu.lock").open("a") as lock, tempfile.TemporaryDirectory(dir=LOCAL) as temp:
        if args.action != "check":
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            admit_gpu()
        cfg = configure(args, Path(temp))
        for name in list(os.environ):
            if name.startswith(("STRATA_", "Q4LAB_", "HIP_VISIBLE", "ROCR_VISIBLE", "CUDA_VISIBLE")):
                del os.environ[name]
        os.environ.update(cfg["env"])
        if args.action == "bench":
            from bench.run import benchmark
            benchmark([cfg["exe"], "--serve", *cfg["args"]], dict(os.environ), cfg["cwd"])
            return
        server = load_server(cfg)
        if args.action == "check":
            print("Verified model, assets, build and server arguments. No GPU inference performed.")
            return
        return serve(server, cfg, read_key(args.key_file, create=True), args.port)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, ImportError) as exc:
        sys.exit(f"Strata: {exc}")
