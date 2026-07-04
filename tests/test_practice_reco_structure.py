# -*- coding: utf-8 -*-

from src.services.practice_reco_structure import (
    auto_align_buy_prices_in_reco,
    build_limit_pool_ticket_map,
    build_signal_day_stock_dossiers,
    count_per_ticket_executable_blocks,
    extract_buy_prices_from_segment,
    extract_primary_buy_price_from_segment,
    format_signal_day_stock_dossiers,
    price_deviation_too_large,
    split_reco_direction_blocks,
    validate_direction_peer_contrast,
    validate_direction_sector_consistency,
    validate_reco_vs_limit_pool,
    validate_ticket_cites_pool_facts,
)
from src.services.short_term_assistant_validate import (
    try_auto_align_practice_prices,
    validate_assistant_practice_output,
)


def _per_ticket_block(
    dir_title: str,
    code1: str,
    name1: str,
    code2: str,
    name2: str,
) -> str:
    return f"""
方向1：{dir_title}
- 核心逻辑：情绪尚可，仅做同板块过滤。
- 推荐票1：{code1} {name1}
  - T日走势：涨幅10.02%、2连板、换手5.1%、炸板0次
  - 理由：T日10.02% 2连板龙头，强于同板块 {code2}。
  - 买点：09:35-10:00；价格≥7.30；量比≥1.2；形态：分时均线企稳
  - 止损/止盈：-1.5% / +8%
- 推荐票2：{code2} {name2}
  - T日走势：涨幅9.98%、1连板、换手4.2%、炸板0次
  - 理由：同板块跟风，弱于龙头 {code1}，补涨弹性。
  - 买点：09:40-10:15；价格≥4.50；量比≥1.0；形态：弱转强
  - 止损/止盈：-1.5% / +8%
"""


def test_count_per_ticket_executable_six() -> None:
    md = ""
    for i, (t, c1, n1, c2, n2) in enumerate(
        [
            ("【低吸】电力", "600726", "华电能源", "000539", "粤电力A"),
            ("【趋势】煤炭", "601001", "晋控煤业", "601088", "中国神华"),
            ("【潜伏】电力", "600863", "内蒙华电", "600744", "华银电力"),
        ],
        start=1,
    ):
        block = _per_ticket_block(t, c1, n1, c2, n2).replace("方向1", f"方向{i}")
        md += block
    assert count_per_ticket_executable_blocks(md) == 6


def test_mixed_sector_direction_fails() -> None:
    block = _per_ticket_block(
        "【低吸】汽车零部件",
        "002806",
        "华锋股份",
        "600726",
        "华电能源",
    )
    errs = validate_direction_sector_consistency(block)
    assert any("板块不一致" in e or "不匹配" in e for e in errs)


def test_split_reco_direction_blocks() -> None:
    md = "方向1：【低吸】A\n- x\n方向2：【趋势】B\n- y\n"
    blocks = split_reco_direction_blocks(md)
    assert len(blocks) == 2


def test_flat_ticket_layout_counts_executable() -> None:
    """模型常用「推荐票1：」+ 独立段落理由/买点（无列表缩进）。"""
    block = """
方向1：【低吸】电力
推荐票1：000539 粤电力A

理由：绿证利好
买点：09:35‑10:00；价格≥9.70 元；量比≥0.9；形态：企稳
止损/止盈：-1.5% / +8%
推荐票2：002608 江苏国信

理由：同板块
买点：09:40-10:15；价格≥10.00 元；量比≥0.9；形态：回踩
止损/止盈：-1.5% / +8%
"""
    assert count_per_ticket_executable_blocks(block) == 2


