#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <pthread.h>

/* Shared algorithm constants so every language does identical work. */
static const uint64_t MUL = 6364136223846793005ULL;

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

int main(int argc, char **argv) {
    if (argc < 3) { fprintf(stderr, "usage: %s <task> <n> [m]\n", argv[0]); return 1; }
    const char *task = argv[1];
    uint64_t n = strtoull(argv[2], NULL, 10);
    uint64_t m = (argc > 3) ? strtoull(argv[3], NULL, 10) : 0;
    if (!strcmp(task, "loop")) printf("%llu\n", (unsigned long long)task_loop(n));
    else if (!strcmp(task, "matmul")) printf("%.4f\n", task_matmul((long)n));
    else if (!strcmp(task, "concurrency")) printf("%llu\n", (unsigned long long)task_concurrency((long)n, m));
    else if (!strcmp(task, "string")) task_string(n);
    else { fprintf(stderr, "unknown task %s\n", task); return 1; }
    return 0;
}
