package main

import (
	"fmt"
	"os"
	"strconv"
	"sync"
)

const MUL uint64 = 6364136223846793005

const mmBlock = 64

func taskLoop(n uint64) uint64 {
	var acc uint64 = 1
	for i := uint64(0); i < n; i++ {
		acc = acc*MUL + i
	}
	return acc
}

func taskMatmul(N int) float64 {
	A := make([]float64, N*N)
	B := make([]float64, N*N)
	C := make([]float64, N*N)
	for i := 0; i < N; i++ {
		for j := 0; j < N; j++ {
			A[i*N+j] = float64((i*7+j*13)%100) / 10.0
			B[i*N+j] = float64((i*3+j*17)%100) / 10.0
		}
	}
	for i := 0; i < N; i++ {
		for k := 0; k < N; k++ {
			a := A[i*N+k]
			for j := 0; j < N; j++ {
				C[i*N+j] += a * B[k*N+j]
			}
		}
	}
	tr := 0.0
	for i := 0; i < N; i++ {
		tr += C[i*N+i]
	}
	return tr
}

func taskConcurrency(T int, work uint64) uint64 {
	results := make([]uint64, T)
	var wg sync.WaitGroup
	wg.Add(T)
	for t := 0; t < T; t++ {
		go func(tid int) {
			defer wg.Done()
			acc := uint64(1 + tid)
			for i := uint64(0); i < work; i++ {
				acc = acc*MUL + i
			}
			results[tid] = acc
		}(t)
	}
	wg.Wait()
	var total uint64
	for _, r := range results {
		total += r
	}
	return total
}

func taskString(n uint64) {
	var sb []byte
	for i := uint64(0); i < n; i++ {
		sb = strconv.AppendUint(sb, i%100, 10)
	}
	var checksum uint32
	var count7 uint64
	for _, c := range sb {
		checksum = checksum*31 + uint32(c)
		if c == '7' {
			count7++
		}
	}
	fmt.Printf("%d %d %d\n", len(sb), checksum, count7)
}

// --- Optimized, multi-threaded variants ---

func taskLoopOpt(n uint64, T int) uint64 {
	if T < 1 {
		T = 1
	}
	results := make([]uint64, T)
	var wg sync.WaitGroup
	wg.Add(T)
	for t := 0; t < T; t++ {
		go func(tid int) {
			defer wg.Done()
			lo := uint64(tid) * n / uint64(T)
			hi := uint64(tid+1) * n / uint64(T)
			a0, a1, a2, a3 := uint64(1), uint64(2), uint64(3), uint64(4)
			length := hi - lo
			limit := lo + (length - length%4)
			i := lo
			for ; i < limit; i += 4 {
				a0 = a0*MUL + i
				a1 = a1*MUL + (i + 1)
				a2 = a2*MUL + (i + 2)
				a3 = a3*MUL + (i + 3)
			}
			for ; i < hi; i++ {
				a0 = a0*MUL + i
			}
			results[tid] = a0 + a1 + a2 + a3
		}(t)
	}
	wg.Wait()
	var total uint64
	for _, r := range results {
		total += r
	}
	return total
}

func taskMatmulOpt(N, T int) float64 {
	if T < 1 {
		T = 1
	}
	if T > N && N > 0 {
		T = N
	}
	A := make([]float64, N*N)
	B := make([]float64, N*N)
	C := make([]float64, N*N)
	for i := 0; i < N; i++ {
		for j := 0; j < N; j++ {
			A[i*N+j] = float64((i*7+j*13)%100) / 10.0
			B[i*N+j] = float64((i*3+j*17)%100) / 10.0
		}
	}
	var wg sync.WaitGroup
	wg.Add(T)
	for t := 0; t < T; t++ {
		go func(tid int) {
			defer wg.Done()
			rlo := tid * N / T
			rhi := (tid + 1) * N / T
			for ii := rlo; ii < rhi; ii += mmBlock {
				imax := ii + mmBlock
				if imax > rhi {
					imax = rhi
				}
				for kk := 0; kk < N; kk += mmBlock {
					kmax := kk + mmBlock
					if kmax > N {
						kmax = N
					}
					for jj := 0; jj < N; jj += mmBlock {
						jmax := jj + mmBlock
						if jmax > N {
							jmax = N
						}
						for i := ii; i < imax; i++ {
							for k := kk; k < kmax; k++ {
								a := A[i*N+k]
								for j := jj; j < jmax; j++ {
									C[i*N+j] += a * B[k*N+j]
								}
							}
						}
					}
				}
			}
		}(t)
	}
	wg.Wait()
	tr := 0.0
	for i := 0; i < N; i++ {
		tr += C[i*N+i]
	}
	return tr
}

func main() {
	if len(os.Args) < 3 {
		fmt.Fprintln(os.Stderr, "usage: go_bench <task> <n> [m]")
		os.Exit(1)
	}
	task := os.Args[1]
	n, _ := strconv.ParseUint(os.Args[2], 10, 64)
	var m uint64
	if len(os.Args) > 3 {
		m, _ = strconv.ParseUint(os.Args[3], 10, 64)
	}
	switch task {
	case "loop":
		fmt.Println(taskLoop(n))
	case "loop_opt":
		fmt.Println(taskLoopOpt(n, int(m)))
	case "matmul":
		fmt.Printf("%.4f\n", taskMatmul(int(n)))
	case "matmul_opt":
		fmt.Printf("%.4f\n", taskMatmulOpt(int(n), int(m)))
	case "concurrency":
		fmt.Println(taskConcurrency(int(n), m))
	case "string":
		taskString(n)
	default:
		fmt.Fprintln(os.Stderr, "unknown task")
		os.Exit(1)
	}
}
