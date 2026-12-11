/*
 * Spike: wall-time noise of mldsa44_verify. Linked with one implementation
 * (portable reference or mldsa-native's AVX2 build).
 *
 *   tbench run <cases.bin> <expect.txt> <passes> <cpu|-1> <out.bin>
 *       pins to <cpu> (sched_setaffinity) unless -1; 2 warm-up passes (the
 *       first checks every answer against expect.txt); then <passes> times:
 *       one pass timing each call (CLOCK_MONOTONIC_RAW around each verify),
 *       then one pass timed as a whole (and counted with perf_event cycles
 *       and instructions, user only, if the kernel allows it).
 *   tbench timer   cost and granularity of the clocks, JSON on stdout
 *
 * out.bin (little endian): "TBN1", u32 n, u32 passes, i32 cpu_start,
 * i32 cpu_end, i32 perf_errno (0 = counters ok), i64 nvcsw, i64 nivcsw,
 * u32 percall_ns[passes][n], u64 pass_ns[passes], i64 cycles[passes],
 * i64 instructions[passes] (-1 when no counters).
 */
#define _GNU_SOURCE
#include <errno.h>
#include <linux/perf_event.h>
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/resource.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>
#if defined(__x86_64__)
#include <x86intrin.h>
#endif

int mldsa44_verify(const uint8_t pk[1312], const uint8_t *msg, size_t msglen,
                   const uint8_t sig[2420]);

#define PK_LEN 1312
#define SIG_LEN 2420

struct tcase
{
  uint8_t *pk, *sig, *msg;
  size_t msglen;
};

static void die(const char *w)
{
  fprintf(stderr, "tbench: %s (errno %d)\n", w, errno);
  exit(70);
}

static uint8_t *dup_of(const uint8_t *p, size_t n)
{
  uint8_t *q = malloc(n ? n : 1);
  if (!q)
    die("oom");
  memcpy(q, p, n);
  return q;
}

static struct tcase *load(const char *path, size_t *count)
{
  FILE *f = fopen(path, "rb");
  struct tcase *c = NULL;
  size_t n = 0, cap = 0;
  static uint8_t buf[PK_LEN + SIG_LEN], msg[1 << 16];
  if (!f)
    die("open cases");
  for (;;)
  {
    uint8_t lb[4];
    uint32_t len;
    if (fread(lb, 1, 4, f) != 4)
      break;
    len = lb[0] | lb[1] << 8 | lb[2] << 16 | (uint32_t)lb[3] << 24;
    if (len > sizeof msg || fread(buf, 1, sizeof buf, f) != sizeof buf ||
        fread(msg, 1, len, f) != len)
      die("bad case");
    if (n == cap)
    {
      cap = cap ? 2 * cap : 64;
      c = realloc(c, cap * sizeof *c);
      if (!c)
        die("oom");
    }
    c[n].pk = dup_of(buf, PK_LEN);
    c[n].sig = dup_of(buf + PK_LEN, SIG_LEN);
    c[n].msg = len ? dup_of(msg, len) : NULL;
    c[n].msglen = len;
    n++;
  }
  fclose(f);
  *count = n;
  return c;
}

static inline uint64_t now_ns(void)
{
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC_RAW, &ts);
  return (uint64_t)ts.tv_sec * 1000000000u + (uint64_t)ts.tv_nsec;
}

__attribute__((noinline)) static int one(const struct tcase *c)
{
  return mldsa44_verify(c->pk, c->msg, c->msglen, c->sig);
}

static int perf_open(uint64_t config, int group)
{
  struct perf_event_attr a;
  memset(&a, 0, sizeof a);
  a.type = PERF_TYPE_HARDWARE;
  a.size = sizeof a;
  a.config = config;
  a.disabled = group == -1;
  a.exclude_kernel = 1;
  a.exclude_hv = 1;
  a.read_format = PERF_FORMAT_GROUP;
  return (int)syscall(SYS_perf_event_open, &a, 0, -1, group, 0);
}

