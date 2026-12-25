import unittest
import os
import sys
import threading
import time
from concurrent.futures import Future
from unittest.mock import patch, MagicMock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from cpu_clockwork import (
    CorePinnedWorkerPool,
    SafetyBrake,
    AffinityManager,
    get_available_cores,
)
from cpu_clockwork.affinity import CoreSet, _validate_core_ids


class TestGetAvailableCores(unittest.TestCase):
    """get_available_cores テストスイート"""
    
    def test_returns_coreset(self):
        """返却値が CoreSet 型であること"""
        result = get_available_cores()
        self.assertIsInstance(result, CoreSet)
    
    def test_contains_at_least_one_core(self):
        """最低1つのコアが含まれること"""
        result = get_available_cores()
        self.assertGreaterEqual(len(result), 1)
    
    def test_core_ids_are_integers(self):
        """全てのコアIDが整数であること"""
        result = get_available_cores()
        for core_id in result.ids:
            self.assertIsInstance(core_id, int)
    
    def test_core_ids_are_non_negative(self):
        """全てのコアIDが非負であること"""
        result = get_available_cores()
        for core_id in result.ids:
            self.assertGreaterEqual(core_id, 0)
    
    def test_coreset_is_deterministic(self):
        """複数回呼び出しで同じ結果が得られること"""
        result1 = get_available_cores()
        result2 = get_available_cores()
        self.assertEqual(result1.ids, result2.ids)


class TestCoreSet(unittest.TestCase):
    """CoreSet クラステスト"""
    
    def test_coreset_creation(self):
        """CoreSet の作成が可能であること"""
        cs = CoreSet(ids=frozenset([0, 1, 2]))
        self.assertEqual(len(cs), 3)
    
    def test_coreset_immutable(self):
        """CoreSet が不変であること"""
        cs = CoreSet(ids=frozenset([0, 1, 2]))
        with self.assertRaises(AttributeError):
            cs.ids = frozenset([0, 1])
    
    def test_coreset_contains(self):
        """in 演算子が機能すること"""
        cs = CoreSet(ids=frozenset([0, 1, 2]))
        self.assertIn(0, cs)
        self.assertIn(1, cs)
        self.assertNotIn(5, cs)
    
    def test_coreset_to_set(self):
        """to_set() で set 型に変換できること"""
        cs = CoreSet(ids=frozenset([0, 1, 2]))
        result = cs.to_set()
        self.assertIsInstance(result, set)
        self.assertEqual(result, {0, 1, 2})
    
    def test_coreset_repr(self):
        """repr が妥当な文字列を返すこと"""
        cs = CoreSet(ids=frozenset([0, 1]))
        repr_str = repr(cs)
        self.assertIn("CoreSet", repr_str)


class TestValidateCoreIds(unittest.TestCase):
    """_validate_core_ids テスト"""
    
    def test_validate_valid_cores(self):
        """有効なコアIDは例外を発生させないこと"""
        available = CoreSet(ids=frozenset([0, 1, 2, 3]))
        try:
            _validate_core_ids({0, 1}, available)
        except ValueError:
            self.fail("_validate_core_ids raised ValueError unexpectedly")
    
    def test_validate_invalid_cores(self):
        """無効なコアIDで ValueError を発生させること"""
        available = CoreSet(ids=frozenset([0, 1, 2]))
        with self.assertRaises(ValueError):
            _validate_core_ids({0, 5}, available)
    
    def test_validate_empty_cores(self):
        """空のコアセットは妥当であること"""
        available = CoreSet(ids=frozenset([0, 1, 2]))
        try:
            _validate_core_ids(set(), available)
        except ValueError:
            self.fail("_validate_core_ids raised ValueError for empty set")


