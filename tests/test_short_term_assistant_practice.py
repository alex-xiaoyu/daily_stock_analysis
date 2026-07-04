# -*- coding: utf-8 -*-

from src.services.short_term_assistant_practice import (
    build_practice_markdown,
    extract_assistant_reco_codes,
    extract_market_analysis_body,
    merge_practice_with_market_archive,
    normalize_market_analysis_markdown,
    resolve_assistant_market_archive_bar_date,
    save_assistant_market_analysis,
    save_assistant_practice,
    should_archive_assistant_market,
    should_archive_assistant_practice,
    split_practice_sections,
)


def test_extract_assistant_reco_codes() -> None:
    md = """
三、次日实战推荐
方向1：【低吸】电力
- 推荐票1：600863 华能蒙电（主线）
- 推荐票2：000539 粤电力A（跟风）
方向2：【趋势】煤炭
- 推荐票1：601001 晋控煤业（趋势）
- 推荐票2：601088 中国神华（龙头）
"""
    codes = extract_assistant_reco_codes(md)
    assert codes == ["600863", "000539", "601001", "601088"]


def test_split_practice_sections() -> None:
    text = "一、大盘\n\n内容A\n\n三、次日实战推荐\n\n内容B"
    market, reco = split_practice_sections(text)
    assert "内容A" in market
    assert "内容B" in reco


def test_merge_practice_with_market_archive_ignores_agent_market() -> None:
    archive = "## 一、客观数据\n资金轮动与跷跷板：主力流出电力。"
    agent = (
        "## 一、客观数据\n错误重写\n\n"
        "三、次日实战推荐\n方向1：【低吸】电力\n"
        "- 推荐票1：600863 华能（x）\n"
        "- 推荐票2：000539 粤电力A（y）\n"
    )
    merged = merge_practice_with_market_archive(archive, agent)
    assert "错误重写" not in merged
    assert "资金轮动与跷跷板" in merged
    assert "600863" in merged
    assert merged.index("资金轮动") < merged.index("三、次日实战推荐")


def test_should_archive_requires_structure() -> None:
    assert not should_archive_assistant_practice("你好", "短回复")
    long_body = "一、大盘\n" + ("x" * 500) + "\n三、次日实战推荐\n推荐票1：600519 茅台（test）\n推荐票2：000001 平安（test）"
    assert should_archive_assistant_practice("次日推荐", long_body)


def test_save_assistant_practice_writes_files(tmp_path, monkeypatch) -> None:
    import src.services.short_term_assistant_practice as mod

    monkeypatch.setattr(mod, "_REPORTS", tmp_path / "reports")
    monkeypatch.setattr(mod, "_DATA_DIR", tmp_path / "data")
    content = (
        "一、客观数据\n\n"
        + ("大盘退潮，资金轮动明显。" * 30)
        + "\n\n三、次日实战推荐\n\n"
        "方向1：【低吸】电力\n"
        "- 推荐票1：600863 华能蒙电（理由A）\n"
        "- 推荐票2：000539 粤电力A（理由B）\n"
    )
    path = save_assistant_practice(
        message="请给次日推荐",
        content=content,
        session_id="st-agent:test",
        bar_date="2026-05-29",
    )
    assert path is not None
    assert path.is_file()
    assert "600863" in path.read_text(encoding="utf-8")
    json_path = tmp_path / "data" / "2026-05-29.json"
    assert json_path.is_file()


def test_build_practice_markdown_header() -> None:
    md = build_practice_markdown(
        bar_date="2026-05-29",
        content="三、次日实战推荐\n推荐票1：600863 华能蒙电（x）\n推荐票2：000539 粤电力A（y）",
        session_id="st-agent:abc",
        codes=["600863", "000539"],
        saved_at="2026-05-29 20:00:00",
    )
    assert "行情基准日：2026-05-29" in md
    assert "600863" in md


def test_normalize_market_headings() -> None:
    raw = "**一、客观数据（第一层）**  \n正文\n**二、资金行为（第二层）**"
    out = normalize_market_analysis_markdown(raw)
    assert "## 一、客观数据（第一层）" in out
    assert "## 二、资金行为（第二层）" in out


def test_resolve_assistant_market_archive_prefers_effective_over_stale() -> None:
    snap = {
        "effective_trading_date": "2026-06-01",
        "market_bar_date": "2026-05-29",
        "market_cache_stale": True,
    }
    assert resolve_assistant_market_archive_bar_date(snap) == "2026-06-01"
    assert resolve_assistant_market_archive_bar_date(snap, bar_date="2026-05-29") == "2026-05-29"


def test_save_assistant_market_uses_effective_not_stale_market_bar(
    tmp_path, monkeypatch
) -> None:
    import src.services.short_term_assistant_practice as mod

    monkeypatch.setattr(mod, "_REPORTS", tmp_path / "reports")
    monkeypatch.setattr(mod, "_DATA_DIR", tmp_path / "data")
    old = tmp_path / "reports" / "assistant_market_20260529.md"
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_text("# 小助手大盘分析（2026-05-29）\n\n旧版保留\n", encoding="utf-8")

    content = (
        "**一、客观数据与多周期对比（第一层）**\n\n"
        + ("指数偏弱，资金轮动。" * 40)
        + "\n\n### 资金轮动与跷跷板\n- 高低切换明显"
    )
    path = save_assistant_market_analysis(
        message="请分析大盘",
        content=content,
        session_id="st-agent:market",
        snapshot={
            "effective_trading_date": "2026-06-01",
            "market_bar_date": "2026-05-29",
            "market_cache_stale": True,
        },
    )
    assert path is not None
    assert path.name == "assistant_market_20260601.md"
    assert "2026-06-01" in path.read_text(encoding="utf-8")
    assert "旧版保留" in old.read_text(encoding="utf-8")


def test_save_assistant_market_analysis(tmp_path, monkeypatch) -> None:
    import src.services.short_term_assistant_practice as mod

    monkeypatch.setattr(mod, "_REPORTS", tmp_path / "reports")
    monkeypatch.setattr(mod, "_DATA_DIR", tmp_path / "data")
    content = (
        "**一、客观数据与多周期对比（第一层）**\n\n"
        + ("指数偏弱，资金轮动。" * 40)
        + "\n\n### 资金轮动与跷跷板\n- 高低切换明显"
    )
    assert should_archive_assistant_market("请分析大盘", content)
    path = save_assistant_market_analysis(
        message="请分析大盘",
        content=content,
        session_id="st-agent:market",
        bar_date="2026-05-29",
    )
    assert path is not None
    text = path.read_text(encoding="utf-8")
    assert "# 小助手大盘分析（2026-05-29）" in text
    assert "## 一、客观数据与多周期对比（第一层）" in text
    assert (tmp_path / "data" / "market_2026-05-29.json").is_file()


def test_extract_market_analysis_body_stops_before_reco() -> None:
    content = (
        "**一、客观数据**\n\n大盘退潮。\n\n"
        "### 三、次日实战推荐\n\n方向1：【低吸】\n"
    )
    body = extract_market_analysis_body(content)
    assert "次日实战推荐" not in body
    assert "大盘退潮" in body
