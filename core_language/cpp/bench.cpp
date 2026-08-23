#include <cstdio>
#include <cstdint>
#include <cstdlib>
#include <string>
#include <vector>
#include <thread>

static constexpr uint64_t MUL = 6364136223846793005ULL;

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

int main(int argc, char **argv) {
    if (argc < 3) { fprintf(stderr, "usage: %s <task> <n> [m]\n", argv[0]); return 1; }
    std::string task = argv[1];
    uint64_t n = strtoull(argv[2], nullptr, 10);
    uint64_t m = (argc > 3) ? strtoull(argv[3], nullptr, 10) : 0;
    if (task == "loop") printf("%llu\n", (unsigned long long)task_loop(n));
    else if (task == "matmul") printf("%.4f\n", task_matmul((long)n));
    else if (task == "concurrency") printf("%llu\n", (unsigned long long)task_concurrency((long)n, m));
    else if (task == "string") task_string(n);
    else { fprintf(stderr, "unknown task\n"); return 1; }
    return 0;
}
