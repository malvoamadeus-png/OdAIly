from datetime import UTC, datetime, timedelta
from typing import Any


POST_MAX_AGE = timedelta(hours=1)


def utc_timestamp(value: Any) -> datetime | None:
    try:
        timestamp = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return timestamp.astimezone(UTC) if timestamp.tzinfo is not None else None


def is_recent_post(value: Any, *, now: datetime) -> bool:
    posted_at = utc_timestamp(value)
    return posted_at is not None and now - POST_MAX_AGE <= posted_at <= now


def fresh_capture_materials(
    materials: list[dict[str, Any]], *, now: datetime, capture_started_at: datetime,
    account_created_at: datetime, enabled_at: datetime,
) -> list[dict[str, Any]]:
    cutoff = max(capture_started_at, now - POST_MAX_AGE)
    account_cutoff = enabled_at - POST_MAX_AGE if enabled_at == account_created_at else enabled_at
    fresh = []
    for material in materials:
        posted_at = utc_timestamp(material.get("created_at_iso"))
        if posted_at is None or not cutoff <= posted_at <= now:
            continue
        if material.get("role") == "source_post":
            activity_at = posted_at
            if material.get("relation") == "repost" and material.get("activity_time_complete"):
                activity_at = utc_timestamp(material.get("activity_at"))
            if activity_at is None or not account_cutoff <= activity_at <= now:
                continue
        fresh.append(material)
    return fresh if any(m.get("role") == "source_post" for m in fresh) else []
