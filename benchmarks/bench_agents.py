import os
import sys
import time
import threading
import statistics
from typing import Callable, Any

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from cpu_clockwork import CorePinnedWorkerPool, AffinityManager, get_available_cores


def cpu_intensive_task(n: int) -> int:
    """CPU集約的なタスク"""
    result = 0
    for i in range(n):
        result += i * i
    return result


def measure_latency(func: Callable[[], Any], iterations: int = 100) -> tuple[float, float, float]:
    """
    関数実行のレイテンシを測定（ミリ秒）
    
    Returns
    -------
    tuple : (min, mean, max) ミリ秒単位
    """
    times = []
    for _ in range(iterations):
        start = time.perf_counter()
        func()
        elapsed = (time.perf_counter() - start) * 1000
        times.append(elapsed)
    
    return min(times), statistics.mean(times), max(times)


def measure_context_switches() -> int:
    """
    現プロセスのコンテキストスイッチ数を読取（Linuxのみ）
    
    Returns
    -------
    int : コンテキストスイッチ数、取得不可なら -1
    """
    try:
        with open(f"/proc/{os.getpid()}/status", "r") as f:
            for line in f:
                if line.startswith("voluntary_ctxt_switches:"):
                    return int(line.split()[1])
    except (FileNotFoundError, IOError, ValueError):
        return -1


def bench_standard_execution():
    """標準実行（アフィニティなし）のベンチマーク"""
    print("\n" + "="*70)
    print("BENCHMARK: Standard Execution (No CPU Affinity)")
    print("="*70)
    
    available_cores = get_available_cores()
    num_workers = min(4, len(available_cores))
    
    print(f"Available cores: {sorted(available_cores.ids)}")
    print(f"Worker count: {num_workers}")
    
    pool = CorePinnedWorkerPool(
        num_workers=num_workers,
        pin_cores=False,
        reserved_cores=set()
    )
    
    # ウォームアップ
    for _ in range(10):
        pool.submit(cpu_intensive_task, 100000)
    
    cs_before = measure_context_switches()
    
    # メインベンチマーク
    start_time = time.perf_counter()
    futures = []
    for i in range(50):
        future = pool.submit(cpu_intensive_task, 1000000)
        futures.append(future)
    
    results = [f.result() for f in futures]
    elapsed_total = time.perf_counter() - start_time
    
    cs_after = measure_context_switches()
    
    print(f"Total time: {elapsed_total:.3f}s")
    print(f"Results count: {len(results)}")
    if cs_before >= 0 and cs_after >= 0:
        print(f"Context switches: {cs_after - cs_before}")
    else:
        print(f"Context switches: N/A (not on Linux)")
    
    pool.shutdown()
    
    return elapsed_total, (cs_after - cs_before) if (cs_before >= 0 and cs_after >= 0) else -1


def bench_core_pinned_execution():
    """コアピン留め実行のベンチマーク"""
    print("\n" + "="*70)
    print("BENCHMARK: Core-Pinned Execution")
    print("="*70)
    
    available_cores = get_available_cores()
    num_workers = min(4, len(available_cores))
    
    print(f"Available cores: {sorted(available_cores.ids)}")
    print(f"Worker count: {num_workers}")
    print(f"Pinning enabled: True")
    
    pool = CorePinnedWorkerPool(
        num_workers=num_workers,
        pin_cores=True,
        reserved_cores=set()
    )
    
    # ウォームアップ
    for _ in range(10):
        pool.submit(cpu_intensive_task, 100000)
    
    cs_before = measure_context_switches()
    
    # メインベンチマーク
    start_time = time.perf_counter()
    futures = []
    for i in range(50):
        future = pool.submit(cpu_intensive_task, 1000000)
        futures.append(future)
    
    results = [f.result() for f in futures]
    elapsed_total = time.perf_counter() - start_time
    
    cs_after = measure_context_switches()
    
    print(f"Total time: {elapsed_total:.3f}s")
    print(f"Results count: {len(results)}")
    if cs_before >= 0 and cs_after >= 0:
        print(f"Context switches: {cs_after - cs_before}")
    else:
        print(f"Context switches: N/A (not on Linux)")
    
    pool.shutdown()
    
    return elapsed_total, (cs_after - cs_before) if (cs_before >= 0 and cs_after >= 0) else -1


