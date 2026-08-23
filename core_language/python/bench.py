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


def main():
    if len(sys.argv) < 3:
        print("usage: bench.py <task> <n> [m]", file=sys.stderr)
        sys.exit(1)
    task = sys.argv[1]
    n = int(sys.argv[2])
    m = int(sys.argv[3]) if len(sys.argv) > 3 else 0
    if task == "loop":
        print(task_loop(n))
    elif task == "matmul":
        print(f"{task_matmul(n):.4f}")
    elif task == "concurrency":
        print(task_concurrency(n, m))
    elif task == "string":
        task_string(n)
    else:
        print("unknown task", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
