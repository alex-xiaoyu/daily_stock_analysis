# -*- coding: utf-8 -*-
import time
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from src.services import daily_picks_fetch as mod


def test_reuse_akshare_realtime_cache_hit():
    df = pd.DataFrame({"代码": ["000001"], "名称": ["平安银行"]})
    fake_cache = {"data": df, "timestamp": time.time(), "ttl": 1200}
    with patch.object(mod, "time") as mock_time:
        mock_time.time.return_value = time.time()
        with patch.dict(
            "sys.modules",
            {},
            clear=False,
        ):
            import data_provider.akshare_fetcher as ak_mod

            ak_mod._realtime_cache = fake_cache.copy()
            ak_mod._realtime_cache["data"] = df
            out = mod._reuse_akshare_realtime_cache()
    assert out is not None
    assert len(out) == 1
    assert "代码" in out.columns


@patch("src.services.daily_picks_fetch.fetch_a_share_spot_sina")
@patch("src.services.daily_picks_fetch.fetch_a_share_spot_efinance")
@patch("src.services.daily_picks_fetch.fetch_a_share_spot_em")
@patch("src.services.daily_picks_fetch.fetch_a_share_spot_adata")
@patch("src.services.daily_picks_fetch._load_spot_from_cache_or_prefetch")
def test_fetch_market_uses_cache_loader_first(
    mock_cache, mock_adata, mock_em, mock_ef, mock_sina
):
    cached = pd.DataFrame(
        {
            "代码": ["600519"],
            "名称": ["贵州茅台"],
            "涨跌幅": [1.0],
            "成交额": [1e9],
            "换手率": [0.5],
        }
    )
    mock_cache.return_value = cached
    snap = mod.fetch_a_share_spot_market()
    assert len(snap.df) == 1
    assert snap.source == "东财缓存"
    mock_em.assert_not_called()
    mock_adata.assert_not_called()


@patch("src.services.daily_picks_fetch.fetch_a_share_spot_sina")
@patch("src.services.daily_picks_fetch.fetch_a_share_spot_efinance")
@patch("src.services.daily_picks_fetch.fetch_a_share_spot_em")
@patch("src.services.daily_picks_fetch.fetch_a_share_spot_adata")
@patch("src.services.daily_picks_fetch._load_spot_from_cache_or_prefetch")
def test_fetch_market_tries_adata_before_em(
    mock_cache, mock_adata, mock_em, mock_ef, mock_sina
):
    mock_cache.side_effect = RuntimeError("no cache")
    adata_df = pd.DataFrame(
        {
            "_code": ["600519"],
            "_name": ["贵州茅台"],
            "_pct": [1.0],
            "_amount": [1e9],
            "_turnover": [0.5],
        }
    )
    mock_adata.return_value = adata_df
    snap = mod.fetch_a_share_spot_market()
    assert snap.source == "adata"
    mock_adata.assert_called_once()
    mock_em.assert_not_called()
    mock_ef.assert_not_called()
    mock_sina.assert_not_called()


def test_validate_rejects_sina_degraded():
    snap = mod.SpotMarketSnapshot(
        df=pd.DataFrame({"代码": ["600519"], "名称": ["x"], "涨跌幅": [0], "成交额": [1]}),
        source="新浪",
        has_turnover=False,
    )
    with pytest.raises(RuntimeError, match="降级"):
        mod.validate_spot_market_quality(snap, require_full=True, min_spot_rows=10)


def test_resolve_efinance_style_columns():
    df = pd.DataFrame(
        {
            "股票代码": ["000001"],
            "股票名称": ["平安银行"],
            "涨跌幅": [0.1],
            "成交额": [100.0],
            "换手率": [1.2],
        }
    )
    code, name, pct, amount, turnover = mod.resolve_a_share_spot_columns(df)
    assert code == "股票代码"
    assert turnover == "换手率"
