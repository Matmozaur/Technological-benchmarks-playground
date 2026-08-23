#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <pthread.h>

/* Shared algorithm constants so every language does identical work. */
static const uint64_t MUL = 6364136223846793005ULL;
#define MMBLOCK 64

static uint64_t task_loop(uint64_t n) {
    uint64_t acc = 1;
    for (uint64_t i = 0; i < n; i++) acc = acc * MUL + i;
    return acc;
}

static double task_matmul(long N) {
    double *A = malloc(sizeof(double) * N * N);
    double *B = malloc(sizeof(double) * N * N);
    double *C = calloc((size_t)N * N, sizeof(double));
    for (long i = 0; i < N; i++)
        for (long j = 0; j < N; j++) {
            A[i * N + j] = ((i * 7 + j * 13) % 100) / 10.0;
            B[i * N + j] = ((i * 3 + j * 17) % 100) / 10.0;
        }
    for (long i = 0; i < N; i++)
        for (long k = 0; k < N; k++) {
            double a = A[i * N + k];
            for (long j = 0; j < N; j++) C[i * N + j] += a * B[k * N + j];
        }
    double trace = 0.0;
    for (long i = 0; i < N; i++) trace += C[i * N + i];
    free(A); free(B); free(C);
    return trace;
}

typedef struct { uint64_t work; uint64_t seed; uint64_t result; } targ;

static void *worker(void *p) {
    targ *a = (targ *)p;
    uint64_t acc = 1 + a->seed;
    for (uint64_t i = 0; i < a->work; i++) acc = acc * MUL + i;
    a->result = acc;
    return NULL;
}

static uint64_t task_concurrency(long T, uint64_t work) {
    pthread_t *th = malloc(sizeof(pthread_t) * T);
    targ *args = malloc(sizeof(targ) * T);
    for (long t = 0; t < T; t++) {
        args[t].work = work; args[t].seed = (uint64_t)t; args[t].result = 0;
        pthread_create(&th[t], NULL, worker, &args[t]);
    }
    uint64_t total = 0;
    for (long t = 0; t < T; t++) { pthread_join(th[t], NULL); total += args[t].result; }
    free(th); free(args);
    return total;
}

static void task_string(uint64_t n) {
    size_t cap = 16, len = 0;
    char *s = malloc(cap);
    char tmp[8];
    for (uint64_t i = 0; i < n; i++) {
        int l = snprintf(tmp, sizeof(tmp), "%d", (int)(i % 100));
        if (len + (size_t)l + 1 > cap) { while (len + (size_t)l + 1 > cap) cap *= 2; s = realloc(s, cap); }
        memcpy(s + len, tmp, (size_t)l); len += (size_t)l;
    }
    uint32_t checksum = 0; uint64_t count7 = 0;
    for (size_t i = 0; i < len; i++) {
        checksum = checksum * 31u + (unsigned char)s[i];
        if (s[i] == '7') count7++;
    }
    printf("%zu %u %llu\n", len, checksum, (unsigned long long)count7);
    free(s);
}

/* --- Optimized, multi-threaded variants --- */

typedef struct { uint64_t lo, hi, result; } loop_arg;

static void *loop_opt_worker(void *p) {
    loop_arg *a = (loop_arg *)p;
    uint64_t a0 = 1, a1 = 2, a2 = 3, a3 = 4;
    uint64_t i = a->lo, len = a->hi - a->lo;
    uint64_t limit = a->lo + (len - len % 4);
    for (; i < limit; i += 4) {  /* 4 independent chains expose instruction-level parallelism */
        a0 = a0 * MUL + i;
        a1 = a1 * MUL + (i + 1);
        a2 = a2 * MUL + (i + 2);
        a3 = a3 * MUL + (i + 3);
    }
    for (; i < a->hi; i++) a0 = a0 * MUL + i;
    a->result = a0 + a1 + a2 + a3;
    return NULL;
}

