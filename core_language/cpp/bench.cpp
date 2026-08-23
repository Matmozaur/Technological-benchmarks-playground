#include <cstdio>
#include <cstdint>
#include <cstdlib>
#include <string>
#include <vector>
#include <thread>
#include <algorithm>

static constexpr uint64_t MUL = 6364136223846793005ULL;
static constexpr long MMBLOCK = 64;

static uint64_t task_loop(uint64_t n) {
    uint64_t acc = 1;
    for (uint64_t i = 0; i < n; i++) acc = acc * MUL + i;
    return acc;
}

static double task_matmul(long N) {
    std::vector<double> A(N * N), B(N * N), C(N * N, 0.0);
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
    double tr = 0.0;
    for (long i = 0; i < N; i++) tr += C[i * N + i];
    return tr;
}

static uint64_t task_concurrency(long T, uint64_t work) {
    std::vector<std::thread> th;
    std::vector<uint64_t> res(T, 0);
    th.reserve(T);
    for (long t = 0; t < T; t++)
        th.emplace_back([&, t] {
            uint64_t acc = 1 + (uint64_t)t;
            for (uint64_t i = 0; i < work; i++) acc = acc * MUL + i;
            res[t] = acc;
        });
    uint64_t total = 0;
    for (long t = 0; t < T; t++) { th[t].join(); total += res[t]; }
    return total;
}

static void task_string(uint64_t n) {
    std::string s;
    s.reserve(n * 2);
    for (uint64_t i = 0; i < n; i++) s += std::to_string(i % 100);
    uint32_t checksum = 0; uint64_t count7 = 0;
    for (char c : s) {
        checksum = checksum * 31u + (unsigned char)c;
        if (c == '7') count7++;
    }
    printf("%zu %u %llu\n", s.size(), checksum, (unsigned long long)count7);
}

// --- Optimized, multi-threaded variants ---

static uint64_t task_loop_opt(uint64_t n, long T) {
    if (T < 1) T = 1;
    std::vector<std::thread> th;
    std::vector<uint64_t> res(T, 0);
    th.reserve(T);
    for (long t = 0; t < T; t++)
        th.emplace_back([&, t] {
            uint64_t lo = ((uint64_t)t * n) / (uint64_t)T;
            uint64_t hi = ((uint64_t)(t + 1) * n) / (uint64_t)T;
            uint64_t a0 = 1, a1 = 2, a2 = 3, a3 = 4;
            uint64_t i = lo, len = hi - lo, limit = lo + (len - len % 4);
            for (; i < limit; i += 4) {
                a0 = a0 * MUL + i;
                a1 = a1 * MUL + (i + 1);
                a2 = a2 * MUL + (i + 2);
                a3 = a3 * MUL + (i + 3);
            }
            for (; i < hi; i++) a0 = a0 * MUL + i;
            res[t] = a0 + a1 + a2 + a3;
        });
    uint64_t total = 0;
    for (long t = 0; t < T; t++) { th[t].join(); total += res[t]; }
    return total;
}

static double task_matmul_opt(long N, long T) {
    if (T < 1) T = 1;
    if (T > N && N > 0) T = N;
    std::vector<double> A(N * N), B(N * N), C(N * N, 0.0);
    for (long i = 0; i < N; i++)
        for (long j = 0; j < N; j++) {
            A[i * N + j] = ((i * 7 + j * 13) % 100) / 10.0;
            B[i * N + j] = ((i * 3 + j * 17) % 100) / 10.0;
        }
    std::vector<std::thread> th;
    th.reserve(T);
    for (long t = 0; t < T; t++) {
        long rlo = (t * N) / T, rhi = ((t + 1) * N) / T;
        th.emplace_back([&, rlo, rhi] {
            for (long ii = rlo; ii < rhi; ii += MMBLOCK) {
                long imax = std::min(ii + MMBLOCK, rhi);
                for (long kk = 0; kk < N; kk += MMBLOCK) {
                    long kmax = std::min(kk + MMBLOCK, N);
                    for (long jj = 0; jj < N; jj += MMBLOCK) {
                        long jmax = std::min(jj + MMBLOCK, N);
                        for (long i = ii; i < imax; i++)
                            for (long k = kk; k < kmax; k++) {
                                double a = A[i * N + k];
                                for (long j = jj; j < jmax; j++) C[i * N + j] += a * B[k * N + j];
                            }
                    }
                }
            }
        });
    }
    for (auto &t : th) t.join();
    double tr = 0.0;
    for (long i = 0; i < N; i++) tr += C[i * N + i];
    return tr;
}

int main(int argc, char **argv) {
    if (argc < 3) { fprintf(stderr, "usage: %s <task> <n> [m]\n", argv[0]); return 1; }
    std::string task = argv[1];
    uint64_t n = strtoull(argv[2], nullptr, 10);
    uint64_t m = (argc > 3) ? strtoull(argv[3], nullptr, 10) : 0;
    if (task == "loop") printf("%llu\n", (unsigned long long)task_loop(n));
    else if (task == "loop_opt") printf("%llu\n", (unsigned long long)task_loop_opt(n, (long)m));
    else if (task == "matmul") printf("%.4f\n", task_matmul((long)n));
    else if (task == "matmul_opt") printf("%.4f\n", task_matmul_opt((long)n, (long)m));
    else if (task == "concurrency") printf("%llu\n", (unsigned long long)task_concurrency((long)n, m));
    else if (task == "string") task_string(n);
    else { fprintf(stderr, "unknown task\n"); return 1; }
    return 0;
}
