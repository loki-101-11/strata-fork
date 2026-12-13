"""Check published measurements offline with the Python standard library."""

import csv
import json
import math
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent

# Each row specifies launches, repetitions, (input, reused, generated) and
# published medians for prefill, decode, time to first token and elapsed time.
CASES = {
    "native32k": ((1, 2, 3), 7, (32768, 0, 512), "8528.89 226.75 3.852 6.102"),
    "repeat32k": ((4, 5), 7, (32768, 0, 512), "8497.27 226.09 3.866 6.122"),
    "native255k": ((3,), 1, (261120, 0, 512), "5981.50 154.07 43.682 46.986"),
    "search256k": ((3,), 1, (261784, 0, 25), "5980.70 140.61 43.789 43.955"),
    "return32k": ((3,), 1, (32768, 0, 512), "8527.34 226.51 3.852 6.104"),
    "search512k": ((6,), 1, (523529, 0, 25), "3750.32 77.47 139.843 140.146"),
    "follow512k": ((6,), 1, (523574, 523553, 9), "79.43 88.24 0.352 0.439"),
}


def require(ok, label):
    if not ok:
        raise ValueError(label)


def metrics(row, expected):
    counts = tuple(int(row[key]) for key in ("input_tokens", "reused_tokens", "output_tokens"))
    require(counts == expected, "unexpected token counts")
    require(0 <= int(row["draft_accepted"]) <= int(row["draft_offered"]), "draft counts")
    prefill, decode, first, total = (
        float(row[k]) for k in ("prefill_ms", "generation_ms", "first_token_s", "request_s")
    )
    require(all(math.isfinite(t) and t > 0 for t in (prefill, decode, first, total)), "timings")
    require(first <= total, "time to first token exceeds total")
    prompt, reused, generated = counts
    return (prompt - reused) * 1000 / prefill, generated * 1000 / decode, first, total


def main():
    with (HERE / "requests.csv").open(encoding="utf-8", newline="") as source:
        rows = list(csv.DictReader(source))
    require({r["case"] for r in rows} == set(CASES), "unexpected set of cases")
    print("case        n  prefill_tok/s  decode_tok/s  first_s  total_s")
    for name, (launches, trials, counts, expected) in CASES.items():
        group = [r for r in rows if r["case"] == name]
        ids = sorted((int(r["launch"]), int(r["trial"])) for r in group)
        wanted = [(launch, i) for launch in launches for i in range(1, trials + 1)]
        require(ids == wanted, f"{name} has missing, duplicate or unexpected trials")
        values = [metrics(r, counts) for r in group]
        pp, tg, first, total = (median(column) for column in zip(*values))
        actual = f"{pp:.2f} {tg:.2f} {first:.3f} {total:.3f}"
        require(actual == expected, f"{name} median mismatch ({actual})")
        print(f"{name:11s} {len(group):2d} {pp:13.2f} {tg:13.2f} {first:8.3f} {total:8.3f}")

    stream = json.loads((HERE / "streaming.json").read_text(encoding="utf-8"))
    for case, counts in (("first", (32768, 0, 31)), ("follow", (32819, 32798, 8))):
        r = stream[case]
        require(r["done"] is True and (r["input"], r["reused"], r["output"]) == counts, case)
    checks = ("fresh", "ordered_codes", "exact_second", "reuse",
              "same_engine", "same_selection", "guard", "idle")
    require(all(stream["checks"][key] is True for key in checks), "streaming checks")
    print(f"OK: {len(rows)} timed requests, 2 streaming requests, {len(checks)} recorded checks")


if __name__ == "__main__":
    main()
