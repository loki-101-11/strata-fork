"""Convert the pinned ggml-org Q4_K_M MTP to the isolated Strata q4_lite runtime.

Based on the MIT-licensed ac85058 Strata converter. Use its published Qwen4 split
and naming rules. Quantize the nine required dense projections to Q8_0, preserve
routed gate/up Q4_K and down Q6_K bytes, and share the target embedding and output
tables after their hashes are checked against the sidecar. See verify_mtp.py.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

from _paths import gguf_lib  # noqa: E402
gguf = gguf_lib()
Q = gguf.GGMLQuantizationType


def q8_0(values: np.ndarray) -> bytes:
    return gguf.quants.quantize(np.ascontiguousarray(values, dtype=np.float32).reshape(-1), Q.Q8_0).tobytes()


def bf16(values: np.ndarray) -> bytes:
    return gguf.quants.quantize(np.ascontiguousarray(values, dtype=np.float32).reshape(-1), Q.BF16).tobytes()


def f32(values: np.ndarray) -> bytes:
    return np.ascontiguousarray(values, dtype="<f4").reshape(-1).tobytes()


class Out:
    def __init__(self, path: Path):
        self.path = path
        self.lines: list[str] = []
        self.off = 0
        self.f = open(path / "dense.bin", "wb")

    def add(self, name: str, kind: str, rows: int, cols: int, raw: bytes) -> None:
        pad = (-self.off) % 256
        if pad:
            self.f.write(b"\0" * pad)
            self.off += pad
        self.f.write(raw)
        self.lines.append(f"{name} {kind} {rows} {cols} {self.off} {len(raw)}")
        self.off += len(raw)

    def close(self) -> int:
        self.f.close()
        (self.path / "dense.txt").write_text("\n".join(self.lines) + "\n", encoding="utf-8")
        return self.off


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--gguf", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--plus-one-norms", action="store_true",
                    help="GemmaRMSNorm weights are stored as w-1: add 1 before writing (the Flash-Next checkpoint's convention)")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    r = gguf.GGUFReader(a.gguf)
    T = {t.name: t for t in r.tensors}

    def vals(name: str) -> np.ndarray:
        t = T[name]
        return gguf.quants.dequantize(np.asarray(t.data).reshape(-1), t.tensor_type).astype(np.float32)

    def mat(name: str) -> np.ndarray:
        """numpy [out, in] float32."""
        t = T[name]
        ne0 = int(t.shape[0])
        ne1 = int(t.shape[1]) if len(t.shape) > 1 else 1
        return vals(name).reshape(ne1, ne0)

    def projection_q8(name: str) -> bytes:
        return q8_0(vals(name))

    def norm_values(name: str) -> np.ndarray:
        v = vals(name)
        return v + 1.0 if a.plus_one_norms else v

    o = Out(out)
    # ---- input branches: eh_proj -> fc_embedding | fc_hidden (columns 0..N-1 = embedding, N..2N-1 = hidden)
    eh = mat("blk.40.nextn.eh_proj.weight")
    n = 2048
    assert eh.shape == (n, 2 * n), eh.shape
    o.add("fc_embedding.weight", "q8_0", n, n, q8_0(eh[:, :n]))
    o.add("fc_hidden.weight", "q8_0", n, n, q8_0(eh[:, n:]))
    o.add("pre_fc_norm_embedding.weight", "f32", 1, n, f32(norm_values("blk.40.nextn.enorm.weight")))
    hn = norm_values("blk.40.nextn.hnorm.weight")
    o.add("pre_fc_norm_hidden.weight", "f32", 1, hn.size, f32(hn))

    # ---- the hc head (the mixer after the MTP block)
    hm = mat("blk.40.nextn.hc_head_down.weight")     # [hc_lr, hc_dim]
    hu = mat("blk.40.nextn.hc_head_up.weight")       # [hc_dim, hc_lr]
    o.add("hyper_connection_mixer.input_mix_weight_down.weight", "bf16", hm.shape[0], hm.shape[1], bf16(hm))
    o.add("hyper_connection_mixer.input_mix_weight_up.weight", "bf16", hu.shape[0], hu.shape[1], bf16(hu))
    hc_norm = norm_values("blk.40.nextn.hc_head_norm.weight")
    o.add("hyper_connection_mixer.hc_norm.weight", "f32", 1, hc_norm.size, f32(hc_norm))

    # ---- attention / FFN hyper-connections: the sidecar fuses down+inject in one [hc_dim, hc_lr+hc] tensor
    def hc_pair(prefix: str, down_inject: str, up: str, norm: str) -> None:
        x = mat(down_inject)                          # [hc_lr + hc, hc_dim]
        lr = x.shape[0] - 4
        o.add(prefix + ".input_mix_weight_down.weight", "bf16", lr, x.shape[1], bf16(x[:lr]))
        o.add(prefix + ".block_inject_weight.weight", "bf16", 4, x.shape[1], bf16(x[lr:]))
        u = mat(up)
        o.add(prefix + ".input_mix_weight_up.weight", "bf16", u.shape[0], u.shape[1], bf16(u))
        g = norm_values(norm)
        o.add(prefix + ".hc_norm.weight", "f32", 1, g.size, f32(g))

    hc_pair("attn_hyper_connection", "blk.40.hc_attn_down_inject.weight", "blk.40.hc_attn_up.weight",
            "blk.40.hc_attn_norm.weight")
    hc_pair("mlp_hyper_connection", "blk.40.hc_ffn_down_inject.weight", "blk.40.hc_ffn_up.weight",
            "blk.40.hc_ffn_norm.weight")

    # ---- attention projections (quantized input to the required Q8_0 representation)
    for src, dst in (("blk.40.attn_q.weight", "self_attn.q_proj.weight"),
                     ("blk.40.attn_k.weight", "self_attn.k_proj.weight"),
                     ("blk.40.attn_v.weight", "self_attn.v_proj.weight"),
                     ("blk.40.attn_output.weight", "self_attn.o_proj.weight")):
        t = T[src]
        o.add(dst, "q8_0", int(t.shape[1]), int(t.shape[0]), projection_q8(src))
    for src, dst in (("blk.40.attn_q_norm.weight", "self_attn.q_norm.weight"),
                     ("blk.40.attn_k_norm.weight", "self_attn.k_norm.weight")):
        g = norm_values(src)
        o.add(dst, "f32", 1, g.size, f32(g))

    # ---- the shared expert, its gate, and the router
    for src, dst in (("blk.40.ffn_gate_shexp.weight", "mlp.shared_expert.gate_proj.weight"),
                     ("blk.40.ffn_up_shexp.weight", "mlp.shared_expert.up_proj.weight")):
        t = T[src]
        o.add(dst, "q8_0", int(t.shape[1]), int(t.shape[0]), projection_q8(src))
    t = T["blk.40.ffn_down_shexp.weight"]
    o.add("mlp.shared_expert.down_proj.weight", "q8_0", int(t.shape[1]), int(t.shape[0]), projection_q8("blk.40.ffn_down_shexp.weight"))
    # the runtime reads both of these through bf16(): the router scores and the shared-expert gate are BF16
    rg = mat("blk.40.ffn_gate_inp.weight")
    o.add("mlp.gate.weight", "bf16", rg.shape[0], rg.shape[1], bf16(rg))
    sg = vals("blk.40.ffn_gate_inp_shexp.weight")
    o.add("mlp.shared_expert_gate.weight", "bf16", 1, sg.size, bf16(sg))

    # mtp.cpp::link_main and ::record_rest use the target native output and input tables.
    # The pinned Q4 sidecar uses the same quantized output and embedding values (independently verified).
    dense_bytes = o.close()

    # ---- routed experts: Q4_K gate/up and Q6_K down per expert -> the native [gate | up | down] blob
    gt, ut, dt = T["blk.40.ffn_gate_exps.weight"], T["blk.40.ffn_up_exps.weight"], T["blk.40.ffn_down_exps.weight"]
    if gt.tensor_type != Q.Q4_K or ut.tensor_type != Q.Q4_K or dt.tensor_type != Q.Q6_K:
        raise ValueError("this native layout requires Q4_K gate/up and Q6_K down")
    ne = int(gt.shape[2])
    h, ff = int(gt.shape[0]), int(gt.shape[1])
    gu_row = (h // 256) * 144
    d_row = (ff // 256) * 210
    gbytes = np.ascontiguousarray(gt.data).reshape(ne, ff, gu_row)
    ubytes = np.ascontiguousarray(ut.data).reshape(ne, ff, gu_row)
    dbytes = np.ascontiguousarray(dt.data).reshape(ne, h, d_row)
    blob = 2 * ff * gu_row + h * d_row
    with open(out / "experts.bin", "wb") as f:
        for e in range(ne):
            f.write(gbytes[e].tobytes())
            f.write(ubytes[e].tobytes())
            f.write(dbytes[e].tobytes())
    (out / "experts.txt").write_text(
        "format native\n"
        f"gu_type {int(Q.Q4_K)}\n"
        f"d_type {int(Q.Q6_K)}\n"
        f"n_expert {ne}\n"
        f"n_embd {h}\n"
        f"n_ff {ff}\n"
        f"blob_bytes {blob}\n",
        encoding="utf-8")
    print(f"wrote {out}: dense.bin {dense_bytes} B ({len(o.lines)} tensors), experts.bin {ne * blob} B "
          f"({ne} x {blob} B native Q4_K/Q6_K)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
