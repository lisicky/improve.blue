#!/usr/bin/env bash
# Spike only (spike/native-valgrind): do the mldsa44-verify judge's Valgrind
# checks work on mldsa-native v2.1.0's native backends? Runs on x86_64 and
# aarch64 Linux (gcc-13, clang-18, valgrind, libsodium, rust).
#
#   spike/run.sh [pipeline]   from the repo root; W=<work dir> (default /tmp/spike)
#
# With "pipeline": first the existing challenge's setup/build/verify/bench on
# the unmodified baseline (as cb runs them). Always: setup+build (for the
# judge's `cases` binary and the portable runners), then the native builds
# and checks. Prints everything to stdout, sections headed "### ".
set -uo pipefail
REPO=$(pwd)
SPIKE=$REPO/spike
CH=$REPO/challenges/mldsa44-verify
W=${W:-/tmp/spike}
ARCH=$(uname -m)
T() { python3 -I "$SPIKE/tools.py" "$@"; }
sec() { printf '\n### %s\n' "$*"; }
now() { date +%s.%N; }
el() { python3 -c "import sys; print(f'{float(sys.argv[2])-float(sys.argv[1]):.1f}s')" "$1" "$(now)"; }

mkdir -p "$W"
sec "machine"
uname -a
if command -v lscpu >/dev/null; then lscpu | grep -E 'Model name|Vendor|^CPU\(s\)|Flags|Architecture|BogoMIPS|Thread|Core'; fi
grep -m1 -E '^(Features|flags)' /proc/cpuinfo
nproc
for t in gcc-13 clang-18 valgrind cc ld; do printf '%s: ' "$t"; ($t --version 2>/dev/null | head -n1) || echo missing; done
ls /usr/include/valgrind/memcheck.h /usr/include/sodium.h 2>&1

# The challenge workspace, as /sync.sh and cb make it.
sec "workspace"
rm -rf "$W/ws"
(cd "$REPO/challenges" && tar --exclude=mldsa44-verify/judge/target --exclude=mldsa44-verify/judge/bin \
    --exclude=mldsa44-verify/.bin --exclude=mldsa44-verify/candidate -cf - mldsa44-verify) |
    (cd "$W" && tar xf - && mv mldsa44-verify ws)
cp -R "$W/ws/baseline" "$W/ws/candidate"
cd "$W/ws" || exit 1
t0=$(now); ./setup.sh; echo "setup exit $? $(el "$t0")"
t0=$(now); ./build.sh; echo "build exit $? $(el "$t0")"
if [ "${1:-}" = pipeline ]; then
    sec "pipeline: verify (CB_SEED=1)"
    t0=$(now); CB_SEED=1 ./verifier/run | cut -c1-3000; echo "verify exit ${PIPESTATUS[0]} $(el "$t0")"
    sec "pipeline: bench (CB_SEED=1000)"
    t0=$(now); CB_SEED=1000 ./bench/run | cut -c1-3000; echo "bench exit ${PIPESTATUS[0]} $(el "$t0")"
fi
CASES=$W/ws/judge/bin/cases
[ -x "$CASES" ] || { echo "no cases binary: setup failed"; exit 1; }
cd "$W" || exit 1
"$CASES" --raw verify 1 >v.bin && "$CASES" verify 1 >v.jsonl && T expect v.jsonl >v.exp
"$CASES" --raw workload 1000 >w.bin && "$CASES" workload 1000 >w.jsonl && T expect w.jsonl >w.exp
NV=$(wc -l <v.exp); NW=$(wc -l <w.exp)
# a few verify cases for the surveys that need many errors listed
head -n 8 v.jsonl >v8.jsonl
python3 -I - "$W" <<'EOF'
import json, struct, sys
w = sys.argv[1]
out = open(f"{w}/v8.bin", "wb")
for l in open(f"{w}/v8.jsonl"):
    c = json.loads(l)
    m = bytes.fromhex(c["msg"])
    out.write(struct.pack("<I", len(m)) + bytes.fromhex(c["pk"]) + bytes.fromhex(c["sig"]) + m)
EOF
echo "cases: verify $NV, workload $NW"

sec "mldsa-native"
if [ -n "${SPIKE_MLDSA:-}" ]; then
    MN=$SPIKE_MLDSA
else
    MN=$W/mldsa-native
    [ -d "$MN" ] || git clone -q --depth 1 --branch v2.1.0 https://github.com/pq-code-package/mldsa-native "$MN"