class TestAffinityManager(unittest.TestCase):
    """AffinityManager クラステスト"""
    
    def test_affinitymanager_creation(self):
        """AffinityManager の作成が可能であること"""
        am = AffinityManager()
        self.assertIsNotNone(am)
    
    def test_available_cores_property(self):
        """available プロパティが CoreSet を返すこと"""
        am = AffinityManager()
        result = am.available
        self.assertIsInstance(result, CoreSet)
        self.assertGreater(len(result), 0)
    
    def test_reserved_cores_property(self):
        """reserved プロパティが frozenset を返すこと"""
        am = AffinityManager(reserved_cores={0})
        result = am.reserved
        self.assertIsInstance(result, frozenset)
        self.assertIn(0, result)
    
    def test_worker_cores_property(self):
        """worker_cores プロパティが frozenset を返すこと"""
        am = AffinityManager(reserved_cores={0})
        result = am.worker_cores
        self.assertIsInstance(result, frozenset)
        self.assertNotIn(0, result)
    
    def test_reserved_cores_excluded_from_workers(self):
        """予約コアはワーカーコアから除外されること"""
        am = AffinityManager(reserved_cores={0, 1})
        for core in am.reserved:
            self.assertNotIn(core, am.worker_cores)
    
    def test_pin_process_with_valid_cores(self):
        """有効なコアへのピン留めが成功すること（またはスキップされること）"""
        am = AffinityManager()
        worker_cores = list(am.worker_cores)
        if len(worker_cores) > 0:
            try:
                result = am.pin_process(0, {worker_cores[0]})
                self.assertIsInstance(result, bool)
            except PermissionError:
                pass
    
    def test_pin_process_with_reserved_cores_fails(self):
        """予約コアへのピン留めが ValueError を発生させること"""
        am = AffinityManager(reserved_cores={0})
        with self.assertRaises(ValueError):
            am.pin_process(0, {0})
    
    def test_pin_process_with_invalid_cores_fails(self):
        """範囲外コアへのピン留めが ValueError を発生させること"""
        am = AffinityManager()
        max_core = max(am.available.ids)
        with self.assertRaises(ValueError):
            am.pin_process(0, {max_core + 100})
    
    def test_get_process_affinity(self):
        """get_process_affinity がコアセットを返すこと"""
        am = AffinityManager()
        result = am.get_process_affinity()
        self.assertIsInstance(result, CoreSet)


class TestSafetyBrake(unittest.TestCase):
    """SafetyBrake クラステスト"""
    
    def test_safetybrake_creation(self):
        """SafetyBrake の作成が可能であること"""
        sb = SafetyBrake(threshold_percent=80.0)
        self.assertIsNotNone(sb)
    
    def test_safetybrake_threshold(self):
        """threshold_percent プロパティが正しく設定されること"""
        sb = SafetyBrake(threshold_percent=75.0)
        self.assertEqual(sb.threshold_percent, 75.0)
    
    def test_safetybrake_reserved_cores(self):
        """reserved_cores プロパティが frozenset を返すこと"""
        sb = SafetyBrake(threshold_percent=80.0, num_reserved=1)
        result = sb.reserved_cores
        self.assertIsInstance(result, frozenset)
    
    def test_safetybrake_cpu_usage_monitoring(self):
        """get_cpu_usage が浮動小数点数を返すこと"""
        sb = SafetyBrake(threshold_percent=80.0)
        usage = sb.get_cpu_usage()
        self.assertIsInstance(usage, float)
        self.assertGreaterEqual(usage, 0.0)
        self.assertLessEqual(usage, 100.0)
    
    def test_safetybrake_should_throttle(self):
        """should_throttle が論理値を返すこと"""
        sb = SafetyBrake(threshold_percent=1.0)
        result = sb.should_throttle()
        self.assertIsInstance(result, bool)


class TestCorePinnedWorkerPool(unittest.TestCase):
    """CorePinnedWorkerPool クラステスト"""
    
    def test_pool_creation(self):
        """プールの作成が可能であること"""
        pool = CorePinnedWorkerPool(num_workers=2, pin_cores=False)
        self.assertIsNotNone(pool)
        pool.shutdown()
    
    def test_pool_submit_returns_future(self):
        """submit が Future 型オブジェクトを返すこと"""
        pool = CorePinnedWorkerPool(num_workers=2, pin_cores=False)
        future = pool.submit(lambda: 42)
        self.assertIsNotNone(future)
        pool.shutdown()
    
    def test_pool_task_execution(self):
        """タスクが正しく実行されること"""
        pool = CorePinnedWorkerPool(num_workers=2, pin_cores=False)
        future = pool.submit(lambda x: x * 2, 21)
        result = future.result(timeout=5.0)
        self.assertEqual(result, 42)
        pool.shutdown()
    
    def test_pool_multiple_tasks(self):
        """複数タスクが順次実行されること"""
        pool = CorePinnedWorkerPool(num_workers=2, pin_cores=False)
        futures = [pool.submit(lambda x: x * 2, i) for i in range(5)]
        results = [f.result(timeout=5.0) for f in futures]
        self.assertEqual(results, [0, 2, 4, 6, 8])
        pool.shutdown()
    
    def test_pool_task_exception_handling(self):
        """例外が Future に正しく伝播されること"""
        pool = CorePinnedWorkerPool(num_workers=2, pin_cores=False)
        def failing_task():
            raise ValueError("Test exception")
        
        future = pool.submit(failing_task)
        with self.assertRaises(ValueError):
            future.result(timeout=5.0)
        pool.shutdown()
    
    def test_pool_shutdown(self):
        """shutdown メソッドが正常に実行されること"""
        pool = CorePinnedWorkerPool(num_workers=2, pin_cores=False)
        pool.submit(lambda: 42)
        try:
            pool.shutdown()
        except Exception as e:
            self.fail(f"shutdown raised {type(e).__name__}: {e}")
    
    def test_pool_with_reserved_cores(self):
        """reserved_cores が指定できること"""
        available_cores = get_available_cores()
        if len(available_cores) >= 2:
            pool = CorePinnedWorkerPool(
                num_workers=2,
                pin_cores=False,
                reserved_cores={0}
            )
            self.assertIsNotNone(pool)
            pool.shutdown()
    
    def test_pool_core_pinning_flag(self):
        """pin_cores フラグが受け入れられること"""
        pool_unpinned = CorePinnedWorkerPool(num_workers=2, pin_cores=False)
        pool_pinned = CorePinnedWorkerPool(num_workers=2, pin_cores=True)
        
        result1 = pool_unpinned.submit(lambda: 1).result(timeout=5.0)
        result2 = pool_pinned.submit(lambda: 2).result(timeout=5.0)
        
        self.assertEqual(result1, 1)
        self.assertEqual(result2, 2)
        
        pool_unpinned.shutdown()
        pool_pinned.shutdown()
    
    def test_pool_concurrent_task_execution(self):
        """複数タスクが並行実行されること（タイミング確認）"""
        pool = CorePinnedWorkerPool(num_workers=2, pin_cores=False)
        
        def sleep_task(duration):
            time.sleep(duration)
            return duration
        
        start = time.perf_counter()
        futures = [pool.submit(sleep_task, 0.1) for _ in range(3)]
        results = [f.result(timeout=5.0) for f in futures]
        elapsed = time.perf_counter() - start
        
        self.assertEqual(results, [0.1, 0.1, 0.1])
        self.assertLess(elapsed, 0.5)
        
        pool.shutdown()
    
    def test_pool_task_timeout(self):
        """タスクのタイムアウトが機能すること"""
        pool = CorePinnedWorkerPool(num_workers=2, pin_cores=False)
        
        def slow_task():
            time.sleep(10)
            return 42
        
        future = pool.submit(slow_task)
        with self.assertRaises(TimeoutError):
            future.result(timeout=0.1)
        
        pool.shutdown()


