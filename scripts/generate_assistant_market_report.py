#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成并归档极致复盘 assistant_market_{date}.md（确定性、过质检）。"""

from __future__ import annotations

import argparse
import sys

from src.agent.tools.review_tools import _handle_search_market_review
from src.services.analysis_run_diagnostics import AnalysisRunDiagnostics, ths_news_store_status
from src.services.assistant_market_report_builder import build_assistant_market_report_from_facts
from src.services.short_term_assistant_practice import save_assistant_market_analysis
from src.services.short_term_assistant_validate import validate_assistant_market_output
from src.services.short_term_market_facts import build_market_facts_for_chat


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate assistant market report from market_facts")
    parser.add_argument("--bar-date", default="2026-05-29")
    parser.add_argument("--cache-only", action="store_true")
    parser.add_argument("--repair-cache", action="store_true", help="修正磁盘快照中不可信成交额")
    args = parser.parse_args()

    if args.repair_cache:
        from pathlib import Path
        from src.services.market_turnover_history import repair_market_snapshots_in_dir

        n = repair_market_snapshots_in_dir(Path("data/short_term_market"))
        print(f"repaired {n} snapshot(s)")

    diag = AnalysisRunDiagnostics(
        run_type="assistant_market_script",
        bar_date=args.bar_date,
        session_id="script:assistant_market_report",
    )
    diag.note("ths_news_store", ths_news_store_status())

    with diag.step("build_market_facts"):
        facts = build_market_facts_for_chat(
            args.bar_date,
            cache_only=args.cache_only,
            force_refresh=not args.cache_only,
        )
    if not facts:
        diag.issue("market_facts_missing", "market_facts 不可用", severity="error")
        diag.save()
        print("ERROR: market_facts unavailable", file=sys.stderr)
        return 1

    from src.services.short_term_market_facts import apply_index_fallback, sanitize_market_index_rows

    facts["indices"] = sanitize_market_index_rows(facts.get("indices") or [])
    facts = apply_index_fallback(facts)
    diag.record_market_facts_gaps(facts)

    try:
        with diag.step("search_market_review"):
            external = _handle_search_market_review(args.bar_date, max_results=5)
    except Exception as exc:
        print(f"WARN: external review skipped: {exc}", file=sys.stderr)
        external = {"status": "skipped", "error": str(exc)[:200]}
    diag.note("external_review", external)

    with diag.step("build_report"):
        body = build_assistant_market_report_from_facts(facts, external_review=external)

    msg = "极致复盘 外部观点对照 不要荐股 八节"
    vr = validate_assistant_market_output(body, message=msg)
    print(f"validation ok={vr.ok} len={len(body)}")
    if not vr.ok:
        for e in vr.errors:
            print(f"  ERR: {e}")
            diag.issue("validation_failed", str(e), severity="error")
        diag.save()
        return 2

    path = save_assistant_market_analysis(
        message=msg,
        content=body,
        session_id="script:assistant_market_report",
        bar_date=args.bar_date,
        snapshot={
            "market_facts": facts,
            "market_bar_date": args.bar_date,
            "run_diagnostics": diag.to_dict(),
        },
        validation=vr.to_dict(),
    )
    diag_path = diag.save()
    if path:
        print(f"archived: {path}")
        print(f"diagnostics: {diag_path}")
        return 0
    print("ERROR: archive failed", file=sys.stderr)
    return 3


if __name__ == "__main__":
    raise SystemExit(main())
