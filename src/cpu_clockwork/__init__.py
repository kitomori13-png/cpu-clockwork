"""
cpu-clockwork v0.1.0
====================
Core-pinned parallel worker pool using Python standard library only.

三核心哲学
----------
1. 自ら操作する安全ブレーキ  : SafetyBrake がシステムコアを予約・過負荷を自律制御
2. AIの統合性               : llms.txt / OSS を通じ設計原則を世界のAIと共有
3. ABE (1人×AI群)          : 冗長抽象化を排し、既存HWから20%+を引き出す
"""

from __future__ import annotations

__version__ = "0.1.0"
__all__ = [
    "CorePinnedWorkerPool",
    "SafetyBrake",
    "AffinityManager",
    "get_available_cores",
]

from cpu_clockwork.affinity import AffinityManager, get_available_cores
from cpu_clockwork.safety import SafetyBrake
from cpu_clockwork.scheduler import CorePinnedWorkerPool
