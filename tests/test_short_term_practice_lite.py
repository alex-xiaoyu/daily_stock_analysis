# -*- coding: utf-8 -*-

import json

from src.core.core_analysis_prompt import (
    build_practice_lite_default_user_message,
    build_practice_lite_user_addon,
)
from src.services.short_term_assistant_practice import (
    build_practice_picker_context,
    get_assistant_market_digest_for_practice,
    is_assistant_market_archive_ready,
    load_assistant_market_archive,
    save_assistant_market_analysis,
    save_assistant_practice,
    should_archive_assistant_practice,
)
from src.services.short_term_chat_agent import (
    _build_user_message,
    _format_chat_failure,
    build_short_term_chat_system,
)


def test_build_practice_append_user_addon_forbids_rewrite() -> None:
    from src.core.core_analysis_prompt import (
        build_practice_append_default_user_message,
        build_practice_append_user_addon,
    )

    addon = build_practice_append_user_addon(
        bar_date="2026-05-29",
        report_path="reports/assistant_market_20260529.md",
    )
    assert "禁止每次都从零重写八节" in addon
    assert "assistant_market_20260529.md" in addon
    assert "get_realtime_quote" in addon
    assert "get_market_facts" in addon

    msg = build_practice_append_default_user_message(bar_date="2026-05-29")
    assert "禁止重写第一～八节" in msg
    assert "须先拉" not in msg


def test_build_user_message_practice_append_skips_full_snapshot() -> None:
    archive = {
        "bar_date": "2026-05-29",
        "report_md": "reports/assistant_market_20260529.md",
        "market_analysis": (
            "### 二、资金轮动与跷跷板\n主力流出\n\n"
            "### 七、总结\n退潮\n" + ("x" * 500)
        ),
    }
    snapshot = {
        "market_bar_date": "2026-05-29",
        "market_facts": {
            "bar_date": "2026-05-29",
            "board_ladder": [{"code": "600863", "name": "华能"}],
            "logic_seeds": ["电力"],
        },
        "strategy_knowledge_summary": "lesson-1",
    }
    msg = _build_user_message(
        "须先拉 a-stock 大盘数据",
        snapshot=snapshot,
        is_first_turn=True,
        deep_market=True,
        practice_append_only=True,
        market_archive=archive,
    )
    assert "已归档极致复盘" not in msg
    assert "极致复盘摘要" in msg
    assert "完整智能体" in msg
    assert "【本地数据快照】" not in msg
    assert "禁止每次都从零重写八节" in msg
    assert "assistant_market_20260529" in msg


def test_build_short_term_chat_system_practice_append() -> None:
    sys_prompt = build_short_term_chat_system(practice_append_only=True)
    assert "复用极致复盘" in sys_prompt
    assert "禁止" in sys_prompt and "重写" in sys_prompt
    assert "Web 小助手工具链" not in sys_prompt


def test_build_practice_lite_user_addon_forbids_rewrite() -> None:
    addon = build_practice_lite_user_addon(
        bar_date="2026-05-29",
        report_path="reports/assistant_market_20260529.md",
    )
    assert "禁止" in addon and "重写第一～八节" in addon
    assert "三、次日实战推荐" in addon
    assert "assistant_market_20260529.md" in addon
    assert "get_market_facts" in addon


def test_build_practice_lite_default_user_message() -> None:
    msg = build_practice_lite_default_user_message(bar_date="2026-05-29")
    assert "assistant_market_20260529" in msg
    assert "须先拉" not in msg
    assert "禁止重拉大盘" in msg


def test_is_assistant_market_archive_ready(tmp_path, monkeypatch) -> None:
    import src.services.short_term_assistant_practice as mod

    monkeypatch.setattr(mod, "_REPORTS", tmp_path / "reports")
    monkeypatch.setattr(mod, "_DATA_DIR", tmp_path / "data")
    assert not is_assistant_market_archive_ready("2026-05-29")

    body = "一、客观数据\n" + ("资金轮动与跷跷板：主力流出。" * 40)
    save_assistant_market_analysis(
        message="极致复盘",
        content=body + "\n\n三、次日实战推荐\n推荐票1：600863 华能（x）",
        session_id="st-agent:test",
        bar_date="2026-05-29",
    )
    assert is_assistant_market_archive_ready("2026-05-29")
    archive = load_assistant_market_archive("2026-05-29")
    assert archive is not None
    digest = get_assistant_market_digest_for_practice("2026-05-29")
    assert digest and "资金轮动" in digest


