/*
 * Spike only: mldsa44_verify (pqverify.h) over mldsa-native v2.1.0 with its
 * native backends, one C unit. Built with -I<mldsa-native>/mldsa (or a
 * patched copy) and -DMLD_CONFIG_FILE='"config.h"'.
 *
 * -DSENS=<n>: a deliberate input-dependent operation through SIMD before the
 * verify, to check that memcheck keeps track of undefinedness through
 * vector instructions (the ct build must report it):
 *   1  branch on a movemask (x86: vpcmpgtb+vpmovmskb; arm: cmgt+shrn) of sig
 *   2  table index from the same mask
 *   3  false-positive probe: the mask's bit 0 comes from a DEFINED lane, the
 *      other lanes from sig; branch on bit 0 only (must NOT be reported)
 *   4  false-positive probe: table index from a defined lane of a vector
 *      whose other lanes are undefined, after a shuffle/permute
 */
#include "pqverify.h"

/* mldsa_native.c's list without ct.c/debug.c, and without its closing
 * #undefs (which would hide mld_sign_verify from this file) */
#include "src/common.h"
#include "src/packing.c"
#include "src/poly.c"
#include "src/poly_kl.c"
#include "src/polyvec.c"
#include "src/polyvec_lazy.c"
#include "src/sign.c"
#include "src/fips202/fips202.c"
#include "src/fips202/fips202x4.c"
#include "src/fips202/keccakf1600.c"
#if defined(MLD_CONFIG_USE_NATIVE_BACKEND_ARITH)
#if defined(MLD_SYS_AARCH64)
#include "src/native/aarch64/src/aarch64_zetas.c"
#include "src/native/aarch64/src/polyz_unpack_table.c"
#include "src/native/aarch64/src/rej_uniform_eta_table.c"
#include "src/native/aarch64/src/rej_uniform_table.c"
#endif
#if defined(MLD_SYS_X86_64)
#include "src/native/x86_64/src/consts.c"
#include "src/native/x86_64/src/rej_uniform_table.c"
#endif
#endif
#if defined(MLD_CONFIG_USE_NATIVE_BACKEND_FIPS202)
#if defined(MLD_SYS_AARCH64)
#include "src/fips202/native/aarch64/src/keccakf1600_round_constants.c"
#endif
#if defined(MLD_SYS_X86_64)
#include "src/fips202/native/x86_64/src/keccakf1600_constants.c"
#endif
#endif

#if defined(SENS)
#if defined(__x86_64__)
#include <immintrin.h>
#elif defined(__aarch64__)
#include <arm_neon.h>
#endif

#if SENS == 2 || SENS == 4
static const uint8_t sens_table[256] = {1, 2, 3, 4, 5, 6, 7, 8};
#endif

static int sens_probe(const uint8_t *sig)
{
  volatile int sink = 0;
  uint8_t buf[32];
  uint64_t m;
  memcpy(buf, sig + 64, 32);
#if SENS == 3 || SENS == 4
  buf[0] = 0x80; /* defined */
#endif
#if defined(__x86_64__)
  {
    __m256i v = _mm256_loadu_si256((const __m256i *)buf);
#if SENS == 4
    /* broadcast lane 0 (defined) to all lanes, then compare */
    v = _mm256_shuffle_epi8(v, _mm256_setzero_si256());
    v = _mm256_permute4x64_epi64(v, 0);
#endif
    v = _mm256_cmpgt_epi8(_mm256_setzero_si256(), v); /* sign bits */
    m = (uint32_t)_mm256_movemask_epi8(v);
  }
#elif defined(__aarch64__)
  {
    uint8x16_t v = vld1q_u8(buf);
#if SENS == 4
    v = vdupq_laneq_u8(v, 0);
#endif
    v = vcltzq_s8(vreinterpretq_s8_u8(v));
    m = vget_lane_u64(
        vreinterpret_u64_u8(vshrn_n_u16(vreinterpretq_u16_u8(v), 4)), 0);
  }
#endif
#if SENS == 1 || SENS == 3
  if (m & 1)
  {
    sink = 1;
  }
#elif SENS == 2 || SENS == 4
  sink = sens_table[m & 0xff];
#endif
  return sink;
}
#endif /* SENS */

int mldsa44_verify(const uint8_t pk[1312], const uint8_t *msg, size_t msglen,
                   const uint8_t sig[2420])
{
  static const uint8_t empty[1] = {0};
#if defined(SENS)
  (void)sens_probe(sig);
#endif
  return mld_sign_verify(sig, msg != NULL ? msg : empty, msglen, NULL, 0, pk,
                         NULL) == 0;
}
