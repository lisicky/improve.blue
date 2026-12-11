#!/usr/bin/env python3
"""Spike helpers (python3 -I tools.py <cmd> ...).

  expect <cases.jsonl>                      the expected answers, one per line
  answers <runner stdout> <expect file>     compare; prints a one-line verdict
  memcheck <valgrind log>                   unique memcheck errors, by kind and stack
  callgrind <dir> <n>                       per-call instruction counts: mean, min, max
  times <stdout of `run time`> <n>          ns per pass -> us per verify (min, median)
"""
import json
import re
import statistics
import sys
import pathlib


def expect(path):
    for line in open(path):
        line = line.strip()
        if line:
            print(json.loads(line)["expect"])


def answers(out, exp):
    got = open(out).read().split("\n")
    want = [l for l in open(exp).read().split("\n") if l]
    stack = [l for l in got if l.startswith("stack ")]
    got = [l for l in got if l and not l.startswith("stack ")]
    bad = [i for i, (g, w) in enumerate(zip(got, want)) if g.strip() != w.strip()]
    ok = len(got) == len(want) and not bad
    print(f"answers: {'OK' if ok else 'MISMATCH'} {len(got)}/{len(want)} cases, "
          f"{len(bad)} wrong {bad[:10]}; {stack[0] if stack else 'no stack line'}")
    return ok


ERR = re.compile(r"^==\d+== (Conditional jump or move depends on uninitialised value|"
                 r"Use of uninitialised value of size \d+|Invalid (read|write) of size \d+|"
                 r"Syscall param .*|.*unhandled instruction.*|.*unrecognised instruction.*|"
                 r"Source and destination overlap.*|Jump to the invalid address.*|Process terminating.*)")


def memcheck(log):
    lines = open(log, errors="replace").read().split("\n")
    errs = {}
    i = 0
    summary = ""
    weird = []
    while i < len(lines):
        l = lines[i]
        if "ERROR SUMMARY" in l:
            summary = l.split("== ", 1)[-1]
        if re.search(r"unhandled instruction|unrecognised instruction|disInstr|Illegal opcode", l):
            weird.append(l)
        m = ERR.match(l)
        if m:
            kind = m.group(1)
            frames = []
            origin = []
            j = i + 1
            in_origin = False
            while j < len(lines) and re.match(r"^==\d+==\s+\S", lines[j]):
                t = lines[j].split("== ", 1)[-1].strip()
                if t.startswith("Uninitialised value was created"):
                    in_origin = True
                elif t.startswith(("at ", "by ")):
                    (origin if in_origin else frames).append(re.sub(r"0x[0-9A-F]+: ", "", t[3:]))
                j += 1
            key = (kind, tuple(frames[:4]))
            errs.setdefault(key, [0, origin[:3]])[0] += 1
            i = j
            continue
        i += 1
    print(f"memcheck: {summary or 'no ERROR SUMMARY line'}; {len(errs)} unique")
    for (kind, frames), (n, origin) in errs.items():
        print(f"  [{n}x] {kind}")
        for f in frames:
            print(f"      {f}")
        if origin:
            print(f"      origin: {' <- '.join(origin)}")
    for w in weird[:10]:
        print(f"  !! {w}")


def callgrind(d, n):
    d = pathlib.Path(d)
    v = []
    for k in range(1, int(n) + 1):
        t = (d / f"cg.out.{k}").read_text()
        m = re.search(r"^(?:totals|summary):\s+(\d+)", t, re.M)
        v.append(int(m.group(1)))
    print(f"callgrind: {len(v)} calls, mean {statistics.mean(v):.0f}, min {min(v)}, max {max(v)}, "
          f"0.5mean+0.5max {0.5 * statistics.mean(v) + 0.5 * max(v):.0f}")


def times(out, n):
    v = [float(l) for l in open(out) if l.strip()]
    per = [x / int(n) / 1000.0 for x in v]
    print(f"time: {len(per)} passes of {n}: us/verify min {min(per):.2f}, median {statistics.median(per):.2f}")


cmd, args = sys.argv[1], sys.argv[2:]
r = {"expect": expect, "answers": answers, "memcheck": memcheck, "callgrind": callgrind,
     "times": times}[cmd](*args)
if cmd == "answers" and not r:
    sys.exit(1)