def bench_latency_comparison():
    """レイテンシ比較ベンチマーク"""
    print("\n" + "="*70)
    print("BENCHMARK: Latency Comparison (Task Submission)")
    print("="*70)
    
    available_cores = get_available_cores()
    num_workers = min(4, len(available_cores))
    
    # 標準実行
    print("\nStandard Execution Latency:")
    pool_std = CorePinnedWorkerPool(
        num_workers=num_workers,
        pin_cores=False,
        reserved_cores=set()
    )
    
    def submit_task_std():
        f = pool_std.submit(cpu_intensive_task, 100000)
        f.result()
    
    lat_min, lat_mean, lat_max = measure_latency(submit_task_std, iterations=100)
    print(f"  Min:  {lat_min:.3f} ms")
    print(f"  Mean: {lat_mean:.3f} ms")
    print(f"  Max:  {lat_max:.3f} ms")
    pool_std.shutdown()
    
    # コアピン留め実行
    print("\nCore-Pinned Execution Latency:")
    pool_pinned = CorePinnedWorkerPool(
        num_workers=num_workers,
        pin_cores=True,
        reserved_cores=set()
    )
    
    def submit_task_pinned():
        f = pool_pinned.submit(cpu_intensive_task, 100000)
        f.result()
    
    lat_min_p, lat_mean_p, lat_max_p = measure_latency(submit_task_pinned, iterations=100)
    print(f"  Min:  {lat_min_p:.3f} ms")
    print(f"  Mean: {lat_mean_p:.3f} ms")
    print(f"  Max:  {lat_max_p:.3f} ms")
    pool_pinned.shutdown()
    
    # 改善率
    improvement = ((lat_mean - lat_mean_p) / lat_mean) * 100 if lat_mean > 0 else 0
    print(f"\nLatency Improvement: {improvement:.1f}%")


def bench_throughput_scaling():
    """スループット スケーリング ベンチマーク"""
    print("\n" + "="*70)
    print("BENCHMARK: Throughput Scaling")
    print("="*70)
    
    available_cores = get_available_cores()
    
    worker_counts = [1, 2, 4, min(8, len(available_cores))]
    
    print(f"Available cores: {len(available_cores)}")
    print("\nWorker Count | Standard (ops/s) | Pinned (ops/s) | Improvement")
    print("-" * 65)
    
    for num_workers in worker_counts:
        # 標準実行
        pool_std = CorePinnedWorkerPool(
            num_workers=num_workers,
            pin_cores=False,
            reserved_cores=set()
        )
        
        start = time.perf_counter()
        futures_std = []
        for _ in range(50):
            f = pool_std.submit(cpu_intensive_task, 500000)
            futures_std.append(f)
        
        for f in futures_std:
            f.result()
        elapsed_std = time.perf_counter() - start
        throughput_std = 50 / elapsed_std
        pool_std.shutdown()
        
        # コアピン留め実行
        pool_pinned = CorePinnedWorkerPool(
            num_workers=num_workers,
            pin_cores=True,
            reserved_cores=set()
        )
        
        start = time.perf_counter()
        futures_pinned = []
        for _ in range(50):
            f = pool_pinned.submit(cpu_intensive_task, 500000)
            futures_pinned.append(f)
        
        for f in futures_pinned:
            f.result()
        elapsed_pinned = time.perf_counter() - start
        throughput_pinned = 50 / elapsed_pinned
        pool_pinned.shutdown()
        
        improvement = ((throughput_pinned - throughput_std) / throughput_std) * 100
        print(f"{num_workers:12d} | {throughput_std:15.2f} | {throughput_pinned:14.2f} | {improvement:9.1f}%")


def main():
    print("\n" + "#"*70)
    print("# CPU-CLOCKWORK BENCHMARK SUITE")
    print("#"*70)
    
    try:
        time_std, cs_std = bench_standard_execution()
        time_pinned, cs_pinned = bench_core_pinned_execution()
        
        print("\n" + "="*70)
        print("SUMMARY: Standard vs Core-Pinned")
        print("="*70)
        print(f"Standard execution:   {time_std:.3f}s")
        print(f"Core-pinned execution: {time_pinned:.3f}s")
        improvement = ((time_std - time_pinned) / time_std) * 100
        print(f"Time Improvement:     {improvement:.1f}%")
        
        if cs_std >= 0 and cs_pinned >= 0:
            print(f"\nContext Switches (Standard):    {cs_std}")
            print(f"Context Switches (Pinned):      {cs_pinned}")
            cs_reduction = ((cs_std - cs_pinned) / cs_std) * 100 if cs_std > 0 else 0
            print(f"Context Switch Reduction:       {cs_reduction:.1f}%")
        
        bench_latency_comparison()
        bench_throughput_scaling()
        
    except Exception as e:
        print(f"\nBenchmark error: {e}", file=sys.stderr)
        import traceback
        traceback.print_exc()
        sys.exit(1)
    
    print("\n" + "#"*70)
    print("# BENCHMARK COMPLETE")
    print("#"*70 + "\n")


if __name__ == "__main__":
    main()
