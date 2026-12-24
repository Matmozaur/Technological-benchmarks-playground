"""Example subject for the {{TITLE}} suite — replace with real implementations.

CLI contract shared by every subject:  bench.py <task> <args...>
Prints a deterministic checksum on stdout so work cannot be optimised away and
`make check` can compare subjects.
"""
import sys

MASK64 = (1 << 64) - 1


def task_sum(n):
    acc = 0
    for i in range(n):
        acc = (acc + i * i) & MASK64
    return acc


def main():
    if len(sys.argv) < 3:
        print("usage: bench.py <task> <n>", file=sys.stderr)
        sys.exit(1)
    task, n = sys.argv[1], int(sys.argv[2])
    if task == "sum":
        print(task_sum(n))
    else:
        print(f"unknown task {task}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
