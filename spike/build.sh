#!/usr/bin/env bash
# Builds bin/P (portable reference, the judge's flags) and bin/N
# (mldsa-native v2.1.0, native backends), each linked with tbench.c.
set -euo pipefail
cd "$(dirname "$0")"
CC=${CC:-gcc-13}
REF=../challenges/mldsa44-verify/reference
mkdir -p bin obj
ARCHF=""; NATF=""
if [ "$(uname -m)" = x86_64 ]; then
  ARCHF="-march=x86-64 -mtune=generic -fcf-protection=none"
  NATF="-mavx2 -mbmi2 -mpopcnt"
fi
JUDGE="-std=c99 -pedantic -Wall -Wextra -Werror -O2 -fno-stack-protector -fstack-clash-protection -D_FORTIFY_SOURCE=0 $ARCHF"
$CC -O2 -Wall -Wextra -c tbench.c -o obj/tbench.o
$CC $JUDGE -I$REF/include -c $REF/src/pqverify.c -o obj/p.o
$CC obj/tbench.o obj/p.o -o bin/P
NI="-Inative -Inative/mldsa -DMLD_CONFIG_FILE=\"pqv_native_config.h\""
$CC -std=c99 -O2 $NATF $NI -c native/mldsa/mldsa_native.c -o obj/n.o
$CC -O2 $NATF $NI -c native/mldsa/mldsa_native_asm.S -o obj/nasm.o
$CC -std=c99 -O2 -Wall -Wextra $NATF $NI -c native/wrap.c -o obj/nw.o
$CC obj/tbench.o obj/n.o obj/nasm.o obj/nw.o -o bin/N
# Layout variants: the same objects with <pad> bytes of code linked in front
# of the implementation, so its code moves by <pad> bytes.
for pad in 16 32 48 64; do
  printf 'void pqv_pad%s(void);\nvoid pqv_pad%s(void) { __asm__(".skip %s - 1, 0x90"); }\n' $pad $pad $pad > obj/pad$pad.c
  $CC -O2 -fno-align-functions -c obj/pad$pad.c -o obj/pad$pad.o
  $CC obj/tbench.o obj/pad$pad.o obj/p.o -o bin/P_pad$pad
  $CC obj/tbench.o obj/pad$pad.o obj/n.o obj/nasm.o obj/nw.o -o bin/N_pad$pad
done
# Two byte-identical copies per scheme: the A/A pair runs as two executables.
for s in P N; do cp bin/$s bin/${s}a; cp bin/$s bin/${s}b; done
echo built
