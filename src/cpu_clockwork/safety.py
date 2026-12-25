"""
safety.py — SafetyBrake: 自律的過負荷防止ブレーキ
===================================================
AIシステムが自らシステムリソースを監視し、過負荷時にスロットルをかける。

設計判断
--------
- psutil 非依存: /proc/stat (Linux) または os.times() フォールバックで CPU使用率取得
- 予約コアはシステム安定性のために常時確保
- threshold を超えたら should_throttle=True を返すだけで強制停止はしない
  （呼び出し側ポリシーに委ねる）
"""

from __future__ import annotations

import logging
import os
import sys
import time
from typing import Optional

logger = logging.getLogger(__name__)


def _read_cpu_times_linux() -> tuple[float, float]:
    """
    /proc/stat から (idle, total) CPU時間を読み取る。

    Returns
    -------
    (idle_time, total_time) : float のタプル
    """
    with open("/proc/stat", "r") as f:
        line = f.readline()
    # cpu  user nice system idle iowait irq softirq steal guest guest_nice
    fields = line.split()
    # fields[0] == 'cpu'
    values = [float(x) for x in fields[1:]]
    idle = values[3]  # idle
    if len(values) > 4:
        idle += values[4]  # iowait もアイドルに含める
    total = sum(values)
    return idle, total


class SafetyBrake:
    """
    CPU使用率を監視し、過負荷時にスロットルシグナルを発するブレーキ。

    Parameters
    ----------
    threshold_percent : float
        スロットル開始の CPU 使用率閾値 (0.0–100.0)。デフォルト 80.0。
    num_reserved : int
        システム安定のために予約するコア数。デフォルト 1。
    """

    def __init__(
        self,
        threshold_percent: float = 80.0,
        num_reserved: int = 1,
    ) -> None:
        if not (0.0 <= threshold_percent <= 100.0):
            raise ValueError(
                f"threshold_percent must be between 0 and 100, got {threshold_percent}"
            )
        self._threshold = threshold_percent
        self._num_reserved = max(0, num_reserved)

        # 予約コアを決定
        self._reserved_cores = self._compute_reserved_cores()

        # CPU使用率計算用の前回値
        self._prev_idle: float = 0.0
        self._prev_total: float = 0.0
        self._last_sample_time: float = 0.0
        self._last_usage: float = 0.0
        self._initialized: bool = False

        logger.info(
            "SafetyBrake init | threshold=%.1f%% reserved_cores=%s",
            self._threshold,
            sorted(self._reserved_cores),
        )

    def _compute_reserved_cores(self) -> frozenset[int]:
        """利用可能コアの先頭 num_reserved 個を予約コアとして返す。"""
        if _has_sched():
            try:
                available = sorted(os.sched_getaffinity(0))
            except OSError:
                available = list(range(os.cpu_count() or 1))
        else:
            available = list(range(os.cpu_count() or 1))

        reserved = available[: self._num_reserved]
        return frozenset(reserved)

    # ── プロパティ ──────────────────────────────────────────────────────────

    @property
    def threshold_percent(self) -> float:
        """スロットル閾値 (%)。"""
        return self._threshold

    @property
    def reserved_cores(self) -> frozenset[int]:
        """予約コアID集合。"""
        return self._reserved_cores

    # ── CPU 使用率 ─────────────────────────────────────────────────────────

    def get_cpu_usage(self) -> float:
        """
        現在の CPU 使用率 (0.0–100.0) を返す。

        Linux   : /proc/stat の差分計算
        非Linux : os.times() ベースのフォールバック（精度低め）

        Returns
        -------
        float
        """
        if sys.platform == "linux":
            return self._get_cpu_usage_linux()
        return self._get_cpu_usage_fallback()

    def _get_cpu_usage_linux(self) -> float:
        try:
            idle, total = _read_cpu_times_linux()
        except OSError as exc:
            logger.warning("Cannot read /proc/stat: %s", exc)
            return self._get_cpu_usage_fallback()

        if not self._initialized:
            self._prev_idle = idle
            self._prev_total = total
            self._initialized = True
            # 初回は少し待ってサンプリング
            time.sleep(0.05)
            try:
                idle, total = _read_cpu_times_linux()
            except OSError:
                return 0.0

        d_idle = idle - self._prev_idle
        d_total = total - self._prev_total

        self._prev_idle = idle
        self._prev_total = total

        if d_total == 0:
            return self._last_usage

        usage = 100.0 * (1.0 - d_idle / d_total)
        self._last_usage = max(0.0, min(100.0, usage))
        return self._last_usage

    def _get_cpu_usage_fallback(self) -> float:
        """os.times() を使った簡易CPU使用率推定。"""
        t = os.times()
        # user + system の合計を wall clock で割る（近似）
        now = time.monotonic()
        cpu_total = t.user + t.system

        if not self._initialized:
            self._prev_total = cpu_total
            self._last_sample_time = now
            self._initialized = True
            return 0.0

        elapsed = now - self._last_sample_time
        cpu_elapsed = cpu_total - self._prev_total

        self._prev_total = cpu_total
        self._last_sample_time = now

        if elapsed <= 0:
            return self._last_usage

        num_cores = os.cpu_count() or 1
        usage = 100.0 * cpu_elapsed / (elapsed * num_cores)
        self._last_usage = max(0.0, min(100.0, usage))
        return self._last_usage

    # ── スロットル判定 ─────────────────────────────────────────────────────

    def should_throttle(self) -> bool:
        """
        CPU 使用率が閾値を超えているか判定する。

        Returns
        -------
        bool : True なら新規タスク投入を抑制すべき
        """
        usage = self.get_cpu_usage()
        result = usage >= self._threshold
        logger.debug("should_throttle: usage=%.1f%% threshold=%.1f%% -> %s", usage, self._threshold, result)
        return result


def _has_sched() -> bool:
    return hasattr(os, "sched_getaffinity")