class TestIntegration(unittest.TestCase):
    """統合テスト"""
    
    def test_affinity_manager_with_worker_pool(self):
        """AffinityManager と CorePinnedWorkerPool の統合"""
        available_cores = get_available_cores()
        am = AffinityManager()
        
        pool = CorePinnedWorkerPool(
            num_workers=min(2, len(available_cores)),
            pin_cores=False,
            reserved_cores=set()
        )
        
        future = pool.submit(lambda: len(am.worker_cores))
        result = future.result(timeout=5.0)
        
        self.assertGreater(result, 0)
        pool.shutdown()
    
    def test_safety_brake_with_worker_pool(self):
        """SafetyBrake と CorePinnedWorkerPool の統合"""
        sb = SafetyBrake(threshold_percent=80.0)
        
        pool = CorePinnedWorkerPool(
            num_workers=2,
            pin_cores=False,
            reserved_cores=sb.reserved_cores
        )
        
        future = pool.submit(lambda: sb.should_throttle())
        result = future.result(timeout=5.0)
        
        self.assertIsInstance(result, bool)
        pool.shutdown()


class TestEdgeCases(unittest.TestCase):
    """エッジケーステスト"""
    
    def test_single_worker_pool(self):
        """ワーカー数1のプール"""
        pool = CorePinnedWorkerPool(num_workers=1, pin_cores=False)
        result = pool.submit(lambda: 100).result(timeout=5.0)
        self.assertEqual(result, 100)
        pool.shutdown()
    
    def test_many_workers_pool(self):
        """ワーカー数が多いプール"""
        available_cores = get_available_cores()
        num_workers = min(16, len(available_cores) + 4)
        
        pool = CorePinnedWorkerPool(num_workers=num_workers, pin_cores=False)
        result = pool.submit(lambda: 42).result(timeout=5.0)
        self.assertEqual(result, 42)
        pool.shutdown()
    
    def test_empty_reserved_cores(self):
        """reserved_cores が空"""
        pool = CorePinnedWorkerPool(
            num_workers=2,
            pin_cores=False,
            reserved_cores=set()
        )
        result = pool.submit(lambda: 1).result(timeout=5.0)
        self.assertEqual(result, 1)
        pool.shutdown()
    
    def test_lambda_task_execution(self):
        """ラムダ式のタスク実行"""
        pool = CorePinnedWorkerPool(num_workers=2, pin_cores=False)
        result = pool.submit(lambda x, y: x + y, 10, 20).result(timeout=5.0)
        self.assertEqual(result, 30)
        pool.shutdown()
    
    def test_callable_object_execution(self):
        """呼び出し可能オブジェクトのタスク実行"""
        class Adder:
            def __call__(self, x, y):
                return x + y
        
        pool = CorePinnedWorkerPool(num_workers=2, pin_cores=False)
        result = pool.submit(Adder(), 15, 25).result(timeout=5.0)
        self.assertEqual(result, 40)
        pool.shutdown()


if __name__ == "__main__":
    unittest.main(verbosity=2)
