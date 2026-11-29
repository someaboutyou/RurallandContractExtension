# -*- coding: utf-8 -*-
"""农户门户限频（匿名 lookup 的第一道防线）。

单进程 uvicorn → 进程内存态即可（与 login_throttle 同款实现思路）：

- 单 IP：滑动窗口内 10 分钟 ≤5 次、24 小时 ≤20 次；
- 单证号哈希：24 小时 ≤10 次（防有人专门盯一户反复查）；
- 连续失败 5 次 → 锁 10 分钟；
- 容量上限：key 过多时清理过期条目，防恶意刷 IP 撑爆内存。

⛔ 所有超限对外的文案必须与「未查到本户信息」一致（防枚举），
本模块只返回布尔/原因码，文案在端点层统一。
"""

from __future__ import annotations

import threading
import time
from collections import deque

WINDOW_10MIN = 10 * 60
WINDOW_24H = 24 * 60 * 60

IP_LIMIT_10MIN = 5
IP_LIMIT_24H = 20
IDNO_LIMIT_24H = 10
FAIL_LOCK_LIMIT = 5
FAIL_LOCK_SECONDS = 10 * 60

MAX_KEYS = 20_000

_lock = threading.Lock()
# key -> deque[timestamps]
_windows: dict[str, deque[float]] = {}
# ip -> [连续失败次数, 锁定截止 monotonic]
_fails: dict[str, list[float]] = {}


def _prune(now: float) -> None:
    if len(_windows) <= MAX_KEYS and len(_fails) <= MAX_KEYS:
        return
    for key in [k for k, dq in _windows.items() if not dq or now - dq[-1] > WINDOW_24H]:
        _windows.pop(key, None)
    for key in [k for k, v in _fails.items() if v[1] and now >= v[1]]:
        _fails.pop(key, None)


def _count_within(dq: deque[float], now: float, window: float) -> int:
    while dq and now - dq[0] > window:
        dq.popleft()
    return len(dq)


def check_lookup_allowed(ip: str, id_no_hash: str | None) -> tuple[bool, str]:
    """返回 (放行, 原因码)。原因码只落审计，不透出给前端。"""
    now = time.monotonic()
    with _lock:
        _prune(now)
        fail = _fails.get(ip)
        if fail and fail[1] and now < fail[1]:
            return False, "locked"
        ip_key = f"ip:{ip or 'unknown'}"
        dq = _windows.setdefault(ip_key, deque())
        if _count_within(dq, now, WINDOW_10MIN) >= IP_LIMIT_10MIN:
            return False, "ip_rate_10min"
        if _count_within(dq, now, WINDOW_24H) >= IP_LIMIT_24H:
            return False, "ip_rate_24h"
        if id_no_hash:
            id_key = f"idno:{id_no_hash}"
            idq = _windows.setdefault(id_key, deque())
            if _count_within(idq, now, WINDOW_24H) >= IDNO_LIMIT_24H:
                return False, "idno_rate"
        dq.append(now)
        if id_no_hash:
            _windows.setdefault(f"idno:{id_no_hash}", deque()).append(now)
        return True, "ok"


def record_lookup_success(ip: str) -> None:
    with _lock:
        _fails.pop(ip or "unknown", None)


def record_lookup_failure(ip: str) -> None:
    now = time.monotonic()
    with _lock:
        entry = _fails.setdefault(ip or "unknown", [0, 0.0])
        entry[0] += 1
        if entry[0] >= FAIL_LOCK_LIMIT:
            entry[1] = now + FAIL_LOCK_SECONDS
            entry[0] = 0
