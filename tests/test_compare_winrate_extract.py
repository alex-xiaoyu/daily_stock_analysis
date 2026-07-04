from pathlib import Path

from scripts.compare_winrate import _extract_short_term_reco_codes

_REPO = Path(__file__).resolve().parents[1]


def test_extract_all_rows_from_28_report():
    md = (_REPO / "reports" / "short_term_review_20260528.md").read_text(encoding="utf-8")
    codes = _extract_short_term_reco_codes(md)
    assert len(codes) == 10
    assert codes[0] == "002579"
    assert codes[-1] == "600863"
