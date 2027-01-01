"""Multi-list X List SSR primary collector manager for HotTopic."""
from __future__ import annotations

import os
import random
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from packages.x_agent.module_control import module_active
from packages.x_capture.list_ssr import (
    XListAuthSlot,
    XListCircuitBreaker,
    XListPollResult,
    XListSSRClient,
    load_x_list_auth_env,
    load_x_list_member_handles_with_list_id,
    parse_x_list_auth_slots,
)

from .capture import AccountRow, ContentItem, item_to_content


DEFAULT_SEEN_CACHE_CAPACITY = 50_000


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() not in {"0", "false", "no", "off"}


def _env_float(name: str, default: float, *, minimum: float, maximum: float) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return min(maximum, max(minimum, value))


def _utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class HotTopicXListSettings:
    enabled: bool = False
    auth_env_file: Path | None = None
    members_files: tuple[Path, ...] = ()
    poll_interval_seconds: float = 30.0
    poll_jitter_seconds: float = 5.0
    timeout_seconds: float = 15.0
    transient_cooldown_seconds: float = 300.0
    auth_cooldown_seconds: float = 1800.0
    config_reload_seconds: float = 30.0
    account_touch_interval_seconds: float = 300.0


def load_hottopic_x_list_settings() -> HotTopicXListSettings:
    auth_file_raw = (os.getenv("HOTTOPIC_X_LIST_AUTH_ENV_FILE") or "").strip()
    members_raw = (os.getenv("HOTTOPIC_X_LIST_MEMBERS_FILES") or "").strip()
    members_files = tuple(
        Path(part.strip())
        for part in members_raw.split(",")
        if part.strip()
    )
    return HotTopicXListSettings(
        enabled=_env_bool("HOTTOPIC_X_LIST_ENABLED", False),
        auth_env_file=Path(auth_file_raw) if auth_file_raw else None,
        members_files=members_files,
        poll_interval_seconds=_env_float("HOTTOPIC_X_LIST_POLL_INTERVAL_SECONDS", 30.0, minimum=5.0, maximum=600.0),
        poll_jitter_seconds=_env_float("HOTTOPIC_X_LIST_POLL_JITTER_SECONDS", 5.0, minimum=0.0, maximum=60.0),
        timeout_seconds=_env_float("HOTTOPIC_X_LIST_TIMEOUT_SECONDS", 15.0, minimum=2.0, maximum=60.0),
        transient_cooldown_seconds=_env_float(
            "HOTTOPIC_X_LIST_TRANSIENT_COOLDOWN_SECONDS", 300.0, minimum=5.0, maximum=7200.0
        ),
        auth_cooldown_seconds=_env_float(
            "HOTTOPIC_X_LIST_AUTH_COOLDOWN_SECONDS", 1800.0, minimum=30.0, maximum=86400.0
        ),
        config_reload_seconds=_env_float("HOTTOPIC_X_LIST_CONFIG_RELOAD_SECONDS", 30.0, minimum=5.0, maximum=300.0),
        account_touch_interval_seconds=_env_float(
            "HOTTOPIC_X_LIST_ACCOUNT_TOUCH_INTERVAL_SECONDS", 300.0, minimum=30.0, maximum=3600.0
        ),
    )


def _load_slot_env_map(settings: HotTopicXListSettings) -> dict[str, str]:
    merged: dict[str, str] = {}
    if settings.auth_env_file is not None:
        merged.update(load_x_list_auth_env(settings.auth_env_file))
    for key, value in os.environ.items():
        if key.startswith(("HOTTOPIC_X_LIST_", "X_CAPTURE_LIST_", "X_LIST_")):
            merged[key] = value
    return merged


@dataclass(slots=True)
class HotTopicXListSlot:
    slot: str
    client: XListSSRClient
    members_file: Path | None = None
    member_handles: set[str] | None = None
    next_due_monotonic: float = 0.0
    last_touch_monotonic: float = 0.0
    last_touched_handles: frozenset[str] = field(default_factory=frozenset)
    ok_rounds: int = 0
    failed_rounds: int = 0
    last_ok_at: str | None = None
    last_error: str | None = None

    def is_active(self) -> bool:
        """Return False when a members file is configured but missing or empty (avoid polling empty lists)."""
        if self.members_file is None:
            return True
        return bool(self.member_handles)