def test_load_assistant_market_archive_prefers_md_over_json(
    tmp_path, monkeypatch
) -> None:
    import src.services.short_term_assistant_practice as mod

    reports = tmp_path / "reports"
    data = tmp_path / "data"
    reports.mkdir(parents=True)
    data.mkdir(parents=True)
    monkeypatch.setattr(mod, "_REPORTS", reports)
    monkeypatch.setattr(mod, "_DATA_DIR", data)

    md_path = reports / "assistant_market_20260529.md"
    md_path.write_text(
        "# 标题\n\n---\n\n### 一、客观\n"
        + ("资金轮动与跷跷板：主力流出。" * 40),
        encoding="utf-8",
    )
    (data / "market_2026-05-29.json").write_text(
        json.dumps(
            {
                "bar_date": "2026-05-29",
                "market_analysis": "脏数据不应采用",
                "report_md": "reports/assistant_market_20260529.md",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    arch = load_assistant_market_archive("2026-05-29")
    assert arch is not None
    assert "资金轮动" in (arch.get("market_analysis") or "")
    assert "脏数据" not in (arch.get("market_analysis") or "")
    assert arch.get("source") == "assistant_market_md"


def test_extract_recommendation_only_strips_prefixed_market() -> None:
    from src.services.short_term_assistant_practice import extract_recommendation_only

    body = (
        "极致复盘\n" + ("一、客观数据\n" * 5)
        + "\n\n极致复盘\n" + ("一、客观数据\n" * 5)
        + "\n\n三、次日实战推荐\n\n方向1：【低吸】电力\n"
        "- 推荐票1：600726 华电能源\n"
    )
    reco = extract_recommendation_only(body)
    assert reco.startswith("三、次日实战推荐")
    assert "一、客观数据" not in reco
    assert "600726" in reco


def test_build_practice_picker_context_uses_leaders_when_ladder_invalid() -> None:
    facts = {
        "bar_date": "2026-05-29",
        "board_ladder": ["ladder", "industry_limit_concentration"],
        "limit_pool_summary": {
            "leaders": [{"code": "600863", "name": "华能", "boards": 2}],
            "count": 1,
            "broken_rate": 0.5,
        },
        "emotion": {"phase": "divergence", "phase_label": "退潮", "trading_framework": {"x": 1}},
    }
    snap = {"market_facts": facts, "market_bar_date": "2026-05-29"}
    ctx = build_practice_picker_context(snap, {"bar_date": "2026-05-29", "report_md": "x.md"})
    assert ctx["board_ladder"][0]["code"] == "600863"
    assert "trading_framework" not in str(ctx.get("emotion"))


def test_build_user_message_practice_lite_skips_full_snapshot() -> None:
    archive = {
        "bar_date": "2026-05-29",
        "report_md": "reports/assistant_market_20260529.md",
        "market_analysis": (
            "### 二、资金轮动与跷跷板\n主力流出\n\n"
            "### 七、总结\n退潮\n" + ("x" * 500)
        ),
    }
    snapshot = {
        "market_bar_date": "2026-05-29",
        "market_facts": {
            "bar_date": "2026-05-29",
            "board_ladder": [{"code": "600863", "name": "华能"}],
            "logic_seeds": ["电力"],
        },
        "strategy_knowledge_summary": "lesson-1",
    }
    msg = _build_user_message(
        "须先拉 a-stock 大盘数据",
        snapshot=snapshot,
        is_first_turn=True,
        deep_market=True,
        practice_lite=True,
        market_archive=archive,
    )
    assert "极致复盘摘要" in msg or "极致复盘" in msg
    assert "选股辅助" in msg
    assert "【本地数据快照】" not in msg
    assert "须先拉 a-stock" not in msg
    assert "assistant_market_20260529" in msg


def test_build_short_term_chat_system_practice_lite_is_slim() -> None:
    sys_prompt = build_short_term_chat_system(practice_lite=True)
    assert "次日推荐 lite" in sys_prompt
    assert "禁止" in sys_prompt and "工具" in sys_prompt
    assert "Web 小助手工具链" not in sys_prompt


def test_should_archive_rejects_qc_footer_only() -> None:
    body = (
        "一、大盘\n" + ("x" * 500)
        + "\n\n---\n\n⚠️ **产出质检（请人工复核后再实盘）**\n\n"
        "- 缺少「三、次日实战推荐」章节\n"
    )
    assert not should_archive_assistant_practice("次日推荐", body)


def test_save_assistant_practice_skips_when_validation_fails(
    tmp_path, monkeypatch
) -> None:
    import src.services.short_term_assistant_practice as mod

    monkeypatch.setattr(mod, "_REPORTS", tmp_path / "reports")
    monkeypatch.setattr(mod, "_DATA_DIR", tmp_path / "data")
    content = (
        "三、次日实战推荐\n\n"
        "方向1：【低吸】电力\n"
        "- 推荐票1：600863 华能蒙电（理由A）\n"
        "- 推荐票2：000539 粤电力A（理由B）\n"
    ) + ("x" * 400)
    path = save_assistant_practice(
        message="次日推荐",
        content=content,
        session_id="st-agent:test",
        bar_date="2026-05-29",
        validation={"ok": False, "errors": ["方向数不足"]},
    )
    assert path is None


def test_format_chat_failure_practice_lite_timeout() -> None:
    class _R:
        error = "Agent timed out after 240s"
        total_steps = 3

    text = _format_chat_failure(_R(), practice_lite=True)
    assert "次日推荐" in text
    assert "极致复盘" not in text

    text2 = _format_chat_failure(_R(), market_only=True)
    assert "极致复盘" in text2
