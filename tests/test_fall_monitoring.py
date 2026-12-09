from datetime import UTC, datetime
import pytest
from app.dashboard import daily_summary, today_estimated_cost, export_log_csv
from app.rbac import DEMO_USERS


def test_daily_cost_uses_all_rows_and_eastern_day():
    rows = [{"timestamp": "2026-12-09T18:00:00+00:00", "total_cost_usd": "0.01"}] * 300
    rows += [{"timestamp": "2026-12-09T01:00:00+00:00", "total_cost_usd": "99"}]
    assert today_estimated_cost(rows, now=datetime(2026, 12, 9, 20, tzinfo=UTC)) == 3.0


def test_daily_charts_count_requests_users_tokens_feedback():
    stamp = "2026-12-09T18:00:00+00:00"
    audits = [{"timestamp": stamp, "user_email": "demo@local"}] * 3
    usage = [
        {
            "timestamp": stamp,
            "prompt_tokens": "10",
            "completion_tokens": "20",
            "total_cost_usd": "0.05",
        }
    ]
    feedback = [{"timestamp": stamp, "rating": "helpful"}]
    row = daily_summary(usage, audits, feedback).loc["2026-12-09"]
    assert row["requests"] == 3 and row["active_users"] == 1 and row["tokens"] == 30
    assert row["helpful"] == 1 and row["estimated_cost_usd"] == 0.05


def test_csv_export_admin_only_formula_safe(tmp_path):
    path = tmp_path / "audit.csv"
    path.write_text('timestamp,question\n2026-12-09,=HYPERLINK("bad")\n')
    with pytest.raises(PermissionError):
        export_log_csv(path, DEMO_USERS["nisha.ceo@northstar.local"])
    result = export_log_csv(path, DEMO_USERS["arjun.admin@northstar.local"])
    assert b"'=HYPERLINK" in result
