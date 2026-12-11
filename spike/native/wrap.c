/* Spike: pqverify.h's mldsa44_verify over mldsa-native's native build. */
#include <stddef.h>
#include <stdint.h>
#include "mldsa_native.h"
int mldsa44_verify(const uint8_t pk[1312], const uint8_t *msg, size_t msglen,
                   const uint8_t sig[2420]);
int mldsa44_verify(const uint8_t pk[1312], const uint8_t *msg, size_t msglen,
                   const uint8_t sig[2420])
{
  static const uint8_t empty[1] = {0};
  return pqvn_verify(sig, msg != NULL ? msg : empty, msglen, NULL, 0, pk) == 0;
}