fi
git -C "$MN" rev-parse HEAD 2>/dev/null || echo "(not a git checkout)"

# Flags: toolchain.rs common_flags(), plus the backend's ISA flags.
COMMON=(-std=c99 -pedantic -Wall -Wextra -Werror -O2 -fno-stack-protector -fstack-clash-protection -D_FORTIFY_SOURCE=0)
if [ "$ARCH" = x86_64 ]; then
    COMMON+=(-march=x86-64 -mtune=generic -fcf-protection=none)
    ISA=(${SPIKE_ISA:--mavx2})
else
    ISA=(${SPIKE_ISA:-})
fi
INC=$CH/judge/c/include
RUNNER_C=$CH/judge/c/runner.c

# build <name> <cc> <sites> [extra flags...]: tree <name>/tree.o, runner <name>/run
build() {
    local name=$1 cc=$2 sites=$3
    shift 3
    local extra=("$@") d=$W/b/$name
    rm -rf "$d"
    mkdir -p "$d"
    python3 -I "$SPIKE/patch.py" "$MN" "$d/mldsa" "$sites" || return 1
    local isa=("${ISA[@]}")
    case " ${extra[*]} " in *" -DSPIKE_PORTABLE "*) isa=() ;; esac
    local cf=("${COMMON[@]}" "${isa[@]}" "${extra[@]}" -I"$INC" -I"$d/mldsa" -I"$SPIKE" -DMLD_CONFIG_FILE=\"config.h\")
    "$cc" "${cf[@]}" -c "$SPIKE/entry.c" -o "$d/entry.o" 2>"$d/cc.err" || { echo "$name: entry.c failed:"; head -c 3000 "$d/cc.err"; return 1; }
    "$cc" "${cf[@]}" -c "$d/mldsa/mldsa_native_asm.S" -o "$d/asm.o" 2>"$d/as.err" || { echo "$name: asm failed:"; head -c 3000 "$d/as.err"; return 1; }
    ld -r -o "$d/tree.o" "$d/entry.o" "$d/asm.o" || return 1
    cp "$d/tree.o" "$d/tree-raw.o"
    objcopy --keep-global-symbol=mldsa44_verify "$d/tree.o" || return 1
    local rf=()
    for f in "${COMMON[@]}" "${extra[@]}"; do case $f in -pedantic | -Werror) ;; *) rf+=("$f") ;; esac; done
    rf+=(-D_POSIX_C_SOURCE=200809L -I"$INC")
    case " ${extra[*]} " in *" -DPQV_CT "*) ;; *) rf+=(-DPQV_STACK_LIMIT=65536) ;; esac
    "$cc" "${rf[@]}" -c "$RUNNER_C" -o "$d/runner.o" || return 1
    "$cc" "$d/runner.o" "$d/tree.o" -o "$d/run" -lpthread || return 1
    echo "$name: built ($cc ${isa[*]} ${extra[*]}, sites '$sites')"
}

# check <exe> <cases.bin> <expect>
check() {
    "$1" check <"$2" >"$W/out.txt" 2>"$W/err.txt"
    local s=$?
    [ $s = 0 ] || { echo "check exit $s: $(head -c 500 "$W/err.txt")"; }
    T answers "$W/out.txt" "$3"
}
# memcheck_run <exe> <cases.bin> <expect> <first-error yes|no> <log>
memcheck_run() {
    local t0
    t0=$(now)
    valgrind --tool=memcheck --error-exitcode=99 --exit-on-first-error="$4" --track-origins=yes \
        --leak-check=no --num-callers=30 "$1" check <"$2" >"$W/out.txt" 2>"$5"
    local s=$?
    echo "memcheck exit $s, wall $(el "$t0")"
    T answers "$W/out.txt" "$3"
    T memcheck "$5"
}
callgrind_run() {
    local d=$W/cg t0
    rm -rf "$d"
    mkdir -p "$d"
    t0=$(now)
    (cd "$d" && valgrind --tool=callgrind --toggle-collect=pqv_measured --collect-atstart=no \
        --separate-threads=no -q --callgrind-out-file="$d/cg.out" "$1" check <"$W/$2" >"$d/out.txt" 2>"$d/err.txt")
    echo "callgrind exit $?, wall $(el "$t0") for $3 cases; $(head -c 300 "$d/err.txt")"
    T callgrind "$d" "$3"
}
timing() {
    "$1" time "$3" <"$2" >"$W/t.txt" && T times "$W/t.txt" "$4"
}

