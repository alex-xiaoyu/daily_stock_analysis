# -*- coding: utf-8 -*-
"""Detect py_mini_racer availability (East Money chip JS depends on it)."""

from __future__ import annotations

import logging
import threading

logger = logging.getLogger(__name__)

_LOCK = threading.Lock()
_MINIRACER_USABLE: bool | None = None


def is_miniracer_usable(*, force_recheck: bool = False) -> bool:
    """
    Return whether MiniRacer can evaluate JS (ak.stock_cyq_em).

    Result is cached for the process to avoid repeated failed loads on every stock.
    """
    global _MINIRACER_USABLE
    with _LOCK:
        if not force_recheck and _MINIRACER_USABLE is not None:
            return _MINIRACER_USABLE
        try:
            from py_mini_racer import MiniRacer

            racer = MiniRacer()
            if racer.eval("1+1") != 2:
                raise RuntimeError("MiniRacer eval sanity check failed")
            _MINIRACER_USABLE = True
        except Exception as exc:
            logger.warning(
                "[MiniRacer] 不可用，东财筹码(ak.stock_cyq_em)将跳过: %s",
                exc,
            )
            _MINIRACER_USABLE = False
        return _MINIRACER_USABLE