def test_table_and_shared_buy_block_counts_executable() -> None:
    """模型常用表格 + 方向级「买点」票1/票2 行。"""
    block = """
方向1：【低吸】电力
核心逻辑：资金轮动
推荐票1\t000539\t粤电力A\t绿证利好驱动
推荐票2\t002608\t江苏国信\t同板块跟风
买点

票1（粤电力A）：09:35-10:00；价格 ≥9.70 元（跌破 9.55 元即止损）；量比 ≥1.0；形态：分时企稳
票2（江苏国信）：09:40-10:20；价格 ≥10.00 元（跌破 9.85 元即止损）；量比 ≥0.9；形态：缩量企稳
止损/止盈

票1：-1.5% 或跌破 9.55 元 / +8% 或 10.50 元减仓
票2：-1.5% 或跌破 9.85 元 / +9% 或 10.80 元减仓
"""
    assert count_per_ticket_executable_blocks(block) == 2
    from src.services.practice_reco_structure import validate_per_ticket_structure

    assert validate_per_ticket_structure(block) == []


def test_colon_format_shared_buy_enriched() -> None:
    block = """
方向1：【低吸】电力
推荐票1：000539 粤电力A
理由在段内
推荐票2：002608 江苏国信
理由在段内
买点

票1（粤电力A）：09:35-10:00；价格 ≥9.70 元；量比 ≥1.0
票2（江苏国信）：09:40-10:20；价格 ≥10.00 元；量比 ≥0.9
止损/止盈

票1：-1.5% / +8%
票2：-1.5% / +8%
"""
    assert count_per_ticket_executable_blocks(block) == 2


def test_primary_buy_price_ignores_reason_reference() -> None:
    seg = """
推荐票1：603890 春秋电子
理由：当前价位 12.40 元（约昨日收盘 12.55 元）
买点：13:00-13:30；价格≥12.40 元；量比≥1.3；形态：弱转强
止损/止盈：-1.5%（跌破 12.20 元）
"""
    assert extract_primary_buy_price_from_segment(seg) == 12.4
    assert extract_buy_prices_from_segment(seg) == [12.4]
    assert not price_deviation_too_large([12.4], 12.55)
    assert price_deviation_too_large([12.4], 27.29)


def test_auto_align_fixes_buy_price() -> None:
    reco = """
方向1：【接力】消费电子
推荐票1：603890 春秋电子
理由：2板
买点：13:00-13:30；价格≥12.40 元；量比≥1.3；形态：弱转强
止损/止盈：-1.5%
"""
    aligned, n = auto_align_buy_prices_in_reco(reco, {"603890": 27.29})
    assert n == 1
    assert "价格≥27.29" in aligned or "价格≥27.2" in aligned
    snap = {
        "market_facts": {
            "bar_date": "2026-06-01",
            "limit_pool_summary": {
                "leaders": [{"code": "603890", "price": 27.29, "name": "春秋电子"}]
            },
        }
    }
    vr = validate_assistant_practice_output(
        aligned,
        message="次日实战推荐",
        snapshot=snap,
        practice_append_only=True,
    )
    price_errs = [e for e in vr.errors if "买点主价" in e]
    assert not price_errs


def test_validate_reco_rejects_limit_up_with_decline_narrative() -> None:
    snap = {
        "market_facts": {
            "bar_date": "2026-06-01",
            "limit_pool_summary": {
                "leaders": [
                    {
                        "code": "000539",
                        "name": "粤电力A",
                        "change_pct": 10.02,
                        "boards": 4,
                        "industry": "电力",
                    },
                    {
                        "code": "002081",
                        "name": "金螳螂",
                        "change_pct": 10.06,
                        "boards": 2,
                        "industry": "装修装饰",
                    },
                ]
            },
        }
    }
    pool = build_limit_pool_ticket_map(snap)
    bad = """
方向1：【低吸】电力
- 推荐票1：000539 粤电力A
  - 理由：昨日跌幅 4.2% 后企稳
  - 买点：09:35-10:00；价格≥9.77；量比≥1.2；形态：企稳
  - 止损/止盈：-1.5%
- 推荐票2：002608 江苏国信
  - 理由：x
  - 买点：09:40-10:00；价格≥10.12；量比≥1.0；形态：x
  - 止损/止盈：-1.5%
"""
    errs = validate_reco_vs_limit_pool(bad, pool)
    assert any("000539" in e and "禁止写大跌" in e for e in errs)


