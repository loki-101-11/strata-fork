"""Offline tests. The only spawned executable is this Python interpreter."""

import asyncio
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import unittest

from bench import run

ROOT = Path(__file__).resolve().parents[1]
INFO = "INFO kv=int8 experts=10240 expert_slots=10240 spec=6 prefill_cap=8192"


def fake_engine():
    """Check the exact packet sequence, then emit deliberately synthetic tokens."""
    print(INFO)
    print("READY 262152 stop hold holdb", flush=True)
    steps = [(8192, run.WARM_SHA, 96, run.GREEDY)] + [
        (4, run.digest(run.DISPLACE), 1, run.GREEDY),
        (32768, run.PROMPT_SHA, 512, run.SAMPLE),
    ] * 7
    for n, expected, limit, params in steps:
        words = sys.stdin.readline().split()
        run.require(words[:2] == ["GEN", str(limit)], "bad request")
        run.require(run.fields(words[2:-1]) == {k: str(v) for k, v in dict(params, ckpt=0).items()},
                    "bad options")
        ids = list(map(int, words[-1].split(",")))
        run.require(len(ids) == n and run.digest(ids) == expected, "wrong input")
        count = 35 if n == 8192 else limit
        reason = "stop" if n == 8192 else "length"
        print("RESUME 0")
        print("REUSED 0")
        print("T 7\n" * count, end="")
        print(f"DONE {count} {n} 4096 2048 {reason} 0 0 0 chunk=8192 experts_streamed=0", flush=True)
    run.require(sys.stdin.readline() == "QUIT\n", "missing shutdown")


class Offline(unittest.TestCase):
    def test_sequence_and_report(self):
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            run.benchmark([sys.executable, "-B", "-m", "bench.test_run", "--fake-engine"],
                          dict(os.environ), str(ROOT))
        report = json.loads(stream.getvalue())
        self.assertEqual(len(report["trials"]), 7)
        self.assertEqual(report["matching_outputs"], 0)
        self.assertEqual(report["median"]["prefill_tok_s"], 8000)
        self.assertEqual(report["median"]["generation_tok_s"], 250)

    def test_fixture_pin(self):
        with self.assertRaises(ValueError):
            run.fixture("prompt", 32768, "0" * 64)

    def test_invalid_frames(self):
        class Pipe:
            def __init__(self, raw):
                self.stdin = self.stdout = self
                self.lines = iter(raw.splitlines())

            def write(self, data):
                pass

            async def drain(self):
                pass

            async def readline(self):
                return next(self.lines, "").encode()

        good = "RESUME 0\nREUSED 0\n" + "T 5\n" * 512 + (
            "DONE 512 32768 4000 2200 length 5 10 0 chunk=8192 experts_streamed=0"
        )
        ids = run.fixture("prompt", 32768, run.PROMPT_SHA)
        for old, new in (("RESUME 0", "RESUME 1"), ("REUSED 0", "REUSED 1"),
                         ("10 0 chunk", "10 1 chunk"), ("512 32768", "511 32768"),
                         ("4000", "nan"), ("length", "stop"), ("8192", "4096"),
                         ("streamed=0", "streamed=1")):
            with self.subTest(change=new), self.assertRaises(ValueError):
                asyncio.run(run.request(Pipe(good.replace(old, new)), ids, 512, run.SAMPLE, timed=True))

        with self.assertRaises(ValueError):
            asyncio.run(run.ready(Pipe(INFO + "\nREADY 524296")))
        with self.assertRaises(RuntimeError):
            asyncio.run(run.ready(Pipe("")))


if __name__ == "__main__":
    if sys.argv[1:] == ["--fake-engine"]:
        fake_engine()
    else:
        unittest.main()