static int run(int argc, char **argv)
{
  size_t n, i;
  struct tcase *c;
  char expect[4096];
  long passes = strtol(argv[4], NULL, 10);
  int cpu = (int)strtol(argv[5], NULL, 10);
  FILE *e, *o;
  uint32_t *pc;
  uint64_t *pass;
  int64_t *cyc, *ins;
  int fd_c = -1, fd_i = -1, perr = 0;
  int32_t hdr[5];
  int64_t cs[2];
  struct rusage ru;
  long p;
  volatile int sink = 0;
  (void)argc;
  if (cpu >= 0)
  {
    cpu_set_t s;
    CPU_ZERO(&s);
    CPU_SET(cpu, &s);
    if (sched_setaffinity(0, sizeof s, &s) != 0)
      die("sched_setaffinity");
  }
  c = load(argv[2], &n);
  e = fopen(argv[3], "r");
  if (!e || !fgets(expect, sizeof expect, e) || strlen(expect) < n)
    die("expect");
  fclose(e);
  pc = calloc((size_t)passes * n, sizeof *pc);
  pass = calloc((size_t)passes, sizeof *pass);
  cyc = calloc((size_t)passes, sizeof *cyc);
  ins = calloc((size_t)passes, sizeof *ins);
  if (!pc || !pass || !cyc || !ins)
    die("oom");
  fd_c = perf_open(PERF_COUNT_HW_CPU_CYCLES, -1);
  if (fd_c < 0)
    perr = errno;
  else
  {
    fd_i = perf_open(PERF_COUNT_HW_INSTRUCTIONS, fd_c);
    if (fd_i < 0)
    {
      perr = errno;
      close(fd_c);
      fd_c = -1;
    }
  }
  hdr[0] = sched_getcpu();
  for (i = 0; i < n; i++)
  {
    int r = one(&c[i]);
    if (r != expect[i] - '0')
    {
      fprintf(stderr, "tbench: case %zu returned %d, expected %c\n", i, r,
              expect[i]);
      return 1;
    }
  }
  for (i = 0; i < n; i++)
    sink += one(&c[i]);
  for (p = 0; p < passes; p++)
  {
    uint64_t t0, t1;
    for (i = 0; i < n; i++)
    {
      t0 = now_ns();
      sink += one(&c[i]);
      t1 = now_ns();
      pc[(size_t)p * n + i] = (uint32_t)(t1 - t0);
    }
    if (fd_c >= 0)
    {
      ioctl(fd_c, PERF_EVENT_IOC_RESET, PERF_IOC_FLAG_GROUP);
      ioctl(fd_c, PERF_EVENT_IOC_ENABLE, PERF_IOC_FLAG_GROUP);
    }
    t0 = now_ns();
    for (i = 0; i < n; i++)
      sink += one(&c[i]);
    t1 = now_ns();
    pass[p] = t1 - t0;
    cyc[p] = ins[p] = -1;
    if (fd_c >= 0)
    {
      uint64_t v[3];
      ioctl(fd_c, PERF_EVENT_IOC_DISABLE, PERF_IOC_FLAG_GROUP);
      if (read(fd_c, v, sizeof v) == sizeof v && v[0] == 2)
      {
        cyc[p] = (int64_t)v[1];
        ins[p] = (int64_t)v[2];
      }
    }
  }
  hdr[1] = sched_getcpu();
  hdr[2] = perr;
  getrusage(RUSAGE_SELF, &ru);
  cs[0] = ru.ru_nvcsw;
  cs[1] = ru.ru_nivcsw;
  o = fopen(argv[6], "wb");
  if (!o)
    die("open out");
  {
    uint32_t h[2] = {(uint32_t)n, (uint32_t)passes};
    fwrite("TBN1", 1, 4, o);
    fwrite(h, sizeof h, 1, o);
    fwrite(hdr, sizeof(int32_t), 3, o);
    fwrite(cs, sizeof cs, 1, o);
    fwrite(pc, sizeof *pc, (size_t)passes * n, o);
    fwrite(pass, sizeof *pass, (size_t)passes, o);
    fwrite(cyc, sizeof *cyc, (size_t)passes, o);
    fwrite(ins, sizeof *ins, (size_t)passes, o);
  }
  if (fclose(o) != 0)
    die("write out");
  (void)sink;
  return 0;
}

static void clock_cost(const char *name, clockid_t id)
{
  struct timespec a, b;
  uint64_t t0, t1, minstep = UINT64_MAX;
  int k;
  const int N = 1000000;
  t0 = now_ns();
  for (k = 0; k < N; k++)
    clock_gettime(id, &a);
  t1 = now_ns();
  for (k = 0; k < 100000; k++)
  {
    uint64_t x, y;
    clock_gettime(id, &a);
    do
      clock_gettime(id, &b);
    while (b.tv_sec == a.tv_sec && b.tv_nsec == a.tv_nsec);
    x = (uint64_t)a.tv_sec * 1000000000u + (uint64_t)a.tv_nsec;
    y = (uint64_t)b.tv_sec * 1000000000u + (uint64_t)b.tv_nsec;
    if (y - x < minstep)
      minstep = y - x;
  }
  printf("\"%s\": {\"ns_per_call\": %.2f, \"min_step_ns\": %llu}, ", name,
         (double)(t1 - t0) / N, (unsigned long long)minstep);
}

static int timer(void)
{
  printf("{");
  clock_cost("MONOTONIC", CLOCK_MONOTONIC);
  clock_cost("MONOTONIC_RAW", CLOCK_MONOTONIC_RAW);
  clock_cost("REALTIME", CLOCK_REALTIME);
  clock_cost("THREAD_CPUTIME", CLOCK_THREAD_CPUTIME_ID);
  clock_cost("PROCESS_CPUTIME", CLOCK_PROCESS_CPUTIME_ID);
#if defined(__x86_64__)
  {
    uint64_t t0 = now_ns(), r0 = __rdtsc(), r1, t1;
    int k;
    unsigned aux;
    volatile uint64_t s = 0;
    for (k = 0; k < 1000000; k++)
      s += __rdtscp(&aux);
    t1 = now_ns();
    r1 = __rdtsc();
    printf("\"rdtscp\": {\"ns_per_call\": %.2f, \"tsc_ghz\": %.4f}, ",
           (double)(t1 - t0) / 1e6, (double)(r1 - r0) / (double)(t1 - t0));
  }
#endif
  printf("\"ok\": true}\n");
  return 0;
}

int main(int argc, char **argv)
{
  if (argc == 7 && strcmp(argv[1], "run") == 0)
    return run(argc, argv);
  if (argc == 2 && strcmp(argv[1], "timer") == 0)
    return timer();
  fprintf(stderr, "usage: tbench run <cases> <expect> <passes> <cpu> <out> | tbench timer\n");
  return 2;
}