sec "Q1 builds"
build n-gcc gcc-13 ZRCH
build n-clang clang-18 ZRCH
build p-gcc gcc-13 ZRCH -DSPIKE_PORTABLE
for s in "-" ZRCH RCH ZCH ZRH ZRC; do build "ct-$s" gcc-13 "$s" -g -DPQV_CT; done
for k in 1 2 3 4; do build "sens$k" gcc-13 ZRCH -g -DPQV_CT -DSENS=$k; done
if [ "$ARCH" = aarch64 ]; then
    build n-sha3 gcc-13 ZRCH -march=armv8.4-a+sha3 -DMLD_SYS_AARCH64_FAST_SHA3
    build ct-sha3 gcc-13 ZRCH -march=armv8.4-a+sha3 -DMLD_SYS_AARCH64_FAST_SHA3 -g -DPQV_CT
fi

sec "Q1 answers (native run)"
for b in n-gcc n-clang p-gcc ct-ZRCH n-sha3; do
    [ -x "$W/b/$b/run" ] || continue
    echo "-- $b verify:   $(check "$W/b/$b/run" v.bin v.exp)"
    echo "-- $b workload: $(check "$W/b/$b/run" w.bin w.exp)"
done
echo "-- baseline .bin/gcc verify: $(check "$W/ws/.bin/gcc" v.bin v.exp)"

sec "Q2 memcheck (plain, n-gcc with the 64 KiB guard), 96 verify cases"
memcheck_run "$W/b/n-gcc/run" v.bin v.exp yes "$W/mc-n-gcc.log"
if [ -x "$W/b/n-sha3/run" ]; then
    sec "Q2 memcheck n-sha3 (armv8.4-a+sha3 Keccak)"
    memcheck_run "$W/b/n-sha3/run" v.bin v.exp yes "$W/mc-n-sha3.log"
    tail -n 20 "$W/mc-n-sha3.log"
fi

sec "Q3 constant-time surveys (all errors listed, 96 verify cases)"
for s in "-" RCH ZCH ZRH ZRC ZRCH; do
    echo "== ct-$s"
    memcheck_run "$W/b/ct-$s/run" v.bin v.exp no "$W/ct-$s.log"
done
if [ -x "$W/b/ct-sha3/run" ]; then
    echo "== ct-sha3"
    memcheck_run "$W/b/ct-sha3/run" v.bin v.exp no "$W/ct-sha3.log"
fi
echo "== portable baseline .bin/ct (the judge's own ct build)"
memcheck_run "$W/ws/.bin/ct" v.bin v.exp yes "$W/ct-baseline.log"

sec "Q4 sensitivity (8 cases each, all errors listed)"
for k in 1 2 3 4; do
    echo "== sens$k"
    memcheck_run "$W/b/sens$k/run" v8.bin <(head -n 8 v.exp) no "$W/sens$k.log"
done

sec "Q5 callgrind, 512 workload cases"
echo "== n-gcc"; callgrind_run "$W/b/n-gcc/run" w.bin "$NW"
echo "== baseline .bin/gcc (portable, trimmed)"; callgrind_run "$W/ws/.bin/gcc" w.bin "$NW"
echo "== p-gcc (upstream portable, same harness)"; callgrind_run "$W/b/p-gcc/run" w.bin "$NW"
echo "== n-gcc, 96 verify cases"; callgrind_run "$W/b/n-gcc/run" v.bin "$NV"

sec "Q6 native wall time, 512 workload cases x 20 passes"
for b in n-gcc n-clang p-gcc n-sha3; do
    [ -x "$W/b/$b/run" ] || continue
    echo "-- $b: $(timing "$W/b/$b/run" w.bin 20 "$NW")"
done
echo "-- baseline .bin/gcc: $(timing "$W/ws/.bin/gcc" w.bin 20 "$NW")"
echo "-- baseline .bin/clang: $(timing "$W/ws/.bin/clang" w.bin 20 "$NW")"

sec "Q7 stack (64 KiB guard armed in n-gcc and p-gcc)"
for b in n-gcc n-clang p-gcc ct-ZRCH; do
    echo "-- $b: $("$W/b/$b/run" check <v.bin | tail -n 1) (exit ${PIPESTATUS[0]})"
