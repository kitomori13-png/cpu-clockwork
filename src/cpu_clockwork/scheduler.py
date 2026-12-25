"""
scheduler.py — CorePinnedWorkerPool
=====================================
コアピン留め対応のスレッドプール実装。

設計判断
--------
- concurrent.futures.ThreadPoolExecutor をラップせず自前実装。
  理由: コアピン留めをワーカースレッド起動時に行うため。
- Future は concurrent.futures.Future を使用（標準的インターフェイス）。
- pin_cores=False 時はアフィニティ設定をスキップ（テスト・非Linux 用）。
"""

from __future__ import annotations

import logging
import os
import queue
import sys
import threading
from concurrent.futures import Future
from typing import Any, Callable, Iterable, Optional

logger = logging.getLogger(__name__)

_HAS_SCHED: bool = hasattr(os, "sched_setaffinity")

_SENTINEL = object()


class CorePinnedWorkerPool:
    """
    コアピン留め対応ワーカースレッドプール。

    Parameters
    ----------
    num_workers : int
        ワーカースレッド数。
    pin_cores : bool
        True の場合、各ワーカーを特定コアにピン留めする。
        False の場合、アフィニティ設定をスキップ（非Linux / テスト用）。
    reserved_cores : set[int] | None
        ワーカーに割り当てない予約コアID集合。
    """

    def __init__(
        self,
        num_workers: int = 1,
        pin_cores: bool = True,
        reserved_cores: set[int] | None = None,
    ) -> None:
        if num_workers < 1:
            raise ValueError(f"num_workers must be >= 1, got {num_workers}")

        self._num_workers = num_workers
        self._pin_cores = pin_cores
        self._reserved_cores: frozenset[int] = frozenset(reserved_cores or set())
        self._task_queue: queue.SimpleQueue[Any] = queue.SimpleQueue()
        self._futures: list[Future[Any]] = []
        self._shutdown_event = threading.Event()
        self._workers: list[threading.Thread] = []

        # 利用可能コアを取得してワーカーコアを決定
        self._worker_cores = self._resolve_worker_cores()

        logger.info(
            "CorePinnedWorkerPool init | workers=%d pin=%s worker_cores=%s reserved=%s",
            num_workers,
            pin_cores,
            sorted(self._worker_cores),
            sorted(self._reserved_cores),
        )

        self._start_workers()

    def _resolve_worker_cores(self) -> list[int]:
        """ワーカーに割り当て可能なコアリストを返す。"""
        if _HAS_SCHED:
            try:
                available = sorted(os.sched_getaffinity(0))
            except OSError:
                available = list(range(os.cpu_count() or 1))
        else:
            available = list(range(os.cpu_count() or 1))

        worker_cores = [c for c in available if c not in self._reserved_cores]
        if not worker_cores:
            # 予約コアが全てを占める場合は全コアを使用
            worker_cores = available or [0]
        return worker_cores

    def _start_workers(self) -> None:
        """ワーカースレッドを起動する。"""
        for i in range(self._num_workers):
            core_id: int | None = None
            if self._worker_cores:
                core_id = self._worker_cores[i % len(self._worker_cores)]

            t = threading.Thread(
                target=self._worker_loop,
                args=(core_id,),
                name=f"cwpool-worker-{i}",
                daemon=True,
            )
            t.start()
            self._workers.append(t)
            logger.debug("Started worker %d pinned to core %s", i, core_id)

    def _worker_loop(self, core_id: int | None) -> None:
        """ワーカースレッドのメインループ。"""
        # コアピン留め
        if self._pin_cores and core_id is not None and _HAS_SCHED:
            try:
                os.sched_setaffinity(0, {core_id})
                logger.debug(
                    "Worker %s pinned to core %d",
                    threading.current_thread().name,
                    core_id,
                )
            except OSError as exc:
                logger.warning("Failed to pin worker to core %d: %s", core_id, exc)

        while True:
            try:
                item = self._task_queue.get()
            except Exception:
                break

            if item is _SENTINEL:
                break

            future, fn, args, kwargs = item
            if future.set_running_or_notify_cancel():
                try:
                    result = fn(*args, **kwargs)
                    future.set_result(result)
                except Exception as exc:  # noqa: BLE001
                    future.set_exception(exc)

    def submit(
        self,
        fn: Callable[..., Any],
        /,
        *args: Any,
        **kwargs: Any,
    ) -> Future[Any]:
        """
        タスクをキューに投入し Future を返す。

        Parameters
        ----------
        fn : callable
            実行する関数
        *args, **kwargs
            fn に渡す引数

        Returns
        -------
        Future
        """
        if self._shutdown_event.is_set():
            raise RuntimeError("Cannot submit to a shut-down pool")

        future: Future[Any] = Future()
        self._task_queue.put((future, fn, args, kwargs))
        return future

    def shutdown(self, wait: bool = True) -> None:
        """
        プールをシャットダウンする。

        Parameters
        ----------
        wait : bool
            True の場合、全ワーカーの終了を待つ。
        """
        if self._shutdown_event.is_set():
            return
        self._shutdown_event.set()

        # 各ワーカーに終了シグナルを送る
        for _ in self._workers:
            self._task_queue.put(_SENTINEL)

        if wait:
            for t in self._workers:
                t.join(timeout=5.0)
        logger.info("CorePinnedWorkerPool shutdown complete")

    def __enter__(self) -> "CorePinnedWorkerPool":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.shutdown(wait=True)

    def map(
        self,
        fn: Callable[..., Any],
        iterable: Iterable[Any],
        timeout: float | None = None,
    ) -> list[Any]:
        """
        iterable の各要素に fn を適用し、結果リストを返す。

        Parameters
        ----------
        fn       : 適用する関数
        iterable : 入力イテラブル
        timeout  : 各 Future の待機タイムアウト（秒）

        Returns
        -------
        list[Any]
        """
        futures = [self.submit(fn, item) for item in iterable]
        return [f.result(timeout=timeout) for f in futures]