def test_try_auto_align_practice_prices() -> None:
    reco = """
方向1：【低吸】电力
推荐票1：000539 粤电力A
理由：x
买点：09:35-10:00；价格≥8.00 元；量比≥1.0；形态：x
止损/止盈：-1.5%
"""
    snap = {
        "market_facts": {
            "limit_pool_summary": {"leaders": [{"code": "000539", "price": 9.77}]}
        }
    }
    out, did = try_auto_align_practice_prices(reco, snap)
    assert did
    assert "9.77" in out


def test_format_signal_day_stock_dossiers_nonempty() -> None:
    snap = {
        "effective_trading_date": "2099-01-02",
        "market_facts": {
            "bar_date": "2099-01-02",
            "limit_pool_summary": {
                "leaders": [
                    {
                        "code": "000539",
                        "name": "粤电力A",
                        "change_pct": 10.02,
                        "boards": 4,
                        "industry": "电力",
                    },
                ]
            },
        },
    }
    dossiers = build_signal_day_stock_dossiers(snap)
    assert dossiers
    assert dossiers[0]["code"] == "000539"
    text = format_signal_day_stock_dossiers(snap)
    assert "个股档案" in text
    assert "000539" in text
    assert "T日走势" in text


def test_validate_ticket_cites_pool_facts_requires_t_day_and_pct() -> None:
    snap = {
        "market_facts": {
            "bar_date": "2026-06-01",
            "limit_pool_summary": {
                "leaders": [
                    {
                        "code": "000539",
                        "name": "粤电力A",
                        "change_pct": 10.02,
                        "boards": 4,
                        "industry": "电力",
                    },
                ]
            },
        }
    }
    pool = build_limit_pool_ticket_map(snap)
    bad = """
方向1：【接力】电力
- 推荐票1：000539 粤电力A
  - 理由：情绪好
  - 买点：09:35-10:00；价格≥9.77；量比≥1.2；形态：x
  - 止损/止盈：-1.5%
- 推荐票2：002608 江苏国信
  - T日走势：涨幅1.2%、0连板
  - 理由：x
  - 买点：09:40-10:00；价格≥10.12；量比≥1.0；形态：x
  - 止损/止盈：-1.5%
"""
    errs = validate_ticket_cites_pool_facts(bad, pool)
    assert any("T日走势" in e for e in errs)
    assert any("涨幅" in e for e in errs)


def test_validate_direction_peer_contrast() -> None:
    block = _per_ticket_block("【接力】电力", "600726", "华电能源", "000539", "粤电力A")
    assert not validate_direction_peer_contrast(block)
    bad = """
方向1：【接力】电力
- 推荐票1：600726 华电能源
  - T日走势：涨幅10.02%、2连板
  - 理由：资金流入电力。
  - 买点：09:35-10:00；价格≥7.30；量比≥1.2；形态：x
  - 止损/止盈：-1.5%
- 推荐票2：000539 粤电力A
  - T日走势：涨幅9.98%、1连板
  - 理由：题材活跃。
  - 买点：09:40-10:15；价格≥4.50；量比≥1.0；形态：x
  - 止损/止盈：-1.5%
"""
    errs = validate_direction_peer_contrast(bad)
    assert errs


def test_extract_buy_prices_ignores_volume_ratio() -> None:
    """量比 ≥0.9 不得当作买点价位参与偏差校验。"""
    seg = "买点：09:35-10:00；价格 ≤ 2.80 元；量比 ≥ 0.9；形态：分时均线企稳"
    assert extract_buy_prices_from_segment(seg) == [2.8]
    assert not price_deviation_too_large(extract_buy_prices_from_segment(seg), 2.79)

    seg2 = "买点：09:45-10:20；价格 ≤ 10.15 元；量比 ≥ 1.2；形态：回踩 MA5"
    assert extract_buy_prices_from_segment(seg2) == [10.15]
    assert not price_deviation_too_large(extract_buy_prices_from_segment(seg2), 10.13)
