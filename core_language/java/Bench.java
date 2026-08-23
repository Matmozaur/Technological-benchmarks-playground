public class Bench {
    static final long MUL = 6364136223846793005L;
    static final int MMBLOCK = 64;

    static long taskLoop(long n) {
        long acc = 1;
        for (long i = 0; i < n; i++) acc = acc * MUL + i;
        return acc;
    }

    static double taskMatmul(int N) {
        double[] A = new double[N * N], B = new double[N * N], C = new double[N * N];
        for (int i = 0; i < N; i++)
            for (int j = 0; j < N; j++) {
                A[i * N + j] = ((i * 7 + j * 13) % 100) / 10.0;
                B[i * N + j] = ((i * 3 + j * 17) % 100) / 10.0;
            }
        for (int i = 0; i < N; i++)
            for (int k = 0; k < N; k++) {
                double a = A[i * N + k];
                for (int j = 0; j < N; j++) C[i * N + j] += a * B[k * N + j];
            }
        double tr = 0;
        for (int i = 0; i < N; i++) tr += C[i * N + i];
        return tr;
    }

    static long taskConcurrency(int T, long work) throws InterruptedException {
        Thread[] th = new Thread[T];
        long[] res = new long[T];
        for (int t = 0; t < T; t++) {
            final int tid = t;
            th[t] = new Thread(() -> {
                long acc = 1 + tid;
                for (long i = 0; i < work; i++) acc = acc * MUL + i;
                res[tid] = acc;
            });
            th[t].start();
        }
        long total = 0;
        for (int t = 0; t < T; t++) { th[t].join(); total += res[t]; }
        return total;
    }

    static void taskString(long n) {
        StringBuilder sb = new StringBuilder();
        for (long i = 0; i < n; i++) sb.append(i % 100);
        String s = sb.toString();
        int checksum = 0;
        long count7 = 0;
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            checksum = checksum * 31 + c;
            if (c == '7') count7++;
        }
        System.out.println(s.length() + " " + (checksum & 0xFFFFFFFFL) + " " + count7);
    }

    // --- Optimized, multi-threaded variants ---

    static long taskLoopOpt(long n, int T) throws InterruptedException {
        if (T < 1) T = 1;
        Thread[] th = new Thread[T];
        long[] res = new long[T];
        for (int t = 0; t < T; t++) {
            final int tid = t;
            final int nt = T;
            th[t] = new Thread(() -> {
                long lo = (long) tid * n / nt;
                long hi = (long) (tid + 1) * n / nt;
                long a0 = 1, a1 = 2, a2 = 3, a3 = 4;
                long len = hi - lo, limit = lo + (len - len % 4);
                long i = lo;
                for (; i < limit; i += 4) {
                    a0 = a0 * MUL + i;
                    a1 = a1 * MUL + (i + 1);
                    a2 = a2 * MUL + (i + 2);
                    a3 = a3 * MUL + (i + 3);
                }
                for (; i < hi; i++) a0 = a0 * MUL + i;
                res[tid] = a0 + a1 + a2 + a3;
            });
            th[t].start();
        }
        long total = 0;
        for (int t = 0; t < T; t++) { th[t].join(); total += res[t]; }
        return total;
    }

    static double taskMatmulOpt(int N, int T) throws InterruptedException {
        if (T < 1) T = 1;
        if (T > N && N > 0) T = N;
        double[] A = new double[N * N], B = new double[N * N], C = new double[N * N];
        for (int i = 0; i < N; i++)
            for (int j = 0; j < N; j++) {
                A[i * N + j] = ((i * 7 + j * 13) % 100) / 10.0;
                B[i * N + j] = ((i * 3 + j * 17) % 100) / 10.0;
            }
        Thread[] th = new Thread[T];
        for (int t = 0; t < T; t++) {
            final int rlo = t * N / T;
            final int rhi = (t + 1) * N / T;
            th[t] = new Thread(() -> {
                for (int ii = rlo; ii < rhi; ii += MMBLOCK) {
                    int imax = Math.min(ii + MMBLOCK, rhi);
                    for (int kk = 0; kk < N; kk += MMBLOCK) {
                        int kmax = Math.min(kk + MMBLOCK, N);
                        for (int jj = 0; jj < N; jj += MMBLOCK) {
                            int jmax = Math.min(jj + MMBLOCK, N);
                            for (int i = ii; i < imax; i++)
                                for (int k = kk; k < kmax; k++) {
                                    double a = A[i * N + k];
                                    for (int j = jj; j < jmax; j++) C[i * N + j] += a * B[k * N + j];
                                }
                        }
                    }
                }
            });
            th[t].start();
        }
        for (int t = 0; t < T; t++) th[t].join();
        double tr = 0;
        for (int i = 0; i < N; i++) tr += C[i * N + i];
        return tr;
    }

    public static void main(String[] args) throws InterruptedException {
        if (args.length < 2) {
            System.err.println("usage: Bench <task> <n> [m]");
            System.exit(1);
        }
        String task = args[0];
        long n = Long.parseLong(args[1]);
        long m = args.length > 2 ? Long.parseLong(args[2]) : 0;
        switch (task) {
            case "loop": System.out.println(taskLoop(n)); break;
            case "loop_opt": System.out.println(taskLoopOpt(n, (int) m)); break;
            case "matmul": System.out.printf("%.4f%n", taskMatmul((int) n)); break;
            case "matmul_opt": System.out.printf("%.4f%n", taskMatmulOpt((int) n, (int) m)); break;
            case "concurrency": System.out.println(taskConcurrency((int) n, m)); break;
            case "string": taskString(n); break;
            default: System.err.println("unknown task"); System.exit(1);
        }
    }
}
