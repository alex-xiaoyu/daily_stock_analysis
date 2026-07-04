# -*- coding: utf-8 -*-
"""同花顺 7×24 快讯后台轮询（默认 10s，对齐网页端刷新节奏）。"""

from __future__ import annotations

import logging
import threading
from typing import Optional

from src.config import Config, get_config
from src.services.ths_realtime_news_store import run_fetch_and_store

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_stop_event = threading.Event()
_thread: Optional[threading.Thread] = None
_started = False


def _poll_once(config: Config) -> None:
    pages = int(getattr(config, "ths_realtime_news_poll_pages", 1))
    max_items = int(getattr(config, "ths_realtime_news_max_items", 800))
    store = run_fetch_and_store(max_pages=pages, max_items=max_items)
    meta = store.get("fetch_meta") or {}
    logger.debug(
        "[THSNewsPoller] 本轮拉取 %s 条，库内 %s 条",
        meta.get("fetched_count"),
        meta.get("total_count"),
    )


def _poll_loop(config_provider) -> None:
    while not _stop_event.is_set():
        try:
            cfg = config_provider()
            if getattr(cfg, "ths_realtime_news_enabled", True):
                _poll_once(cfg)
        except Exception as exc:
            logger.warning("[THSNewsPoller] 拉取失败: %s", exc)

        try:
            cfg = config_provider()
            interval = max(
                5,
                int(getattr(cfg, "ths_realtime_news_poll_interval_seconds", 10)),
            )
        except Exception:
            interval = 10

        if _stop_event.wait(interval):
            break


def start_ths_realtime_news_poller(
    config: Optional[Config] = None,
    *,
    config_provider=None,
) -> bool:
    """启动后台轮询线程（已运行则跳过）。返回是否已启动/保持运行。"""
    global _thread, _started

    cfg = config or get_config()
    if not getattr(cfg, "ths_realtime_news_enabled", True):
        logger.info("[THSNewsPoller] THS_REALTIME_NEWS_ENABLED=false，未启动轮询")
        return False
    if not getattr(cfg, "ths_realtime_news_background_poll", True):
        logger.info("[THSNewsPoller] THS_REALTIME_NEWS_BACKGROUND_POLL=false，未启动轮询")
        return False

    provider = config_provider or get_config

    with _lock:
        if _thread is not None and _thread.is_alive():
            return True

        _stop_event.clear()

        def _bootstrap() -> None:
            try:
                _poll_once(provider())
            except Exception as exc:
                logger.warning("[THSNewsPoller] 首次拉取失败: %s", exc)
            _poll_loop(provider)

        interval = max(
            5, int(getattr(cfg, "ths_realtime_news_poll_interval_seconds", 10))
        )
        _thread = threading.Thread(
            target=_bootstrap,
            daemon=True,
            name="ths-realtime-news-poller",
        )
        _thread.start()
        _started = True
        logger.info(
            "[THSNewsPoller] 已启动后台轮询：每 %s 秒拉取第 1 页并合并落盘",
            interval,
        )
        return True


def stop_ths_realtime_news_poller() -> None:
    """停止后台轮询（API 进程退出时调用）。"""
    global _thread, _started
    with _lock:
        _stop_event.set()
        worker = _thread
        _thread = None
        _started = False
    if worker is not None and worker.is_alive():
        worker.join(timeout=2.0)
    logger.info("[THSNewsPoller] 已停止后台轮询")


def is_ths_realtime_news_poller_running() -> bool:
    with _lock:
        return _thread is not None and _thread.is_alive()
