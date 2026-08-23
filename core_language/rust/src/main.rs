use std::env;
use std::thread;

const MUL: u64 = 6364136223846793005;
const MMBLOCK: usize = 64;

fn task_loop(n: u64) -> u64 {
    let mut acc: u64 = 1;
    for i in 0..n {
        acc = acc.wrapping_mul(MUL).wrapping_add(i);
    }
    acc
}

fn task_matmul(n: usize) -> f64 {
    let mut a = vec![0.0f64; n * n];
    let mut b = vec![0.0f64; n * n];
    let mut c = vec![0.0f64; n * n];
    for i in 0..n {
        for j in 0..n {
            a[i * n + j] = ((i * 7 + j * 13) % 100) as f64 / 10.0;
            b[i * n + j] = ((i * 3 + j * 17) % 100) as f64 / 10.0;
        }
    }
    for i in 0..n {
        for k in 0..n {
            let av = a[i * n + k];
            for j in 0..n {
                c[i * n + j] += av * b[k * n + j];
            }
        }
    }
    let mut tr = 0.0;
    for i in 0..n {
        tr += c[i * n + i];
    }
    tr
}

fn task_concurrency(t: u64, work: u64) -> u64 {
    let mut handles = Vec::new();
    for tid in 0..t {
        handles.push(thread::spawn(move || {
            let mut acc: u64 = 1 + tid;
            for i in 0..work {
                acc = acc.wrapping_mul(MUL).wrapping_add(i);
            }
            acc
        }));
    }
    let mut total: u64 = 0;
    for h in handles {
        total = total.wrapping_add(h.join().unwrap());
    }
    total
}

fn task_string(n: u64) {
    let mut s = String::with_capacity((n * 2) as usize);
    for i in 0..n {
        s.push_str(&(i % 100).to_string());
    }
    let mut checksum: u32 = 0;
    let mut count7: u64 = 0;
    for c in s.bytes() {
        checksum = checksum.wrapping_mul(31).wrapping_add(c as u32);
        if c == b'7' {
            count7 += 1;
        }
    }
    println!("{} {} {}", s.len(), checksum, count7);
}

// --- Optimized, multi-threaded variants ---

fn task_loop_opt(n: u64, t: u64) -> u64 {
    let t = t.max(1);
    let mut handles = Vec::new();
    for tid in 0..t {
        let lo = tid * n / t;
        let hi = (tid + 1) * n / t;
        handles.push(thread::spawn(move || {
            let (mut a0, mut a1, mut a2, mut a3): (u64, u64, u64, u64) = (1, 2, 3, 4);
            let len = hi - lo;
            let limit = lo + (len - len % 4);
            let mut i = lo;
            while i < limit {
                a0 = a0.wrapping_mul(MUL).wrapping_add(i);
                a1 = a1.wrapping_mul(MUL).wrapping_add(i + 1);
                a2 = a2.wrapping_mul(MUL).wrapping_add(i + 2);
                a3 = a3.wrapping_mul(MUL).wrapping_add(i + 3);
                i += 4;
            }
            while i < hi {
                a0 = a0.wrapping_mul(MUL).wrapping_add(i);
                i += 1;
            }
            a0.wrapping_add(a1).wrapping_add(a2).wrapping_add(a3)
        }));
    }
    let mut total: u64 = 0;
    for h in handles {
        total = total.wrapping_add(h.join().unwrap());
    }
    total
}

fn task_matmul_opt(n: usize, t: usize) -> f64 {
    let t = t.max(1).min(n.max(1));
    let mut a = vec![0.0f64; n * n];
    let mut b = vec![0.0f64; n * n];
    let mut c = vec![0.0f64; n * n];
    for i in 0..n {
        for j in 0..n {
            a[i * n + j] = ((i * 7 + j * 13) % 100) as f64 / 10.0;
            b[i * n + j] = ((i * 3 + j * 17) % 100) as f64 / 10.0;
        }
    }
    let a = &a;
    let b = &b;
    // Split C into contiguous row bands so threads write disjoint memory.
    let rows_per: Vec<usize> = (0..t).map(|tid| (tid + 1) * n / t - tid * n / t).collect();
    thread::scope(|scope| {
        let mut rest = c.as_mut_slice();
        let mut row0 = 0usize;
        for &rows in &rows_per {
            let (band, tail) = rest.split_at_mut(rows * n);
            rest = tail;
            let base = row0;
            row0 += rows;
            scope.spawn(move || {
                for bi in (0..rows).step_by(MMBLOCK) {
                    let imax = (bi + MMBLOCK).min(rows);
                    for kk in (0..n).step_by(MMBLOCK) {
                        let kmax = (kk + MMBLOCK).min(n);
                        for jj in (0..n).step_by(MMBLOCK) {
                            let jmax = (jj + MMBLOCK).min(n);
                            for i in bi..imax {
                                let arow = (base + i) * n;
                                for k in kk..kmax {
                                    let av = a[arow + k];
                                    let brow = k * n;
                                    for j in jj..jmax {
                                        band[i * n + j] += av * b[brow + j];
                                    }
                                }
                            }
                        }
                    }
                }
            });
        }
    });
    let mut tr = 0.0;
    for i in 0..n {
        tr += c[i * n + i];
    }
    tr
}

fn main() {
    let args: Vec<String> = env::args().collect();
    if args.len() < 3 {
        eprintln!("usage: rust_bench <task> <n> [m]");
        std::process::exit(1);
    }
    let task = &args[1];
    let n: u64 = args[2].parse().unwrap();
    let m: u64 = if args.len() > 3 { args[3].parse().unwrap() } else { 0 };
    match task.as_str() {
        "loop" => println!("{}", task_loop(n)),
        "loop_opt" => println!("{}", task_loop_opt(n, m)),
        "matmul" => println!("{:.4}", task_matmul(n as usize)),
        "matmul_opt" => println!("{:.4}", task_matmul_opt(n as usize, m as usize)),
        "concurrency" => println!("{}", task_concurrency(n, m)),
        "string" => task_string(n),
        _ => {
            eprintln!("unknown task");
            std::process::exit(1);
        }
    }
}
