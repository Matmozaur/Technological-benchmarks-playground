public class Bench {
    static final long MUL = 6364136223846793005L;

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
            case "matmul": System.out.printf("%.4f%n", taskMatmul((int) n)); break;
            case "concurrency": System.out.println(taskConcurrency((int) n, m)); break;
            case "string": taskString(n); break;
            default: System.err.println("unknown task"); System.exit(1);
        }
    }
}
