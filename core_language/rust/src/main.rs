use std::env;
use std::thread;

const MUL: u64 = 6364136223846793005;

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
        "matmul" => println!("{:.4}", task_matmul(n as usize)),
        "concurrency" => println!("{}", task_concurrency(n, m)),
        "string" => task_string(n),
        _ => {
            eprintln!("unknown task");
            std::process::exit(1);
        }
    }
}
