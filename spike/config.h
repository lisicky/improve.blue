/*
 * Spike only (spike/native-valgrind): mldsa-native v2.1.0, ML-DSA-44, verify
 * only, with its native backends (x86_64 AVX2 / aarch64), as one C unit
 * (entry.c including mldsa_native.c) plus mldsa_native_asm.S.
 */
#ifndef PQV_SPIKE_CONFIG_H
#define PQV_SPIKE_CONFIG_H

#define MLD_CONFIG_PARAMETER_SET 44
#define MLD_CONFIG_NAMESPACE_PREFIX pqv_mldsa
#define MLD_CONFIG_INTERNAL_API_QUALIFIER static
#define MLD_CONFIG_NO_KEYPAIR_API
#define MLD_CONFIG_NO_SIGN_API
#define MLD_CONFIG_NO_RANDOMIZED_API
#if !defined(SPIKE_PORTABLE)
#define MLD_CONFIG_USE_NATIVE_BACKEND_ARITH
#define MLD_CONFIG_USE_NATIVE_BACKEND_FIPS202
#endif
#if defined(PQV_CT) && !defined(__ASSEMBLER__)
/* upstream's own hook: MLD_CT_TESTING_DECLASSIFY = VALGRIND_MAKE_MEM_DEFINED,
 * the same client request as the judge's pqv_declassify */
#define MLD_CONFIG_CT_TESTING_ENABLED
#endif

#include "mldsa_native_config.h"

#endif