class HotTopicXListManager:
    """Coordinate multiple X List SSR clients with per-list circuit breakers and FXTwitter fallback."""

    def __init__(
        self,
        *,
        slots: list[HotTopicXListSlot],
        members_files: tuple[Path, ...] = (),
        poll_interval_seconds: float = 30.0,
        poll_jitter_seconds: float = 5.0,
        config_reload_seconds: float = 30.0,
        account_touch_interval_seconds: float = 300.0,
        seen_cache_capacity: int = DEFAULT_SEEN_CACHE_CAPACITY,
        monotonic: Callable[[], float] = time.monotonic,
        rand_uniform: Callable[[float, float], float] = random.uniform,
    ) -> None:
        self.slots = list(slots)
        self.members_files = tuple(members_files)
        self.poll_interval_seconds = max(5.0, float(poll_interval_seconds))
        self.poll_jitter_seconds = max(0.0, float(poll_jitter_seconds))
        self.config_reload_seconds = max(5.0, float(config_reload_seconds))
        self.account_touch_interval_seconds = max(30.0, float(account_touch_interval_seconds))
        self.seen_cache_capacity = max(100, int(seen_cache_capacity))
        self._monotonic = monotonic
        self._rand_uniform = rand_uniform
        self._lock = threading.RLock()
        self._seen_tweet_ids: OrderedDict[str, None] = OrderedDict()
        self._seen_preloaded = False
        self._last_reload_monotonic: float | None = None
        self._active_accounts_cache: dict[str, AccountRow] = {}
        self._assign_members_files()

    def _assign_members_files(self) -> None:
        if not self.members_files:
            return
        loaded_files: list[tuple[Path, str | None, set[str] | None]] = [
            (path, *load_x_list_member_handles_with_list_id(path))
            for path in self.members_files
        ]
        by_list_id: dict[str, tuple[Path, set[str] | None]] = {
            list_id: (path, handles)
            for path, list_id, handles in loaded_files
            if list_id
        }
        used_paths: set[Path] = set()
        for slot in self.slots:
            if slot.client.list_id in by_list_id:
                path, handles = by_list_id[slot.client.list_id]
                slot.members_file = path
                slot.member_handles = handles
                used_paths.add(path)
        for idx, slot in enumerate(self.slots):
            if slot.client.list_id in by_list_id:
                continue
            if idx < len(loaded_files):
                path, list_id, handles = loaded_files[idx]
                if path not in used_paths and (list_id is None or list_id == slot.client.list_id):
                    slot.members_file = path
                    slot.member_handles = handles
                    used_paths.add(path)
                elif slot.members_file is None:
                    slot.members_file = path
                    slot.member_handles = None

    def _next_poll_delay(self) -> float:
        jitter = self._rand_uniform(0.0, self.poll_jitter_seconds) if self.poll_jitter_seconds > 0 else 0.0
        return max(1.0, self.poll_interval_seconds + jitter)

    def _remember_seen(self, tweet_ids: Iterable[str]) -> None:
        with self._lock:
            for tweet_id in tweet_ids:
                tid = str(tweet_id or "").strip()
                if not tid:
                    continue
                if tid in self._seen_tweet_ids:
                    self._seen_tweet_ids.move_to_end(tid)
                else:
                    self._seen_tweet_ids[tid] = None
            while len(self._seen_tweet_ids) > self.seen_cache_capacity:
                self._seen_tweet_ids.popitem(last=False)

    def _is_seen(self, tweet_id: str) -> bool:
        with self._lock:
            return tweet_id in self._seen_tweet_ids

    def preload_seen(self, loader: Callable[[], Iterable[str]]) -> None:
        with self._lock:
            if self._seen_preloaded:
                return
            self._seen_preloaded = True
        try:
            recent = list(loader())
        except Exception as exc:
            print(f"[odaily] hottopic list-ssr preload seen cache failed: {exc}", flush=True)
            return
        self._remember_seen(reversed(recent))

    def reload_if_due(
        self,
        active_accounts_loader: Callable[[], dict[str, AccountRow]],
        *,
        force: bool = False,
    ) -> None:
        now = self._monotonic()
        with self._lock:
            if (
                not force
                and self._last_reload_monotonic is not None
                and now - self._last_reload_monotonic < self.config_reload_seconds
            ):
                return
            self._last_reload_monotonic = now

        for slot in self.slots:
            try:
                if slot.client.reload_credentials_if_changed():
                    print(
                        f"[odaily] hottopic list-ssr[{slot.slot}/{slot.client.list_id}] credentials reloaded from env file",
                        flush=True,
                    )
            except Exception as exc:
                print(
                    f"[odaily] hottopic list-ssr[{slot.slot}/{slot.client.list_id}] credential reload failed: {exc}",
                    flush=True,
                )

        if self.members_files:
            with self._lock:
                self._assign_members_files()
        else:
            with self._lock:
                for slot in self.slots:
                    if slot.members_file is not None:
                        file_list_id, handles = load_x_list_member_handles_with_list_id(slot.members_file)
                        if file_list_id is not None and file_list_id != slot.client.list_id:
                            continue
                        slot.member_handles = handles

        try:
            active_accounts = active_accounts_loader()
        except Exception as exc:
            print(f"[odaily] hottopic list-ssr active account reload failed: {exc}", flush=True)
            return
        with self._lock:
            self._active_accounts_cache = dict(active_accounts)

    def _slot_covered_handles(self, slot: HotTopicXListSlot) -> set[str]:
        if not slot.is_active():
            return set()
        if slot.members_file is None:
            return set(self._active_accounts_cache.keys())
        return {
            handle
            for handle in (slot.member_handles or set())
            if handle in self._active_accounts_cache
        }

    def healthy_covered_accounts(self) -> set[str] | None:
        """Return accounts covered by active, closed-circuit lists, or None if all accounts are covered."""
        with self._lock:
            covered: set[str] = set()
            for slot in self.slots:
                if not slot.is_active() or slot.client.circuit.is_open():
                    continue
                if slot.members_file is None:
                    return None
                covered.update(slot.member_handles or set())
            return covered

    def seconds_until_next_due(self) -> float:
        now = self._monotonic()
        with self._lock:
            next_due = float("inf")
            for slot in self.slots:
                if not slot.is_active():
                    continue
                if slot.client.circuit.is_open():
                    candidate = now + max(1.0, slot.client.circuit.seconds_until_probe())
                else:
                    candidate = slot.next_due_monotonic
                if candidate < next_due:
                    next_due = candidate
            if self._last_reload_monotonic is not None:
                next_reload = self._last_reload_monotonic + self.config_reload_seconds
                next_due = min(next_due, next_reload)
            else:
                next_due = now
        return max(0.2, min(5.0, next_due - now))

    def poll_due_slots(
        self,
        *,
        active_accounts_loader: Callable[[], dict[str, AccountRow]],
        deployment_started_at: datetime,
        persist_account_items: Callable[[AccountRow, list[ContentItem], str], int],
        touch_covered_accounts: Callable[[list[str], str], int],
        release_to_fxtwitter: Callable[[list[str], str], int],
        log_event: Callable[[str, dict[str, Any]], None],
        force_all: bool = False,
    ) -> dict[str, int]:
        self.reload_if_due(active_accounts_loader, force=force_all)
        totals = {"slots_polled": 0, "slots_ok": 0, "slots_failed": 0, "polled": 0, "accepted": 0, "new_tweets": 0}
        now = self._monotonic()
        for slot in self.slots:
            if not slot.is_active():
                continue
            if slot.client.circuit.is_open():
                slot.next_due_monotonic = now + max(1.0, slot.client.circuit.seconds_until_probe())
                continue
            if not force_all and now < slot.next_due_monotonic:
                continue
            stats = self.poll_slot(
                slot,
                deployment_started_at=deployment_started_at,
                persist_account_items=persist_account_items,
                touch_covered_accounts=touch_covered_accounts,
                release_to_fxtwitter=release_to_fxtwitter,
                log_event=log_event,
            )
            totals["slots_polled"] += 1
            if stats["ok"]:
                totals["slots_ok"] += 1
            else:
                totals["slots_failed"] += 1
            totals["polled"] += stats["polled"]
            totals["accepted"] += stats["accepted"]
            totals["new_tweets"] += stats["new_tweets"]
            now = self._monotonic()
        return totals

    def poll_slot(
        self,
        slot: HotTopicXListSlot,
        *,
        deployment_started_at: datetime,
        persist_account_items: Callable[[AccountRow, list[ContentItem], str], int],
        touch_covered_accounts: Callable[[list[str], str], int],
        release_to_fxtwitter: Callable[[list[str], str], int],
        log_event: Callable[[str, dict[str, Any]], None],
    ) -> dict[str, Any]:
        started_iso = _utc_now().isoformat()
        try:
            result = slot.client.fetch_list_timeline()
        except Exception as exc:
            result = XListPollResult(
                ok=False,
                attempt_url=slot.client.list_url,
                error=f"X List poll exception: {type(exc).__name__}: {str(exc)[:180]}",
            )
        now_done = self._monotonic()
        now_iso = _utc_now().isoformat()

        if not result.ok:
            slot.failed_rounds += 1
            slot.last_error = result.error or "unknown error"
            with self._lock:
                covered_handles = sorted(self._slot_covered_handles(slot))
            print(
                f"[odaily] hottopic list-ssr[{slot.slot}/{slot.client.list_id}] failed "
                f"status={result.status_code or '-'} error={slot.last_error}",
                flush=True,
            )
            if result.circuit_opened:
                print(
                    f"[odaily] hottopic list-ssr[{slot.slot}/{slot.client.list_id}] circuit opened "
                    f"cooldown={int(result.wait_seconds)}s releasing={len(covered_handles)} accounts to fxtwitter",
                    flush=True,
                )
                try:
                    log_event(
                        "x_list_circuit_opened",
                        {
                            "slot": slot.slot,
                            "list_id": slot.client.list_id,
                            "status_code": result.status_code,
                            "error": slot.last_error,
                            "cooldown_seconds": int(result.wait_seconds),
                            "released_accounts": len(covered_handles),
                        },
                    )
                except Exception:
                    pass
                if covered_handles:
                    try:
                        release_to_fxtwitter(covered_handles, now_iso)
                    except Exception as exc:
                        print(
                            f"[odaily] hottopic list-ssr[{slot.slot}/{slot.client.list_id}] "
                            f"release_to_fxtwitter failed: {exc}",
                            flush=True,
                        )
            slot.next_due_monotonic = now_done + (result.wait_seconds if result.wait_seconds > 0 else self._next_poll_delay())
            return {"ok": False, "polled": 0, "accepted": 0, "new_tweets": 0}

        slot.ok_rounds += 1
        slot.last_ok_at = now_iso
        slot.last_error = None
        slot.next_due_monotonic = now_done + self._next_poll_delay()

        if result.circuit_recovered:
            print(
                f"[odaily] hottopic list-ssr[{slot.slot}/{slot.client.list_id}] recovered "
                f"entries={result.entries_count}",
                flush=True,
            )
            try:
                log_event(
                    "x_list_circuit_recovered",
                    {
                        "slot": slot.slot,
                        "list_id": slot.client.list_id,
                        "entries_count": result.entries_count,
                    },
                )
            except Exception:
                pass

        with self._lock:
            covered_set = self._slot_covered_handles(slot)
            active_accounts = {h: self._active_accounts_cache[h] for h in covered_set if h in self._active_accounts_cache}

        include_investment_materials = module_active("investment_leads")
        active_authors = 0
        ingested_accounts: set[str] = set()
        accepted_total = 0
        new_tweets_total = 0

        for account_lower in sorted(covered_set):
            account_row = active_accounts.get(account_lower)
            if account_row is None:
                continue
            candidates = result.candidates_by_author.get(account_lower, [])
            if not candidates:
                continue
            active_authors += 1
            unseen_candidates = [c for c in candidates if not self._is_seen(c.tweet_id)]
            if not unseen_candidates:
                continue
            content_items: list[ContentItem] = []
            seen_to_mark: list[str] = []
            for cand in unseen_candidates:
                raw_payload = cand.raw_payload if isinstance(cand.raw_payload, dict) else {}
                item = item_to_content(
                    account_row,
                    raw_payload,
                    cutoff=deployment_started_at,
                    include_investment_materials=include_investment_materials,
                )
                seen_to_mark.append(cand.tweet_id)
                if item is not None:
                    content_items.append(item)
            if not content_items:
                self._remember_seen(seen_to_mark)
                continue
            try:
                accepted = persist_account_items(account_row, content_items, started_iso)
            except Exception as exc:
                print(
                    f"[odaily] hottopic list-ssr[{slot.slot}/{slot.client.list_id}] "
                    f"persist failed account=@{account_row.screen_name}: {exc}",
                    flush=True,
                )
                continue
            self._remember_seen(seen_to_mark)
            ingested_accounts.add(account_lower)
            accepted_total += int(accepted)
            new_tweets_total += len(content_items)

        covered_frozen = frozenset(covered_set)
        touch_due = (
            slot.ok_rounds == 1
            or (now_done - slot.last_touch_monotonic) >= self.account_touch_interval_seconds
            or covered_frozen != slot.last_touched_handles
        )
        if touch_due:
            quiet_handles = sorted(covered_set - ingested_accounts)
            if quiet_handles:
                try:
                    touch_covered_accounts(quiet_handles, now_iso)
                except Exception as exc:
                    print(
                        f"[odaily] hottopic list-ssr[{slot.slot}/{slot.client.list_id}] "
                        f"touch_covered_accounts failed: {exc}",
                        flush=True,
                    )
            slot.last_touch_monotonic = now_done
            slot.last_touched_handles = covered_frozen

        if slot.ok_rounds == 1 or slot.ok_rounds % 20 == 0 or new_tweets_total > 0:
            print(
                f"[odaily] hottopic list-ssr[{slot.slot}/{slot.client.list_id}] "
                f"round={slot.ok_rounds} entries={result.entries_count} "
                f"candidates={result.total_candidates} active_authors={active_authors} "
                f"covered={len(covered_set)} new_accounts={len(ingested_accounts)} new_tweets={new_tweets_total}",
                flush=True,
            )
        return {
            "ok": True,
            "polled": len(covered_set),
            "accepted": accepted_total,
            "new_tweets": new_tweets_total,
        }

    def health_snapshot(self) -> dict[str, Any]:
        with self._lock:
            slots_info = []
            for slot in self.slots:
                slots_info.append(
                    {
                        "slot": slot.slot,
                        "listId": slot.client.list_id,
                        "active": slot.is_active(),
                        "memberCount": len(slot.member_handles) if slot.member_handles is not None else None,
                        "circuitOpen": slot.client.circuit.is_open(),
                        "circuitReason": slot.client.circuit.open_reason(),
                        "okRounds": slot.ok_rounds,
                        "failedRounds": slot.failed_rounds,
                        "lastOkAt": slot.last_ok_at,
                        "lastError": slot.last_error,
                    }
                )
            covered = self.healthy_covered_accounts()
            return {
                "enabled": True,
                "pollIntervalSeconds": self.poll_interval_seconds,
                "pollJitterSeconds": self.poll_jitter_seconds,
                "healthyCoveredCount": None if covered is None else len(covered),
                "slots": slots_info,
            }

    def close(self) -> None:
        for slot in self.slots:
            slot.client.close()


