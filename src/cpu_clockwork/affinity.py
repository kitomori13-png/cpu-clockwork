"""
affinity.py — CPU アフィニティ管理
===================================
Linux : os.sched_setaffinity / os.sched_getaffinity (Python 3.3+)
非Linux: psutil なしの graceful fallback（制限付き動作）

設計判断
--------
- ctypes で libc を直接叩く実装は「移植性 vs 複雑性」トレードオフで却下。
  Python 3.11+ の os モジュールで十分かつ安全。
- 非Linux では「アフィニティ固定なし・警告のみ」とし、
  ロジック自体は同一インターフェイスで動作する。
"""

from __future__ import annotations

import logging
import os
import sys
from dataclasses import dataclass
from typing import FrozenSet

logger = logging.getLogger(__name__)

# ─── プラットフォーム検出 ────────────────────────────────────────────────────

_IS_LINUX: bool = sys.platform == "linux"
_HAS_SCHED: bool = hasattr(os, "sched_setaffinity")  # Linux 3.3+


# ─── データ型 ────────────────────────────────────────────────────────────────

@dataclass(frozen=True, slots=True)
class CoreSet:
    """不変のコアID集合。比較・ハッシュ可能。"""
    ids: FrozenSet[int]

    def __len__(self) -> int:
        return len(self.ids)

    def __repr__(self) -> str:
        return f"CoreSet({sorted(self.ids)})"

    def __contains__(self, item: object) -> bool:
        return item in self.ids

    def to_set(self) -> set[int]:
        return set(self.ids)


# ─── ユーティリティ ──────────────────────────────────────────────────────────

def get_available_cores() -> CoreSet:
    """
    現プロセスに割り当て可能な全CPUコアIDを返す。

    Returns
    -------
    CoreSet
        利用可能コアIDの不変集合

    Notes
    -----
    Linux  : os.sched_getaffinity(0) — cgroup/taskset 制約を尊重
    非Linux : range(os.cpu_count()) にフォールバック
    """
    if _HAS_SCHED:
        try:
            ids = frozenset(os.sched_getaffinity(0))
            logger.debug("sched_getaffinity: %s", sorted(ids))
            return CoreSet(ids=ids)
        except OSError as exc:
            logger.warning("sched_getaffinity failed (%s); fallback", exc)

    count = os.cpu_count() or 1
    ids = frozenset(range(count))
    logger.debug("fallback core set: %s", sorted(ids))
    return CoreSet(ids=ids)


def _validate_core_ids(core_ids: set[int], available: CoreSet) -> None:
    """指定コアIDが利用可能範囲内か検証。範囲外なら ValueError。"""
    invalid = core_ids - available.ids
    if invalid:
        raise ValueError(
            f"Core IDs {sorted(invalid)} are not available. "
            f"Available: {sorted(available.ids)}"
        )


# ─── メインクラス ────────────────────────────────────────────────────────────

class AffinityManager:
    """
    プロセス/スレッドの CPU アフィニティを管理するシングルトン的マネージャ。

    Parameters
    ----------
    reserved_cores : set[int] | None
        システム予約コア（SafetyBrake が設定）。これらはワーカーに割当不可。
    """

    def __init__(self, reserved_cores: set[int] | None = None) -> None:
        self._available = get_available_cores()
        self._reserved: frozenset[int] = frozenset(reserved_cores or set())
        self._worker_pool: set[int] = (
            self._available.ids - self._reserved
        )
        logger.info(
            "AffinityManager init | available=%s reserved=%s worker_pool=%s",
            sorted(self._available.ids),
            sorted(self._reserved),
            sorted(self._worker_pool),
        )

    # ── プロパティ ──────────────────────────────────────────────────────────

    @property
    def available(self) -> CoreSet:
        return self._available

    @property
    def reserved(self) -> frozenset[int]:
        return self._reserved

    @property
    def worker_cores(self) -> frozenset[int]:
        """ワーカーに割当可能なコアID集合。"""
        return frozenset(self._worker_pool)

    # ── アフィニティ操作 ───────────────────────────────────────────────────

    def get_process_affinity(self, pid: int = 0) -> CoreSet:
        """
        プロセスの現在のアフィニティを取得する。

        Parameters
        ----------
        pid : int
            0 = 現プロセス

        Returns
        -------
        CoreSet
        """
        if _HAS_SCHED:
            try:
                ids = frozenset(os.sched_getaffinity(pid))
                return CoreSet(ids=ids)
            except OSError as exc:
                logger.warning("sched_getaffinity failed (%s)", exc)
        return self._available

    def pin_process(self, pid: int, core_ids: set[int]) -> bool:
        """
        プロセス pid を指定コアにピン留めする。

        Parameters
        ----------
        pid      : 0 = 現プロセス
        core_ids : ピン留め先コアID集合（worker_cores の部分集合であること）

        Returns
        -------
        bool : 成功なら True、非Linux フォールバックなら False（例外なし）

        Raises
        ------
        ValueError : 予約コアまたは範囲外コアを指定した場合
        PermissionError : CAP_SYS_NICE 不足（Linux）
        """
        # まず範囲外コアチェック
        _validate_core_ids(core_ids, self._available)

        # 予約コアへのピン留めを拒否
        reserved_overlap = core_ids & self._reserved
        if reserved_overlap:
            raise ValueError(
                f"Core IDs {sorted(reserved_overlap)} are reserved and cannot be used for pinning."
            )

        if not _HAS_SCHED:
            logger.warning(
                "sched_setaffinity unavailable on %s; pin skipped", sys.platform
            )
            return False

        try:
            os.sched_setaffinity(pid, core_ids)
            logger.debug("Pinned pid=%d to cores=%s", pid, sorted(core_ids))
            return True
        except OSError as exc:
            logger.error("sched_setaffinity failed: %s", exc)
            raise PermissionError(f"Cannot set affinity: {exc}") from exc
