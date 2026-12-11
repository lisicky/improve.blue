#!/usr/bin/env python3
"""Spike only: copy <mldsa-native>/mldsa to <out> and add the declassify
sites named in <sites> (any of Z R C H; "-" for none), the same edits
judge/vendor/trim-mldsa-native.py makes on the portable tree:

  Z  the one-bit result of the ||z||_inf norm check (early reject, ex. 2)
  R  rho = pk[0..32) before ExpandA (ex. 3)
  C  c~ = sig[0..32) before SampleInBall (ex. 3)
  H  the hint bytes sig[2336..2420) in mld_sig_unpack_hints (ex. 2 and 3)

Upstream already declassifies the final c~ comparison (ex. 1).

    python3 -I patch.py <mldsa-native checkout> <out> <sites>
"""
import pathlib
import shutil
import sys

src, out, sites = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), sys.argv[3]
if out.exists():
    shutil.rmtree(out)
shutil.copytree(src / "mldsa", out)
d = out / "src"


def edit(name, old, new):
    p = d / name
    t = p.read_text()
    n = t.count(old)
    if n != 1:
        sys.exit(f"{name}: expected one match, found {n}: {old[:60]!r}")
    p.write_text(t.replace(old, new))


D = "MLD_CT_TESTING_DECLASSIFY"
if "Z" in sites:
    edit("sign.c", "  if (mld_polyvecl_chknorm(z, MLDSA_GAMMA1 - MLDSA_BETA))\n  {",
         "  z_invalid = mld_polyvecl_chknorm(z, MLDSA_GAMMA1 - MLDSA_BETA);\n"
         f"  {D}(&z_invalid, sizeof(z_invalid)); /* SITE-Z */\n"
         "  if (z_invalid)\n  {")
    edit("sign.c", "  int ret, cmp;\n  unsigned int i;\n\n  MLD_ALLOC(buf,",
         "  int ret, cmp;\n  unsigned int i;\n  uint32_t z_invalid;\n\n  MLD_ALLOC(buf,")
if "R" in sites:
    edit("sign.c", "  mld_polyvec_matrix_expand(mat, pk);\n  mld_poly_challenge(cp, c);\n",
         f"  {D}(pk, MLDSA_SEEDBYTES); /* SITE-R */\n"
         "  mld_polyvec_matrix_expand(mat, pk);\n  mld_poly_challenge(cp, c);\n")
if "C" in sites:
    edit("sign.c", "  mld_poly_challenge(cp, c);\n  mld_poly_ntt(cp);\n",
         f"  {D}(c, MLDSA_CTILDEBYTES); /* SITE-C */\n"
         "  mld_poly_challenge(cp, c);\n  mld_poly_ntt(cp);\n")
if "H" in sites:
    edit("packing.c", "  const uint8_t *packed_hints = sig + MLDSA_SIG_H_OFFSET;\n",
         f"  {D}(sig + MLDSA_SIG_H_OFFSET, MLDSA_OMEGA + MLDSA_K); /* SITE-H */\n"
         "  const uint8_t *packed_hints = sig + MLDSA_SIG_H_OFFSET;\n")