done
echo "-- baseline .bin/gcc: $("$W/ws/.bin/gcc" check <v.bin | tail -n 1)"
# guard really armed: the same native tree with smaller limits must hit it
# (natively and under memcheck); 28000 is just below the measured use
d=$W/b/n-gcc
rf=()
for f in "${COMMON[@]}"; do case $f in -pedantic | -Werror) ;; *) rf+=("$f") ;; esac; done
for lim in 4096 28000 32768; do
    gcc-13 "${rf[@]}" -D_POSIX_C_SOURCE=200809L -DPQV_STACK_LIMIT=$lim -I"$INC" -c "$RUNNER_C" -o "$d/runner-$lim.o" &&
        gcc-13 "$d/runner-$lim.o" "$d/tree.o" -o "$d/run-$lim" -lpthread || { echo "guard build $lim failed"; continue; }
    "$d/run-$lim" check <v8.bin >/dev/null 2>"$W/g.txt"; echo "-- guard $lim native: exit $? $(head -c 200 "$W/g.txt")"
    valgrind -q --error-exitcode=99 "$d/run-$lim" check <v8.bin >/dev/null 2>"$W/g.txt"; echo "-- guard $lim memcheck: exit $? $(grep -v '^==' "$W/g.txt" | head -c 200)"
done

sec "Q9 object: n-gcc tree (before objcopy)"
nm -P "$W/b/n-gcc/tree-raw.o" | awk '$2 ~ /^[UuwvVCDdBbGgSs]$/ || $2 == "T"'
echo "-- undefined:"; nm -P -u "$W/b/n-gcc/tree-raw.o"
objdump -h "$W/b/n-gcc/tree-raw.o"
echo "-- runtime CPU detection? (cpuid / getauxval / xgetbv / mrs / __builtin_cpu)"
objdump -d "$W/b/n-gcc/tree-raw.o" | grep -E -i '\b(cpuid|xgetbv|rdtsc|mrs|syscall|svc)\b' | head
grep -rn -E 'cpuid|getauxval|xgetbv|__builtin_cpu_supports|HWCAP' "$MN/mldsa/src" | head

sec "Q10 mnemonics"
for o in asm entry; do
    echo "-- n-gcc $o.o:"
    objdump -d --no-show-raw-insn "$W/b/n-gcc/$o.o" | awk -F'\t' 'NF>=2 && $1 ~ /^ *[0-9a-f]+:$/ {split($2,a," "); print a[1]}' | sort | uniq -c | sort -rn | awk '{printf "%s(%s) ", $2, $1} END {print ""}'
done
if [ -f "$W/b/n-sha3/asm.o" ]; then
    echo "-- n-sha3 asm.o:"
    objdump -d --no-show-raw-insn "$W/b/n-sha3/asm.o" | awk -F'\t' 'NF>=2 && $1 ~ /^ *[0-9a-f]+:$/ {split($2,a," "); print a[1]}' | sort -u | tr '\n' ' '; echo
fi
echo "-- odd mnemonics in context (x86 padding/prefixes):"
objdump -d "$W/b/n-gcc/asm.o" "$W/b/n-gcc/entry.o" | grep -E -w 'xchg|rep|data16|cs|nopw|nopl' | sort -k2 | awk -F'\t' '{print $2"\t"$3}' | sort | uniq -c | sort -rn | head -20
echo "-- function symbols in asm.o:"; nm -P "$W/b/n-gcc/asm.o" | awk '$2=="T"{print $1}' | tr '\n' ' '; echo

sec "Q6 valgrind wall per verify (ct-ZRCH memcheck on 96 above; repeat timing on workload)"
t0=$(now)
valgrind --tool=memcheck --error-exitcode=99 --exit-on-first-error=yes --track-origins=yes --leak-check=no -q "$W/b/ct-ZRCH/run" check <w.bin >/dev/null 2>&1
echo "ct-ZRCH memcheck on $NW workload cases: exit $?, $(el "$t0")"
t0=$(now)
valgrind --tool=memcheck --error-exitcode=99 --exit-on-first-error=yes --track-origins=yes --leak-check=no -q "$W/ws/.bin/ct" check <w.bin >/dev/null 2>&1
echo "baseline .bin/ct memcheck on $NW workload cases: exit $?, $(el "$t0")"

sec "logs"
mkdir -p "$W/logs"
cp "$W"/*.log "$W/logs/" 2>/dev/null
echo done
