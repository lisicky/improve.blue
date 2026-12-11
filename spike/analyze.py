#!/usr/bin/env python3
"""Spike analysis: reads the unpacked artifacts (one dir per VM, each with
out/meta.json and out/<scheme>/<config>/r<rep>/*.bin) and prints tables.

usage: analyze.py <dir holding the unpacked VM dirs>
"""
import glob
import json
import math
import os
import re
import sys

import numpy as np

ROOT = sys.argv[1]


def load(path):
    b = open(path, "rb").read()
    assert b[:4] == b"TBN1"
    n, passes = np.frombuffer(b, "<u4", 2, 4)
    hdr = np.frombuffer(b, "<i4", 3, 12)
    cs = np.frombuffer(b, "<i8", 2, 24)
    off = 40
    pc = np.frombuffer(b, "<u4", n * passes, off).reshape(passes, n).astype(float)
    off += 4 * n * passes
    ps = np.frombuffer(b, "<u8", passes, off).astype(float)
    off += 8 * passes
    cyc = np.frombuffer(b, "<i8", passes, off).astype(float)
    off += 8 * passes
    ins = np.frombuffer(b, "<i8", passes, off).astype(float)
    return dict(n=int(n), pc=pc, ps=ps, cyc=cyc, ins=ins, cpu0=hdr[0], cpu1=hdr[1],
                perr=hdr[2], nvcsw=cs[0], nivcsw=cs[1])


METRICS = ["mean_med", "mean_min", "mm_med", "mm_min", "pass_med", "pass_min", "cyc_med", "ins_med"]


def metric(r, name, q):
    pc, ps, n = r["pc"][:q], r["ps"][:q], r["n"]
    if name == "mean_med":
        return np.median(pc, 0).mean() / 1e3
    if name == "mean_min":
        return pc.min(0).mean() / 1e3
    if name == "mm_med":
        m = np.median(pc, 0)
        return (0.5 * m.mean() + 0.5 * m.max()) / 1e3
    if name == "mm_min":
        m = pc.min(0)
        return (0.5 * m.mean() + 0.5 * m.max()) / 1e3
    if name == "pass_med":
        return np.median(ps) / n / 1e3
    if name == "pass_min":
        return ps.min() / n / 1e3
    if name == "cyc_med":
        c = r["cyc"][:q]
        return np.median(c) / n if (c >= 0).all() else float("nan")
    if name == "ins_med":
        c = r["ins"][:q]
        return np.median(c) / n if (c >= 0).all() else float("nan")


def med(v):
    return float(np.median(v))


def rel_mad(v):
    v = np.asarray(v)
    m = np.median(v)
    return float(np.median(np.abs(v - m)) / m)


class Meas:
    """One A/A measurement: blocks of 4 runs (BCCB or CBBC)."""

    def __init__(self, d):
        self.blocks = []
        for f in sorted(glob.glob(os.path.join(d, "k*_*_*.bin"))):
            k, pos, side = re.match(r"k(\d+)_(\d)_([BC])\.bin", os.path.basename(f)).groups()
            k = int(k)
            while len(self.blocks) <= k:
                self.blocks.append({"B": [], "C": []})
            self.blocks[k][side].append(load(f))

    def aa(self, m, kb=None, q=None):
        bl = self.blocks[:kb] if kb else self.blocks
        q = q or bl[0]["B"][0]["pc"].shape[0]
        ratios, allb, allc = [], [], []
        for b in bl:
            vb = [metric(r, m, q) for r in b["B"]]
            vc = [metric(r, m, q) for r in b["C"]]
            ratios.append(med(vc) / med(vb))
            allb += vb
            allc += vc
        g = math.exp(np.mean(np.log(ratios)))
        cross = max(abs(r / g - 1) for r in ratios)
        return dict(ratio=g, cross=cross, madb=rel_mad(allb), madc=rel_mad(allc), us=med(allb + allc))


def vms():
    out = []
    for mf in sorted(glob.glob(os.path.join(ROOT, "*", "out", "meta.json"))):
        d = os.path.dirname(mf)
        m = json.load(open(mf))
        if "runs" not in m:
            continue
        m["dir"] = d
        m["vm"] = os.path.basename(os.path.dirname(d))
        m["short"] = ("EPYC " + re.search(r"EPYC (\w+)", m["model"]).group(1)) if "EPYC" in m["model"] else (
            "Xeon " + re.search(r"Xeon\(R\) ([^@]+?)\s*(CPU|@|$)", m["model"]).group(1).replace("Platinum ", "").strip()
            if "Xeon" in m["model"] else m["model"])
        out.append(m)
    return out


