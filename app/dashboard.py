import csv
import io
from datetime import datetime, UTC
from pathlib import Path
from app.storage import SQLiteStore


def read_csv_rows(path: Path, limit: int | None = 50) -> list[dict[str, str]]:
    """Legacy CSV reader for offline tools. Runtime monitoring reads SQLite."""
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    return rows[-limit:] if limit else rows


def total_cost(rows: list[dict[str, str]]) -> float:
    total = 0.0
    for row in rows:
        try:
            total += float(row.get("total_cost_usd", 0) or 0)
        except ValueError:
            continue
    return round(total, 6)


def daily_summary(usage_rows, audit_rows, feedback_rows, timezone="America/New_York"):
    import pandas as pd

    records = {}
    for kind, rows in [("usage", usage_rows), ("audit", audit_rows), ("feedback", feedback_rows)]:
        for row in rows:
            stamp = pd.to_datetime(row.get("timestamp"), utc=True, errors="coerce")
            if pd.isna(stamp):
                continue
            day = str(stamp.tz_convert(timezone).date())
            item = records.setdefault(
                day,
                {
                    "requests": 0,
                    "tokens": 0,
                    "estimated_cost_usd": 0.0,
                    "users": set(),
                    "helpful": 0,
                    "needs_work": 0,
                },
            )
            if kind == "audit":
                item["requests"] += 1
                if row.get("user_email"):
                    item["users"].add(row["user_email"])
            if kind == "usage":
                try:
                    item["tokens"] += int(row.get("prompt_tokens", 0) or 0) + int(
                        row.get("completion_tokens", 0) or 0
                    )
                    item["estimated_cost_usd"] += float(row.get("total_cost_usd", 0) or 0)
                except (ValueError, TypeError):
                    continue
            if kind == "feedback" and row.get("rating") in {"helpful", "needs_work"}:
                item[row["rating"]] += 1
    for item in records.values():
        item["active_users"] = len(item.pop("users"))
    return pd.DataFrame.from_dict(records, orient="index").sort_index()


def today_estimated_cost(usage_rows, now=None, timezone="America/New_York") -> float:
    from zoneinfo import ZoneInfo

    day = (now or datetime.now(UTC)).astimezone(ZoneInfo(timezone)).date()
    selected = []
    for row in usage_rows:
        try:
            stamp = datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=UTC)
            if stamp.astimezone(ZoneInfo(timezone)).date() == day:
                selected.append(row)
        except (KeyError, ValueError):
            continue
    return total_cost(selected)


def read_log_rows(database_path: Path, kind: str, limit: int | None = 50):
    return SQLiteStore(database_path).read_logs(kind, limit)


def export_log_csv(path: Path, actor, kind: str | None = None) -> bytes:
    if not actor.can_manage_users:
        raise PermissionError("Administrator access required.")
    rows = read_log_rows(path, kind, limit=None) if kind else read_csv_rows(path, limit=None)
    if not rows:
        return b""
    output = io.StringIO()
    fields = list(dict.fromkeys(key for row in rows for key in row))
    writer = csv.DictWriter(output, fieldnames=fields)
    writer.writeheader()
    # Prevent spreadsheet formula execution when admins open exported user text.
    for row in rows:
        writer.writerow(
            {
                k: "'" + v if str(v).lstrip().startswith(("=", "+", "-", "@")) else v
                for k, v in row.items()
            }
        )
    return output.getvalue().encode("utf-8")
