import sys
import threading

MUL = 6364136223846793005
MASK64 = (1 << 64) - 1
MASK32 = (1 << 32) - 1


def task_loop(n):
    acc = 1
    for i in range(n):
        acc = (acc * MUL + i) & MASK64
    return acc


def task_matmul(N):
    A = [0.0] * (N * N)
    B = [0.0] * (N * N)
    C = [0.0] * (N * N)
    for i in range(N):
        for j in range(N):
            A[i * N + j] = ((i * 7 + j * 13) % 100) / 10.0
            B[i * N + j] = ((i * 3 + j * 17) % 100) / 10.0
    for i in range(N):
        ibase = i * N
        for k in range(N):
            a = A[ibase + k]
            kbase = k * N
            for j in range(N):
                C[ibase + j] += a * B[kbase + j]
    tr = 0.0
    for i in range(N):
        tr += C[i * N + i]
    return tr


def _worker(tid, work, out):
    acc = (1 + tid) & MASK64
    for i in range(work):
        acc = (acc * MUL + i) & MASK64
    out[tid] = acc


def task_concurrency(T, work):
    out = [0] * T
    threads = [threading.Thread(target=_worker, args=(t, work, out)) for t in range(T)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    total = 0
    for v in out:
        total = (total + v) & MASK64
    return total


def task_string(n):
    parts = []
    for i in range(n):
        parts.append(str(i % 100))
    s = "".join(parts)
    checksum = 0
    count7 = 0
    for c in s:
        checksum = (checksum * 31 + ord(c)) & MASK32
        if c == "7":
            count7 += 1
    print(f"{len(s)} {checksum} {count7}")


MMBLOCK = 64


# NOTE: CPython threads are serialised by the GIL for CPU-bound work, so these
# multi-threaded variants do not actually parallelise; they match the other
# languages' algorithm/checksum and honestly show the GIL's effect on timing.
def _loop_opt_worker(lo, hi, out, tid):
    a0, a1, a2, a3 = 1, 2, 3, 4
    length = hi - lo
    limit = lo + (length - length % 4)
    i = lo
    while i < limit:
        a0 = (a0 * MUL + i) & MASK64
        a1 = (a1 * MUL + (i + 1)) & MASK64
        a2 = (a2 * MUL + (i + 2)) & MASK64
        a3 = (a3 * MUL + (i + 3)) & MASK64
        i += 4
    while i < hi:
        a0 = (a0 * MUL + i) & MASK64
        i += 1
    out[tid] = (a0 + a1 + a2 + a3) & MASK64


def task_loop_opt(n, T):
    if T < 1:
        T = 1
    out = [0] * T
    threads = []
    for t in range(T):
        lo = t * n // T
        hi = (t + 1) * n // T
        threads.append(threading.Thread(target=_loop_opt_worker, args=(lo, hi, out, t)))
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    total = 0
    for v in out:
        total = (total + v) & MASK64
    return total


def _matmul_opt_worker(A, B, C, N, rlo, rhi):
    for ii in range(rlo, rhi, MMBLOCK):
        imax = min(ii + MMBLOCK, rhi)
        for kk in range(0, N, MMBLOCK):
            kmax = min(kk + MMBLOCK, N)
            for jj in range(0, N, MMBLOCK):
                jmax = min(jj + MMBLOCK, N)
                for i in range(ii, imax):
                    ibase = i * N
                    for k in range(kk, kmax):
                        a = A[ibase + k]
                        kbase = k * N
                        for j in range(jj, jmax):
                            C[ibase + j] += a * B[kbase + j]


def task_matmul_opt(N, T):
    if T < 1:
        T = 1
    if T > N and N > 0:
        T = N
    A = [0.0] * (N * N)
    B = [0.0] * (N * N)
    C = [0.0] * (N * N)
    for i in range(N):
        for j in range(N):
            A[i * N + j] = ((i * 7 + j * 13) % 100) / 10.0
            B[i * N + j] = ((i * 3 + j * 17) % 100) / 10.0
    threads = []
    for t in range(T):
        rlo = t * N // T
        rhi = (t + 1) * N // T
        threads.append(threading.Thread(target=_matmul_opt_worker, args=(A, B, C, N, rlo, rhi)))
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    tr = 0.0
    for i in range(N):
        tr += C[i * N + i]
    return tr


def main():
    if len(sys.argv) < 3:
        print("usage: bench.py <task> <n> [m]", file=sys.stderr)
        sys.exit(1)
    task = sys.argv[1]
    n = int(sys.argv[2])
    m = int(sys.argv[3]) if len(sys.argv) > 3 else 0
    if task == "loop":
        print(task_loop(n))
    elif task == "loop_opt":
        print(task_loop_opt(n, m))
    elif task == "matmul":
        print(f"{task_matmul(n):.4f}")
    elif task == "matmul_opt":
        print(f"{task_matmul_opt(n, m):.4f}")
    elif task == "concurrency":
        print(task_concurrency(n, m))
    elif task == "string":
        task_string(n)
    else:
        print("unknown task", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