def main():
    V = vms()
    print(f"# {len(V)} VMs\n")
    meas = {}  # (vm, scheme, config, rep) -> Meas
    for m in V:
        for r in m["runs"]:
            meas[(m["vm"], r["scheme"], r["config"], r["rep"])] = Meas(
                os.path.join(m["dir"], r["scheme"], r["config"], f"r{r['rep']}"))
    configs = sorted({k[2] for k in meas}, key=lambda c: (c != "unpinned", c))
    DEF = "mean_med"

    print("## Per VM (default metric mean_med, all 12 blocks x 10 passes; A/A in bips = (ratio-1)*1e4)\n")
    print("| VM | CPU | clocksrc | SMT siblings | perf errno orig/lowered | µs P | µs N | P A/A unpinned r0,r1 | P A/A cpu1 r0,r1 | N A/A unpinned r0,r1 | N A/A cpu1 r0,r1 | P max cross_block | N max cross_block |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for m in V:
        def aa(s, c, rep):
            x = meas.get((m["vm"], s, c, rep))
            return x.aa(DEF) if x else None
        sib = sorted(set(l.split(":")[1] for l in m["siblings"].split()))
        row = [m["vm"], m["short"], m["clocksource"], " ".join(sib), f'{m["perf_errno_orig"]}/{m["perf_errno_lowered"]}',
               f'{aa("P","cpu1",0)["us"]:.2f}', f'{aa("N","cpu1",0)["us"]:.2f}']
        for s, c in [("P", "unpinned"), ("P", "cpu1"), ("N", "unpinned"), ("N", "cpu1")]:
            row.append(", ".join(f'{(aa(s,c,rp)["ratio"]-1)*1e4:+.0f}' for rp in (0, 1)))
        for s in "PN":
            row.append(f'{max(aa(s,c,rp)["cross"] for c in configs for rp in (0,1)):.4f}')
        print("| " + " | ".join(row) + " |")

    print("\n## Absolute µs per verify by CPU model (mean_med, pinned cpu1, rep 0; one value per VM)\n")
    by = {}
    for m in V:
        for s in "PN":
            by.setdefault((m["short"], s), []).append(meas[(m["vm"], s, "cpu1", 0)].aa(DEF)["us"])
    print("| CPU | scheme | VMs | min | median | max | max/min-1 |")
    print("|---|---|---|---|---|---|---|")
    for (cpu, s), v in sorted(by.items()):
        print(f"| {cpu} | {s} | {len(v)} | {min(v):.2f} | {med(v):.2f} | {max(v):.2f} | {max(v)/min(v)-1:.2%} |")

    def dist(s, c, m_, kb=None, q=None):
        return np.array([(meas[k].aa(m_, kb, q)["ratio"] - 1) * 1e4 for k in meas if k[1] == s and k[2] == c])

    def summ(x):
        x = x[~np.isnan(x)]
        if len(x) == 0:
            return "n/a"
        return f"sd {np.std(x, ddof=1):.0f}, max|.| {np.max(np.abs(x)):.0f}, N={len(x)}"

    print("\n## A/A spread by config (bips; all VMs x 2 reps; metric mean_med, 12 blocks, 10 passes)\n")
    print("| config | P | N | P median rel_mad | N median rel_mad | P median cross_block | N median cross_block |")
    print("|---|---|---|---|---|---|---|")
    for c in configs:
        cells = [summ(dist(s, c, DEF)) for s in "PN"]
        for fld in ("madb", "cross"):
            for s in "PN":
                cells.append(f'{med([meas[k].aa(DEF)[fld] for k in meas if k[1]==s and k[2]==c]):.4f}')
        print(f"| {c} | " + " | ".join(cells) + " |")

    print("\n## A/A spread by metric (bips; configs cpu0..3 + unpinned pooled, i.e. not busy)\n")
    quiet = [c for c in configs if "busy" not in c]
    print("| metric | P sd | P max | N sd | N max |")
    print("|---|---|---|---|---|")
    for m_ in METRICS:
        cells = []
        for s in "PN":
            x = np.concatenate([dist(s, c, m_) for c in quiet])
            x = x[~np.isnan(x)]
            cells += ([f"{np.std(x, ddof=1):.0f}", f"{np.max(np.abs(x)):.0f}"] if len(x) else ["n/a", "n/a"])
        print(f"| {m_} | " + " | ".join(cells) + " |")

    print("\n## How the A/A spread shrinks (mean_med, configs pinned cpu0..3 pooled): sd / max|.| in bips\n")
    pinned = [c for c in configs if c.startswith("cpu") and "busy" not in c]
    print("| blocks \\ passes | 1 | 3 | 5 | 10 |")
    print("|---|---|---|---|---|")
    for kb in (1, 2, 4, 8, 12):
        cells = []
        for q in (1, 3, 5, 10):
            cells.append(" / ".join(
                f"{np.std(x, ddof=1):.0f}·{np.max(np.abs(x)):.0f}" for x in
                [np.concatenate([dist(s, c, DEF, kb, q) for c in pinned]) for s in "PN"]))
        print(f"| {kb} | " + " | ".join(cells) + " |")
    print("(each cell: P sd·max / N sd·max)")

    print("\n## Same-VM correlation of A/A (rep0 vs rep1, same config), mean_med\n")
    for s in "PN":
        a, b = [], []
        for k in meas:
            if k[1] == s and k[3] == 0 and (k[0], s, k[2], 1) in meas:
                a.append(meas[k].aa(DEF)["ratio"] - 1)
                b.append(meas[(k[0], s, k[2], 1)].aa(DEF)["ratio"] - 1)
        print(f"{s}: corr {np.corrcoef(a, b)[0,1]:+.2f} over {len(a)} pairs")

    print("\n## Max term: is the slowest case's median the same case across runs? (P/N, pinned cpu1 r0)\n")
    for s in "PN":
        argmaxes, ratio_max_mean, gap = [], [], []
        for m in V:
            x = meas[(m["vm"], s, "cpu1", 0)]
            for b in x.blocks:
                for r in b["B"] + b["C"]:
                    md = np.median(r["pc"], 0)
                    argmaxes.append(int(np.argmax(md)))
                    ratio_max_mean.append(md.max() / md.mean())
                    mn = r["pc"].min(0)
                    gap.append(md.max() / mn.max())
        vals, cnt = np.unique(argmaxes, return_counts=True)
        top = sorted(zip(cnt, vals), reverse=True)[:5]
        print(f"{s}: max/mean of per-case medians: median {med(ratio_max_mean):.3f} (range {min(ratio_max_mean):.3f}-{max(ratio_max_mean):.3f}); "
              f"argmax case (count): {top} of {len(argmaxes)} runs; max(median)/max(min) median {med(gap):.3f}")

    print("\n## Per-call vs whole-pass timing (timer overhead): sum of per-call / whole-pass, median over runs\n")
    for s in "PN":
        v = []
        for m in V:
            x = meas[(m["vm"], s, "cpu1", 0)]
            for b in x.blocks:
                for r in b["B"] + b["C"]:
                    v.append(np.median(r["pc"].sum(1)) / np.median(r["ps"]))
        print(f"{s}: {med(v):.4f} (range {min(v):.4f}-{max(v):.4f})")

    print("\n## Timers (per VM)\n")
    for m in V:
        t = json.loads(m["timer"])
        print(m["vm"], m["short"], {k: v["ns_per_call"] for k, v in t.items() if isinstance(v, dict)},
              "tsc_ghz", t.get("rdtscp", {}).get("tsc_ghz"))

    print("\n## Counters\n")
    for m in V:
        x = meas[(m["vm"], "P", "cpu1", 0)]
        r = x.blocks[0]["B"][0]
        print(m["vm"], m["short"], "paranoid", m["paranoid_orig"], "->", m["paranoid_now"],
              "perf_errno", m["perf_errno_orig"], m["perf_errno_lowered"],
              "cycles/verify", np.median(r["cyc"]) / r["n"], "| perf stat:", " ".join(m["perf_stat"].split())[:300])

    print("\n## Unpinned: CPU migrations (start cpu != end cpu) and involuntary context switches per run\n")
    for s in "PN":
        mig, niv, nivp = 0, [], []
        tot = 0
        for k in meas:
            if k[1] != s:
                continue
            for b in meas[k].blocks:
                for r in b["B"] + b["C"]:
                    if k[2] == "unpinned":
                        tot += 1
                        mig += r["cpu0"] != r["cpu1"]
                        niv.append(r["nivcsw"])
                    elif k[2] == "cpu1_busy":
                        nivp.append(r["nivcsw"])
        print(f"{s}: unpinned runs {tot}, migrated {mig}; nivcsw median {med(niv)} max {max(niv)}; busy-pinned nivcsw median {med(nivp)} max {max(nivp)}")

    print("\n## Runtime (seconds per process run, incl. start; 2 warm-up + 2x10 passes)\n")
    for s in "PN":
        v = [x for m in V for r in m["runs"] if r["scheme"] == s for x in r["secs_runs"]]
        print(f"{s}: median {med(v):.3f}s per run")
    print("total per VM:", [round(m["secs_all"]) for m in V])


main()
