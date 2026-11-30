from datetime import datetime, timedelta

LEAD_TIME = timedelta(seconds=30)
PHASE_DURATION = timedelta(minutes=5)
IDLE_LIMIT = 3 * PHASE_DURATION
FINAL_REVIEW_GRACE = timedelta(minutes=1)


def poll_interval(now: datetime, anchor_at: datetime) -> int:
    elapsed = now - anchor_at
    if elapsed < PHASE_DURATION:
        return 10
    if elapsed < 2 * PHASE_DURATION:
        return 30
    return 60


def stop_at(event: dict) -> datetime:
    anchor_at = max(event["anchor_at"], event["last_match_at"] or event["anchor_at"])
    return max(anchor_at + IDLE_LIMIT, event["extended_until"] or anchor_at)