def build_hottopic_x_list_manager_from_env(
    *,
    settings: HotTopicXListSettings | None = None,
    monotonic: Callable[[], float] = time.monotonic,
) -> HotTopicXListManager | None:
    cfg = settings or load_hottopic_x_list_settings()
    if not cfg.enabled:
        return None
    env_map = _load_slot_env_map(cfg)
    auth_slots: list[XListAuthSlot] = parse_x_list_auth_slots(env_map)
    if not auth_slots:
        print("[odaily] hottopic list-ssr enabled but no valid X List credentials found; using fxtwitter only", flush=True)
        return None

    has_numbered = any(
        f"ID_{slot.slot}" in key
        for slot in auth_slots
        for key in env_map
    )
    now = monotonic()
    slots: list[HotTopicXListSlot] = []
    step = cfg.poll_interval_seconds / max(1, len(auth_slots))
    for idx, auth in enumerate(auth_slots):
        client = XListSSRClient(
            list_id=auth.list_id,
            auth_token=auth.auth_token,
            ct0=auth.ct0,
            auth_env_file=cfg.auth_env_file,
            timeout_seconds=cfg.timeout_seconds,
            circuit=XListCircuitBreaker(
                transient_cooldown_seconds=cfg.transient_cooldown_seconds,
                auth_cooldown_seconds=cfg.auth_cooldown_seconds,
            ),
            slot_suffix=f"_{auth.slot}" if has_numbered else "",
        )
        slots.append(
            HotTopicXListSlot(
                slot=auth.slot,
                client=client,
                next_due_monotonic=now + idx * step,
            )
        )
    return HotTopicXListManager(
        slots=slots,
        members_files=cfg.members_files,
        poll_interval_seconds=cfg.poll_interval_seconds,
        poll_jitter_seconds=cfg.poll_jitter_seconds,
        config_reload_seconds=cfg.config_reload_seconds,
        account_touch_interval_seconds=cfg.account_touch_interval_seconds,
        monotonic=monotonic,
    )
