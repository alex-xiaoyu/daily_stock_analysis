# -*- coding: utf-8 -*-

import json
from unittest.mock import MagicMock, patch

from src.services.short_term_practice_staged import (
    PracticeStagedResult,
    _assemble_reco_section,
    _extract_json_object,
    _normalize_plan_codes,
    _validate_direction_plan,
    render_direction_markdown,
    run_practice_staged_recommendations,
)


def test_extract_json_object_from_fence() -> None:
    raw = '说明\n```json\n{"directions": [{"id": 1}]}\n```'
    data = _extract_json_object(raw)
    assert data and data.get("directions")


def test_validate_direction_plan_ok() -> None:
    plan = {
        "directions": [
            {
                "id": 1,
                "style": "低吸",
                "title": "【低吸】电力",
                "theme": "电力",
                "codes": [{"code": "600726", "name": "A"}, {"code": "000539", "name": "B"}],
            },
            {
                "id": 2,
                "style": "趋势",
                "title": "【趋势】设备",
                "theme": "设备",
                "codes": [{"code": "603011", "name": "C"}, {"code": "002806", "name": "D"}],
            },
            {
                "id": 3,
                "style": "潜伏",
                "title": "【潜伏】环保",
                "theme": "环保",
                "codes": [{"code": "603324", "name": "E"}, {"code": "600110", "name": "F"}],
            },
        ]
    }
    leaders = {"600726", "000539", "603011", "002806", "603324", "600110"}
    assert not _validate_direction_plan(plan, leader_codes=leaders)


def test_validate_direction_plan_rejects_off_pool() -> None:
    plan = {
        "directions": [
            {
                "id": 1,
                "style": "低吸",
                "title": "【低吸】电力",
                "theme": "电力",
                "codes": [{"code": "600726", "name": "A"}, {"code": "999999", "name": "X"}],
            },
            {
                "id": 2,
                "style": "趋势",
                "title": "【趋势】设备",
                "theme": "设备",
                "codes": [{"code": "603011", "name": "C"}, {"code": "002806", "name": "D"}],
            },
            {
                "id": 3,
                "style": "潜伏",
                "title": "【潜伏】环保",
                "theme": "环保",
                "codes": [{"code": "603324", "name": "E"}, {"code": "600110", "name": "F"}],
            },
        ]
    }
    leaders = {"600726", "000539", "603011", "002806", "603324", "600110"}
    errs = _validate_direction_plan(plan, leader_codes=leaders)
    assert any("999999" in e for e in errs)


def test_normalize_plan_codes_uses_name_map() -> None:
    plan = {
        "directions": [
            {
                "codes": [{"code": "600726", "name": "错名"}, {"code": "000539", "name": "B"}],
            }
        ]
    }
    out = _normalize_plan_codes(
        plan,
        name_map={"600726": "华电能源", "000539": "粤电力Ａ"},
        leader_codes={"600726", "000539"},
    )
    codes = out["directions"][0]["codes"]
    assert codes[0]["name"] == "华电能源"


def test_render_direction_markdown_ticket_format() -> None:
    direction = {
        "title": "【低吸】电力",
        "logic": "因主力流入电力",
        "codes": [{"code": "600726", "name": "华电能源"}, {"code": "000539", "name": "粤电力Ａ"}],
    }
    buys = {
        "ticket1": {
            "time_window": "09:35-10:00",
            "price_rule": "≤6.20元",
            "volume_ratio": "≥1.3",
            "pattern": "回踩MA5",
        },
        "ticket2": {
            "time_window": "09:35-10:00",
            "price_rule": "≤5.45元",
            "volume_ratio": "≥1.3",
            "pattern": "弱转强",
        },
    }
    md = render_direction_markdown(1, direction, buys, name_map={"600726": "华电能源"})
    assert "### 方向1：" in md
    assert "推荐票1" in md and "600726" in md and "华电能源" in md
    assert "买点条件" in md and "09:35-10:00" in md and "量比" in md


def test_assemble_reco_section_has_header() -> None:
    plan = {"discipline_lines": ["总仓≤5%"], "basis_note": "test"}
    md = _assemble_reco_section(
        ["### 方向1：【低吸】电力\n- 推荐票1：600726 华电能源"],
        plan,
        bar_date="2026-05-29",
        news_overlay={"as_of": "2026-05-31 10:00:00", "count": 3},
    )
    assert "三、次日实战推荐" in md
    assert "操作纪律摘要" in md
    assert "2026-05-29" in md


