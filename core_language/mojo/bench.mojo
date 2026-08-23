# Mojo 1.0 implementation. Built with `mojo build` (see Dockerfile / Makefile).
from std.sys import argv

alias MUL: UInt64 = 6364136223846793005
alias MMBLOCK: Int = 64


def task_loop(n: UInt64) -> UInt64:
    var acc: UInt64 = 1
    for i in range(n):
        acc = acc * MUL + UInt64(i)
    return acc


def task_matmul(N: Int) -> Float64:
    var A = List[Float64]()
    var B = List[Float64]()
    var C = List[Float64]()
    A.reserve(N * N)
    B.reserve(N * N)
    C.reserve(N * N)
    for _ in range(N * N):
        A.append(0.0)
        B.append(0.0)
        C.append(0.0)
    for i in range(N):
        for j in range(N):
            A[i * N + j] = Float64((i * 7 + j * 13) % 100) / 10.0
            B[i * N + j] = Float64((i * 3 + j * 17) % 100) / 10.0
    for i in range(N):
        for k in range(N):
            var a = A[i * N + k]
            for j in range(N):
                C[i * N + j] += a * B[k * N + j]
    var tr: Float64 = 0.0
    for i in range(N):
        tr += C[i * N + i]
    return tr


def task_concurrency(T: Int, work: UInt64) -> UInt64:
    # NOTE: Mojo 1.0's slimmed stdlib does not expose a portable OS-thread /
    # parallelize primitive, so this runs the per-"thread" work sequentially.
    # The checksum matches the other languages; only the timing is single-threaded.
    var total: UInt64 = 0
    for t in range(T):
        var acc: UInt64 = 1 + UInt64(t)
        for i in range(work):
            acc = acc * MUL + UInt64(i)
        total = total + acc
    return total


def task_string(n: UInt64) raises:
    var s = String("")
    for i in range(n):
        s += String(i % 100)
    var checksum: UInt32 = 0
    var count7: UInt64 = 0
    var nbytes = s.byte_length()
    for i in range(nbytes):
        var c = ord(s[byte=i])
        checksum = checksum * 31 + UInt32(c)
        if c == 55:  # '7'
            count7 += 1
    print(nbytes, checksum, count7)


# --- Optimized variants ---
# Mojo 1.0's stdlib has no portable threading primitive, so these run
# single-threaded. They still apply the ILP unroll / cache blocking, and
# reproduce the same checksums as the other languages for a given thread count.
def task_loop_opt(n: UInt64, T: Int) -> UInt64:
    var tt = T
    if tt < 1:
        tt = 1
    var total: UInt64 = 0
    for t in range(tt):
        var lo = (UInt64(t) * n) // UInt64(tt)
        var hi = (UInt64(t + 1) * n) // UInt64(tt)
        var a0: UInt64 = 1
        var a1: UInt64 = 2
        var a2: UInt64 = 3
        var a3: UInt64 = 4
        var length = hi - lo
        var limit = lo + (length - length % UInt64(4))
        var i = lo
        while i < limit:
            a0 = a0 * MUL + i
            a1 = a1 * MUL + (i + 1)
            a2 = a2 * MUL + (i + 2)
            a3 = a3 * MUL + (i + 3)
            i += 4
        while i < hi:
            a0 = a0 * MUL + i
            i += 1
        total = total + a0 + a1 + a2 + a3
    return total


def task_matmul_opt(N: Int, T: Int) -> Float64:
    var A = List[Float64]()
    var B = List[Float64]()
    var C = List[Float64]()
    A.reserve(N * N)
    B.reserve(N * N)
    C.reserve(N * N)
    for _ in range(N * N):
        A.append(0.0)
        B.append(0.0)
        C.append(0.0)
    for i in range(N):
        for j in range(N):
            A[i * N + j] = Float64((i * 7 + j * 13) % 100) / 10.0
            B[i * N + j] = Float64((i * 3 + j * 17) % 100) / 10.0
    for ii in range(0, N, MMBLOCK):
        var imax = ii + MMBLOCK
        if imax > N:
            imax = N
        for kk in range(0, N, MMBLOCK):
            var kmax = kk + MMBLOCK
            if kmax > N:
                kmax = N
            for jj in range(0, N, MMBLOCK):
                var jmax = jj + MMBLOCK
                if jmax > N:
                    jmax = N
                for i in range(ii, imax):
                    for k in range(kk, kmax):
                        var a = A[i * N + k]
                        for j in range(jj, jmax):
                            C[i * N + j] += a * B[k * N + j]
    var tr: Float64 = 0.0
    for i in range(N):
        tr += C[i * N + i]
    return tr


def main() raises:
    var args = argv()
    if len(args) < 3:
        print("usage: bench <task> <n> [m]")
        return
    var task = String(args[1])
    var n = atol(String(args[2]))
    var m: Int = 0
    if len(args) > 3:
        m = atol(String(args[3]))
    if task == "loop":
        print(task_loop(UInt64(n)))
    elif task == "loop_opt":
        print(task_loop_opt(UInt64(n), m))
    elif task == "matmul":
        print(task_matmul(n))
    elif task == "matmul_opt":
        print(task_matmul_opt(n, m))
    elif task == "concurrency":
        print(task_concurrency(n, UInt64(m)))
    elif task == "string":
        task_string(UInt64(n))
    else:
        print("unknown task")
