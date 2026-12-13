"""One fresh 256K engine, one warmup, seven uncached 32K trials."""

import asyncio
import contextlib
import gzip
import hashlib
import json
import math
from pathlib import Path
from statistics import median
from time import monotonic_ns

HERE = Path(__file__).resolve().parent
WARM_SHA = "197743da22acb9ced64bbd3fa32e51be19a41a42a10fc53b28680ff10fc34655"
PROMPT_SHA = "98eaaeb003f53d91fceb173f1b675faf8645c319fe86e7b8f5905af46a0a9b6d"
OUTPUT_SHA = "f8b798d283bcff62328817831e44b4be2758ea6a55a4e7ceb78fe3e928c2dcbc"
DISPLACE = [1029, 9070, 2995, 1390]
GREEDY = {"temperature": 0.0, "top_k": 1, "seed": 42}
SAMPLE = {
    "temperature": 1.0, "top_k": 20, "top_p": 0.95, "min_p": 0.0,
    "penalty_repeat": 1.0, "penalty_freq": 0.0, "penalty_present": 0.0,
    "penalty_last_n": 0, "seed": 1701,
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(ids):
    return hashlib.sha256(json.dumps(ids, separators=(",", ":")).encode()).hexdigest()


def fixture(name, size, expected):
    with gzip.open(HERE / (name + ".json.gz"), "rb") as source:
        ids = json.loads(source.read(256 * 1024))
    require(len(ids) == size and digest(ids) == expected, f"{name} fixture mismatch")
    return ids


def packet(ids, budget, params):
    options = " ".join(f"{k}={v}" for k, v in params.items())
    return (f"GEN {budget} {options} ckpt=0 " + ",".join(map(str, ids)) + "\n").encode()


def fields(words):
    return dict(word.split("=", 1) for word in words if "=" in word)


async def line(proc):
    raw = await proc.stdout.readline()
    if not raw:
        raise RuntimeError("Native engine closed its output unexpectedly")
    words = raw.decode().split()
    if not words or words[0].startswith("ERR"):
        raise RuntimeError("Native engine protocol error")
    return words


async def ready(proc):
    info = {}
    while True:
        parts = await line(proc)
        if parts[0] == "INFO":
            info.update(fields(parts[1:]))
        if parts[0] == "READY":
            require(parts[1:2] == ["262152"], "Expected 256K plus eight working positions")
            break
    expected = {"kv": "int8", "expert_slots": "10240", "experts": "10240",
                "spec": "6", "prefill_cap": "8192"}
    for key, value in expected.items():
        require(info.get(key) == value, f"Startup mismatch for {key}")


async def request(proc, ids, budget, params, *, timed=False):
    payload = packet(ids, budget, params)
    output, resumes = [], []
    first = None
    start = monotonic_ns()
    proc.stdin.write(payload)
    await proc.stdin.drain()
    while True:
        words = await line(proc)
        now = monotonic_ns()
        if words[0] == "T":
            if first is None:
                first = (now - start) / 1e9
            output.append(int(words[1]))
            require(len(output) <= budget, "Too many output tokens")
        elif words[0] == "RESUME":
            resumes.append(int(words[1]))
        elif words[0] == "REUSED":
            require(words[1:] == ["0"], "Cached prefix detected")
        elif words[0] == "DONE":
            break

    require(len(words) >= 9, "Truncated DONE event")
    count, received = map(int, words[1:3])
    prefill, generation = map(float, words[3:5])
    accepted, offered, reused = map(int, words[6:9])
    require(received == len(ids) and count == len(output), "Inconsistent token counts")
    require(resumes == [0] and reused == 0, "Expected a fresh prompt")
    require(words[5] in {"stop", "length", "eos"}, "Unexpected stop reason")
    if not timed:
        return
    require(count == budget and words[5] == "length", "Incomplete 512-token generation")
    require(all(math.isfinite(t) and t > 0 for t in (prefill, generation)), "Invalid timing")
    require(0 <= accepted <= offered, "Invalid draft counts")
    detail = fields(words[9:])
    require(detail.get("chunk") == "8192" and detail.get("experts_streamed") == "0",
            "Unexpected prefill chunk or expert streaming")
    return {
        "input_tokens": received, "output_tokens": count, "reused_tokens": reused,
        "prefill_ms": prefill, "generation_ms": generation,
        "prefill_tok_s": received * 1000 / prefill,
        "generation_tok_s": count * 1000 / generation,
        "first_token_s": first, "request_s": (now - start) / 1e9,
        "draft_accepted": accepted, "draft_offered": offered,
        "output_matches_reference": digest(output) == OUTPUT_SHA,
    }


async def run(argv, env, cwd):
    warm = fixture("warmup", 8192, WARM_SHA)
    prompt = fixture("prompt", 32768, PROMPT_SHA)
    rows = []
    proc = await asyncio.create_subprocess_exec(
        *argv, env=env, cwd=cwd, stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, limit=1024 * 1024,
    )
    try:
        async with asyncio.timeout(300):
            await ready(proc)
            await request(proc, warm, 96, GREEDY)
        for _ in range(7):
            async with asyncio.timeout(300):
                await request(proc, DISPLACE, 1, GREEDY)
                rows.append(await request(proc, prompt, 512, SAMPLE, timed=True))
        async with asyncio.timeout(30):
            await proc.communicate(b"QUIT\n")
        require(proc.returncode == 0, "Engine exited with an error")
    finally:
        if proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()

    keys = ("prefill_tok_s", "generation_tok_s", "first_token_s", "request_s")
    return {
        "profile": "256k", "launches": 1, "sampling": SAMPLE, "trials": rows,
        "matching_outputs": sum(row["output_matches_reference"] for row in rows),
        "median": {key: median(row[key] for row in rows) for key in keys},
    }


def benchmark(argv, env, cwd):
    """Run synchronously from the launcher and emit one JSON object."""
    print(json.dumps(asyncio.run(run(argv, env, cwd)), indent=2, allow_nan=False))