static uint64_t task_loop_opt(uint64_t n, long T) {
    if (T < 1) T = 1;
    pthread_t *th = malloc(sizeof(pthread_t) * T);
    loop_arg *args = malloc(sizeof(loop_arg) * T);
    for (long t = 0; t < T; t++) {
        args[t].lo = ((uint64_t)t * n) / (uint64_t)T;
        args[t].hi = ((uint64_t)(t + 1) * n) / (uint64_t)T;
        args[t].result = 0;
        pthread_create(&th[t], NULL, loop_opt_worker, &args[t]);
    }
    uint64_t total = 0;
    for (long t = 0; t < T; t++) { pthread_join(th[t], NULL); total += args[t].result; }
    free(th); free(args);
    return total;
}

typedef struct { double *A, *B, *C; long N, rlo, rhi; } mm_arg;

static void *matmul_opt_worker(void *p) {
    mm_arg *m = (mm_arg *)p;
    long N = m->N;
    double *A = m->A, *B = m->B, *C = m->C;
    for (long ii = m->rlo; ii < m->rhi; ii += MMBLOCK) {
        long imax = ii + MMBLOCK < m->rhi ? ii + MMBLOCK : m->rhi;
        for (long kk = 0; kk < N; kk += MMBLOCK) {
            long kmax = kk + MMBLOCK < N ? kk + MMBLOCK : N;
            for (long jj = 0; jj < N; jj += MMBLOCK) {
                long jmax = jj + MMBLOCK < N ? jj + MMBLOCK : N;
                for (long i = ii; i < imax; i++)
                    for (long k = kk; k < kmax; k++) {
                        double a = A[i * N + k];
                        for (long j = jj; j < jmax; j++) C[i * N + j] += a * B[k * N + j];
                    }
            }
        }
    }
    return NULL;
}

static double task_matmul_opt(long N, long T) {
    if (T < 1) T = 1;
    if (T > N && N > 0) T = N;
    double *A = malloc(sizeof(double) * N * N);
    double *B = malloc(sizeof(double) * N * N);
    double *C = calloc((size_t)N * N, sizeof(double));
    for (long i = 0; i < N; i++)
        for (long j = 0; j < N; j++) {
            A[i * N + j] = ((i * 7 + j * 13) % 100) / 10.0;
            B[i * N + j] = ((i * 3 + j * 17) % 100) / 10.0;
        }
    pthread_t *th = malloc(sizeof(pthread_t) * T);
    mm_arg *args = malloc(sizeof(mm_arg) * T);
    for (long t = 0; t < T; t++) {
        args[t].A = A; args[t].B = B; args[t].C = C; args[t].N = N;
        args[t].rlo = (t * N) / T; args[t].rhi = ((t + 1) * N) / T;
        pthread_create(&th[t], NULL, matmul_opt_worker, &args[t]);
    }
    for (long t = 0; t < T; t++) pthread_join(th[t], NULL);
    double trace = 0.0;
    for (long i = 0; i < N; i++) trace += C[i * N + i];
    free(A); free(B); free(C); free(th); free(args);
    return trace;
}

int main(int argc, char **argv) {
    if (argc < 3) { fprintf(stderr, "usage: %s <task> <n> [m]\n", argv[0]); return 1; }
    const char *task = argv[1];
    uint64_t n = strtoull(argv[2], NULL, 10);
    uint64_t m = (argc > 3) ? strtoull(argv[3], NULL, 10) : 0;
    if (!strcmp(task, "loop")) printf("%llu\n", (unsigned long long)task_loop(n));
    else if (!strcmp(task, "loop_opt")) printf("%llu\n", (unsigned long long)task_loop_opt(n, (long)m));
    else if (!strcmp(task, "matmul")) printf("%.4f\n", task_matmul((long)n));
    else if (!strcmp(task, "matmul_opt")) printf("%.4f\n", task_matmul_opt((long)n, (long)m));
    else if (!strcmp(task, "concurrency")) printf("%llu\n", (unsigned long long)task_concurrency((long)n, m));
    else if (!strcmp(task, "string")) task_string(n);
    else { fprintf(stderr, "unknown task %s\n", task); return 1; }
    return 0;
}
