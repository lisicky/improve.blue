#!/usr/bin/env python3
"""Spike driver (stdlib only): machine facts, counter check, then A/A paired
timing (BCCB/CBBC blocks of fresh processes, as the judge's guard.rs) of the
same binary against a byte-identical copy, for the portable (P) and native (N)
builds, under several pinning configurations. Raw per-run files go to out/;
analyze.py turns them into tables.

usage: run_spike.py <outdir> [blocks] [passes]
"""
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = sys.argv[1]
BLOCKS = int(sys.argv[2]) if len(sys.argv) > 2 else 12
PASSES = int(sys.argv[3]) if len(sys.argv) > 3 else 10
CASES = os.path.join(HERE, "workload.bin")
EXPECT = os.path.join(HERE, "expect.txt")
NCPU = os.cpu_count()
# (name, cpu to pin to or -1, busy loops on the other CPUs)
CONFIGS = [("unpinned", -1, False)] + [(f"cpu{c}", c, False) for c in range(NCPU)] + [
    (f"cpu1_busy", 1, True)
]
SCHEMES = ["P", "N"]
REPS = 2


def sh(cmd):
    try:
        return subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=120).stdout
    except Exception as e:  # noqa
        return f"ERR {e}"


def tb(exe, cpu, out, passes):
    t0 = time.monotonic()
    subprocess.run(
        [os.path.join(HERE, "bin", exe), "run", CASES, EXPECT, str(passes), str(cpu), out],
        check=True,
    )
    return time.monotonic() - t0


def meta():
    m = {
        "lscpu": sh("lscpu"),
        "model": sh("grep -m1 'model name' /proc/cpuinfo").strip(),
        "flags_avx2": "avx2" in sh("grep -m1 flags /proc/cpuinfo"),
        "nproc": NCPU,
        "kernel": sh("uname -r").strip(),
        "clocksource": sh("cat /sys/devices/system/clocksource/clocksource0/current_clocksource").strip(),
        "clocksources": sh("cat /sys/devices/system/clocksource/clocksource0/available_clocksource").strip(),
        "siblings": sh("grep . /sys/devices/system/cpu/cpu*/topology/thread_siblings_list"),
        "governor": sh("cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor 2>&1").strip(),
        "paranoid_orig": sh("cat /proc/sys/kernel/perf_event_paranoid").strip(),
        "loadavg": sh("cat /proc/loadavg").strip(),
        "interrupts": sh("cat /proc/interrupts"),
        "timer": sh(os.path.join(HERE, "bin", "P") + " timer"),
        "ps": sh("ps -eo pid,psr,pcpu,comm --sort=-pcpu | head -15"),
        "verify_addr": sh("cd " + HERE + "/bin && for f in P P_pad* N N_pad*; do echo $f $(nm $f | grep ' T mldsa44_verify'); done"),
        "runner_name": os.environ.get("RUNNER_NAME", ""),
        "job_index": os.environ.get("JOB_INDEX", ""),
    }
    # Counters: unprivileged at the image's paranoid level, then lowered.
    def perf_errno(tag):
        p = os.path.join(OUT, f"perfcheck_{tag}.bin")
        tb("P", -1, p, 1)
        with open(p, "rb") as f:
            b = f.read(24)
        return int.from_bytes(b[20:24], "little", signed=True)

    m["perf_errno_orig"] = perf_errno("orig")
    sh("sudo -n sysctl -w kernel.perf_event_paranoid=1")
    m["paranoid_now"] = sh("cat /proc/sys/kernel/perf_event_paranoid").strip()
    m["perf_errno_lowered"] = perf_errno("lowered")
    m["perf_stat"] = sh(
        "command -v perf && perf stat -e cycles,instructions -- "
        + os.path.join(HERE, "bin", "P")
        + f" run {CASES} {EXPECT} 2 -1 /dev/null 2>&1; perf stat -e cycles,instructions true 2>&1 | tail -8"
    )
    return m


def busy_on(skip):
    return [
        subprocess.Popen(["taskset", "-c", str(c), "sh", "-c", "while :; do :; done"])
        for c in range(NCPU)
        if c != skip
    ]


def aa(scheme, cpu, d, a=None, b=None, blocks=None):
    """One A/A measurement: warm-up of both sides, then BLOCKS blocks."""
    os.makedirs(d, exist_ok=True)
    a = a or scheme + "a"  # the candidate
    b = b or scheme + "b"  # plays the reference
    BLOCKS = blocks or globals()["BLOCKS"]
    tb(a, cpu, os.path.join(d, "warm_c.bin"), PASSES)
    tb(b, cpu, os.path.join(d, "warm_b.bin"), PASSES)
    secs = []
    for k in range(BLOCKS):
        order = "BCCB" if k % 4 in (0, 3) else "CBBC"
        for pos, side in enumerate(order):
            exe = b if side == "B" else a
            secs.append(tb(exe, cpu, os.path.join(d, f"k{k:02d}_{pos}_{side}.bin"), PASSES))
    return secs


def main():
    os.makedirs(OUT, exist_ok=True)
    t_start = time.monotonic()
    m = meta()
    m["blocks"], m["passes"] = BLOCKS, PASSES
    with open(os.path.join(OUT, "meta.json"), "w") as f:
        json.dump(m, f, indent=1)
    print(m["model"], m["clocksource"], "perf:", m["perf_errno_orig"], m["perf_errno_lowered"], flush=True)
    runs = []
    for rep in range(REPS):
        for name, cpu, busy in CONFIGS:
            for s in SCHEMES:
                procs = busy_on(cpu) if busy else []
                try:
                    t0 = time.monotonic()
                    secs = aa(s, cpu, os.path.join(OUT, s, name, f"r{rep}"))
                    runs.append({"scheme": s, "config": name, "rep": rep,
                                 "secs_total": time.monotonic() - t0, "secs_runs": secs})
                finally:
                    for p in procs:
                        p.kill()
                        p.wait()
                print(f"rep {rep} {name} {s}: {runs[-1]['secs_total']:.1f}s", flush=True)
    # Layout: the same code moved by 16..64 bytes, against the original.
    for s in SCHEMES:
        for pad in (16, 32, 48, 64):
            t0 = time.monotonic()
            secs = aa(s, 1, os.path.join(OUT, "layout", s, f"pad{pad}"), a=f"{s}_pad{pad}", b=s, blocks=8)
            runs.append({"scheme": s, "config": f"layout_pad{pad}", "rep": 0,
                         "secs_total": time.monotonic() - t0, "secs_runs": secs})
            print(f"layout {s} pad{pad}: {runs[-1]['secs_total']:.1f}s", flush=True)
    m["runs"] = runs
    m["secs_all"] = time.monotonic() - t_start
    m["loadavg_end"] = sh("cat /proc/loadavg").strip()
    m["interrupts_end"] = sh("cat /proc/interrupts")
    with open(os.path.join(OUT, "meta.json"), "w") as f:
        json.dump(m, f, indent=1)


main()