def test_run_practice_staged_end_to_end_mock() -> None:
    plan_json = {
        "directions": [
            {
                "id": 1,
                "style": "低吸",
                "title": "【低吸】电力",
                "theme": "电力",
                "logic": "因主力流入电力",
                "codes": [{"code": "600726", "name": "华电能源"}, {"code": "000539", "name": "粤电力Ａ"}],
            },
            {
                "id": 2,
                "style": "趋势",
                "title": "【趋势】设备",
                "theme": "设备",
                "codes": [{"code": "603011", "name": "合锻智能"}, {"code": "002806", "name": "华锋股份"}],
            },
            {
                "id": 3,
                "style": "潜伏",
                "title": "【潜伏】环保",
                "theme": "环保",
                "codes": [{"code": "603324", "name": "盛剑科技"}, {"code": "600110", "name": "诺德股份"}],
            },
        ],
        "discipline_lines": ["总仓≤5%"],
        "basis_note": "依据归档 digest",
    }
    buy_json = {
        "ticket1": {
            "time_window": "09:35-10:00",
            "price_rule": "≤6.20元",
            "volume_ratio": "≥1.3",
            "pattern": "回踩MA5",
        },
        "ticket2": {
            "time_window": "09:35-10:00",
            "price_rule": "≤5.45元",
            "volume_ratio": "≥1.3",
            "pattern": "弱转强",
        },
    }

    def fake_call(_llm, _cfg, *, system, user, timeout, max_tokens):
        if "输出 JSON（不要其它文字）" in user or "拟定次日推荐框架" in system:
            return json.dumps(plan_json, ensure_ascii=False), "m1", 100
        if "ticket1" in user and "买点四要素" in system:
            return json.dumps(buy_json, ensure_ascii=False), "m2", 80
        return json.dumps(buy_json, ensure_ascii=False), "m3", 80

    cfg = MagicMock()
    cfg.short_term_practice_staged_timeout_s = 900
    cfg.short_term_practice_staged_step_timeout_s = 180
    cfg.short_term_practice_staged_parallel = False
    cfg.short_term_agent_max_tokens = 4096
    cfg.short_term_llm_temperature = 0.4
    cfg.short_term_practice_news_refresh = False

    llm = MagicMock()
    archive = {
        "bar_date": "2026-05-29",
        "report_md": "reports/assistant_market_20260529.md",
    }
    snap = {
        "market_bar_date": "2026-05-29",
        "market_facts": {
            "bar_date": "2026-05-29",
            "limit_pool_summary": {
                "leaders": [
                    {"code": "600726", "name": "华电能源", "boards": 5},
                    {"code": "000539", "name": "粤电力Ａ", "boards": 3},
                ],
                "count": 2,
                "broken_rate": 0.5,
            },
            "emotion": {"phase": "divergence", "phase_label": "退潮"},
        },
    }
    leaders = [
        {"code": "600726", "name": "华电能源"},
        {"code": "000539", "name": "粤电力Ａ"},
        {"code": "603011", "name": "合锻智能"},
        {"code": "002806", "name": "华锋股份"},
        {"code": "603324", "name": "盛剑科技"},
        {"code": "600110", "name": "诺德股份"},
    ]

    with patch(
        "src.services.short_term_practice_staged._call_text_step",
        side_effect=fake_call,
    ), patch(
        "src.services.short_term_practice_staged._load_cached_plan",
        return_value=None,
    ), patch(
        "src.services.short_term_assistant_practice.get_assistant_market_digest_for_practice",
        return_value="### 二、资金轮动与跷跷板\n主力净流出",
    ), patch(
        "src.services.short_term_assistant_practice.get_assistant_market_body_for_practice",
        return_value="## 一、客观数据\n资金轮动与跷跷板：主力流出",
    ), patch(
        "src.services.short_term_assistant_practice.build_practice_picker_context",
        return_value={
            "bar_date": "2026-05-29",
            "limit_pool_leaders": leaders,
            "board_ladder": leaders,
            "name_map": {r["code"]: r["name"] for r in leaders},
        },
    ), patch(
        "src.services.short_term_assistant_practice.build_post_bar_news_overlay",
        return_value={"bar_date": "2026-05-29", "as_of": "2026-05-31", "count": 0, "items": []},
    ):
        out: PracticeStagedResult = run_practice_staged_recommendations(
            bar_date="2026-05-29",
            snapshot=snap,
            market_archive=archive,
            llm_adapter=llm,
            cfg=cfg,
        )

    assert out.success
    assert "三、次日实战推荐" in out.content
    assert "资金轮动与跷跷板" in out.content
    assert "600726" in out.content
    assert "华电能源" in out.content
    assert out.total_steps >= 4
