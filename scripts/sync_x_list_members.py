"""Serial multi-slot X List member sync using Playwright with strict rate-limit and auth guards."""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import signal
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from packages.x_capture.list_ssr import (
    DEFAULT_X_LIST_AUTH_PREFIXES,
    load_x_list_auth_env,
    parse_x_list_auth_slots,
)

CST = timezone(timedelta(hours=8))

STOP_REDIRECT_TOKENS = (
    "/login",
    "/i/flow/login",
    "/account/access",
    "/account/suspended",
    "/i/flow/consent",
    "/challenge",
    "/verify",
    "/locked",
)

_stop = False


def _on_signal(signum: int, _frame: Any) -> None:
    global _stop
    _stop = True
    print(f"[x-list-sync] received signal={signum}, stopping cleanly after current step", flush=True)


def now_cst() -> str:
    return datetime.now(CST).isoformat(timespec="seconds")


def append_log(log_path: Path, rec: dict[str, Any]) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def save_state(state_path: Path, state: dict[str, Any]) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state["updated_at_cst"] = now_cst()
    tmp = state_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(state_path)


def load_prior_state(state_path: Path, *, list_id: str) -> dict[str, Any]:
    if not state_path.exists():
        return {}
    try:
        payload = json.loads(state_path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(payload, dict):
        return {}
    if str(payload.get("list_id") or "").strip() != str(list_id).strip():
        return {}
    return payload


def extract_handles_from_json(obj: Any) -> list[str]:
    found: set[str] = set()

    def walk(n: Any) -> None:
        if isinstance(n, dict):
            if n.get("__typename") == "User":
                c = n.get("core") if isinstance(n.get("core"), dict) else {}
                l = n.get("legacy") if isinstance(n.get("legacy"), dict) else {}
                sn = str(c.get("screen_name") or l.get("screen_name") or "").strip()
                if sn:
                    found.add(sn)
            for v in n.values():
                walk(v)
        elif isinstance(n, list):
            for v in n:
                walk(v)

    walk(obj)
    return sorted(found, key=str.lower)


def find_handle_action_button(dlg: Any, handle_lc: str) -> dict[str, Any]:
    """Locate the exact Add/Remove button for handle_lc inside dlg (EN/ZH UI compatible)."""
    return dlg.evaluate(
        """(el, target) => {
            const btns = Array.from(el.querySelectorAll('button')).filter(b => {
                const t = (b.innerText || '').trim();
                return /^(Add|Remove|添加|加入|移除|删除|新增)$/i.test(t);
            });
            const seenRows = [];
            for (const b of btns) {
                let p = b;
                for (let i = 0; i < 6 && p.parentElement && p.parentElement !== el; i++) {
                    p = p.parentElement;
                    if ((p.innerText || '').includes('@')) break;
                }
                const links = Array.from(p.querySelectorAll('a[href]')).map(a => (a.getAttribute('href') || '').toLowerCase());
                const text = (p.innerText || '').replace(/\\s+/g, ' ').trim();
                const exactHref = links.includes('/' + target);
                const exactAt = new RegExp('(^|\\\\s)@' + target + '(\\\\s|$)', 'i').test(text);
                const rawLabel = (b.innerText || '').trim();
                seenRows.push({btn: rawLabel, links: links.slice(0, 3), text: text.slice(0, 80)});
                if (exactHref && exactAt) {
                    const idx = Array.from(el.querySelectorAll('button')).indexOf(b);
                    const isRemove = /^(remove|移除|删除)$/i.test(rawLabel);
                    return {found: true, action: isRemove ? 'remove' : 'add', label: rawLabel, btnIndex: idx, rowText: text.slice(0, 100), totalActionBtns: btns.length};
                }
            }
            return {found: false, totalActionBtns: btns.length, sampleRows: seenRows.slice(0, 5)};
        }""",
        handle_lc,
    )


def open_manage_members_dialog(page: Any, list_id: str) -> Any:
    edit_btn = page.get_by_role("link", name=re.compile(r"Edit List|编辑列表|編輯列表", re.I)).or_(
        page.get_by_role("button", name=re.compile(r"Edit List|编辑列表|編輯列表", re.I))
    )
    try:
        edit_btn.first.wait_for(state="visible", timeout=20000)
        edit_btn.first.click()
        print("[x-list-sync] clicked Edit List", flush=True)
    except Exception as exc:
        print(f"[x-list-sync] Edit List not visible ({type(exc).__name__}), url={page.url} title={page.title()!r}", flush=True)
        page.goto(f"https://x.com/i/lists/{list_id}/info", wait_until="domcontentloaded", timeout=30000)
    mm = page.get_by_text(re.compile(r"Manage members|管理成员|管理成員", re.I))
    mm.first.wait_for(state="visible", timeout=15000)
    mm.first.click()
    print("[x-list-sync] clicked Manage members", flush=True)
    dlg = page.locator('[role="dialog"]').last
    dlg.wait_for(state="visible", timeout=15000)
    page.wait_for_timeout(2000)
    return dlg


def export_hottopic_split(slots: list[str], state_dir: Path) -> int:
    dsn = (os.getenv("ODAILY_POSTGRES_DSN") or "").strip()
    if not dsn:
        raise RuntimeError("ODAILY_POSTGRES_DSN is required for --export-hottopic-split")
    import psycopg

    with psycopg.connect(dsn) as conn:
        rows = conn.execute(
            "SELECT screen_name, screen_name_lower, cumulative_content_count "
            "FROM hottopic.hottopic_accounts "
            "WHERE status='followed' AND (hot_topic_enabled=true OR market_sentiment_enabled=true) "
            "ORDER BY cumulative_content_count DESC, screen_name_lower ASC"
        ).fetchall()

    # Preserve existing slot assignments so already-synced members never migrate between lists.
    assigned_slot: dict[str, str] = {}
    for slot in slots:
        state_path = state_dir / f"sync_state_{slot}.json"
        if not state_path.exists():
            continue
        try:
            payload = json.loads(state_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(payload, dict):
            continue
        for key in ("existing_members", "added", "skipped_existing"):
            for item in payload.get(key) or []:
                handle = str(item.get("username") if isinstance(item, dict) else item).strip().lstrip("@").lower()
                if handle and handle not in assigned_slot:
                    assigned_slot[handle] = slot

    state_dir.mkdir(parents=True, exist_ok=True)
    buckets: dict[str, list[dict[str, Any]]] = {slot: [] for slot in slots}
    unassigned: list[dict[str, Any]] = []
    preserved = 0
    for screen_name, screen_name_lower, content_count in rows:
        entry = {
            "username": str(screen_name).strip(),
            "username_lower": str(screen_name_lower).strip().lower(),
            "cumulative_content_count": int(content_count or 0),
        }
        prev_slot = assigned_slot.get(entry["username_lower"])
        if prev_slot is not None and prev_slot in buckets:
            buckets[prev_slot].append(entry)
            preserved += 1
        else:
            unassigned.append(entry)

    for entry in unassigned:
        # Assign to the slot with the fewest targets (tie-break by slot order).
        target_slot = min(slots, key=lambda s: (len(buckets[s]), slots.index(s)))
        buckets[target_slot].append(entry)

    summary: dict[str, int] = {}
    for slot in slots:
        target_path = state_dir / f"targets_{slot}.json"
        tmp = target_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(buckets[slot], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(target_path)
        summary[slot] = len(buckets[slot])

    print(
        json.dumps(
            {
                "exported_at_cst": now_cst(),
                "total": len(rows),
                "preserved": preserved,
                "newly_assigned": len(unassigned),
                "slots": summary,
                "state_dir": str(state_dir),
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    return 0


def sync_one_slot(
    *,
    slot_name: str,
    list_id: str,
    auth_token: str,
    ct0: str,
    targets_path: Path,
    state_path: Path,
    log_path: Path,
    dry_run: bool,
    limit: int,
    min_delay: float,
    max_delay: float,
    max_consec_fail: int,
) -> int:
    from playwright.sync_api import sync_playwright

    targets = json.loads(targets_path.read_text(encoding="utf-8"))
    if not isinstance(targets, list):
        raise RuntimeError(f"targets file must be a JSON list: {targets_path}")

    prior = load_prior_state(state_path, list_id=list_id)
    prior_added = list(prior.get("added") or [])
    prior_existing = list(prior.get("existing_members") or [])
    prior_skipped = list(prior.get("skipped_existing") or [])
    prior_not_found = list(prior.get("not_found") or [])
    prior_failed = list(prior.get("failed") or [])

    state: dict[str, Any] = {
        "mode": "dry_run" if dry_run else "apply",
        "status": "starting",
        "stop_reason": None,
        "slot": slot_name,
        "list_id": list_id,
        "started_at_cst": prior.get("started_at_cst") or now_cst(),
        "targets_total": len(targets),
        "existing_members": sorted({str(h).lower() for h in prior_existing}),
        "added": list(dict.fromkeys(prior_added)),
        "skipped_existing": list(dict.fromkeys(prior_skipped)),
        "not_found": list(dict.fromkeys(prior_not_found)),
        "failed": list(dict.fromkeys(prior_failed)),
        "remaining": [],
    }
    if not dry_run:
        save_state(state_path, state)

    gql_events: list[dict[str, Any]] = []
    member_api_handles: set[str] = set()
    hard_stop_flag: list[str] = []
    search_membership_seq = [0]

    print(
        f"[x-list-sync][slot={slot_name} list={list_id}] starting "
        f"mode={'dry_run' if dry_run else 'apply'} targets={len(targets)} "
        f"prior_added={len(state['added'])} prior_existing={len(state['existing_members'])}",
        flush=True,
    )

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=False,
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox", "--disable-dev-shm-usage"],
        )
        context = browser.new_context(viewport={"width": 1280, "height": 900}, locale="en-US")
        context.add_cookies(
            [
                {"name": "auth_token", "value": auth_token, "domain": ".x.com", "path": "/", "secure": True, "httpOnly": True, "sameSite": "None"},
                {"name": "ct0", "value": ct0, "domain": ".x.com", "path": "/", "secure": True, "httpOnly": False, "sameSite": "Lax"},
            ]
        )
        page = context.new_page()

        def on_response(resp: Any) -> None:
            parsed = urlparse(resp.url)
            if "/graphql/" not in parsed.path:
                return
            op = parsed.path.split("/")[-1]
            st = resp.status
            op_l = op.lower()
            if st in (401, 403, 429) and any(k in op_l for k in ("list", "member", "search", "typeahead", "user")):
                hard_stop_flag.append(f"{op}:http_{st}")
            if any(k in op_l for k in ("list", "member", "suggested", "search", "typeahead")):
                rec: dict[str, Any] = {"op": op, "method": resp.request.method, "status": st}
                if op == "listMembersQuery" and st == 200 and resp.request.method == "GET":
                    try:
                        hs = extract_handles_from_json(resp.json())
                        member_api_handles.update(h.lower() for h in hs)
                        rec["extracted_handles"] = len(hs)
                    except Exception:
                        pass
                if "searchmembership" in op_l or "suggestedslotsearch" in op_l:
                    search_membership_seq[0] += 1
                gql_events.append(rec)

        page.on("response", on_response)

        try:
            list_url = f"https://x.com/i/lists/{list_id}"
            print(f"[x-list-sync][slot={slot_name}] opening {list_url}", flush=True)
            page.goto(list_url, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(4500)

            cur_path = urlparse(page.url).path.lower()
            if any(tok in cur_path for tok in STOP_REDIRECT_TOKENS):
                state["status"] = "stopped"
                state["stop_reason"] = f"redirect:{cur_path}"
                if not dry_run:
                    save_state(state_path, state)
                print(f"[x-list-sync][slot={slot_name}] STOP redirect={cur_path}", flush=True)
                return 2

            dlg = open_manage_members_dialog(page, list_id)
            page.wait_for_timeout(1500)

            # Scroll Members dialog up to 30 times for 200+ member lists; stop after 2 empty scrolls.
            no_growth = 0
            for _ in range(30):
                prev_cnt = len(member_api_handles)
                try:
                    dlg.evaluate(
                        """(el) => {
                            for (const d of [el, ...el.querySelectorAll('div')]) {
                                if (d.scrollHeight > d.clientHeight + 20) d.scrollTop = d.scrollHeight;
                            }
                        }"""
                    )
                except Exception:
                    break
                page.wait_for_timeout(1100)
                if len(member_api_handles) == prev_cnt:
                    no_growth += 1
                    if no_growth >= 2:
                        break
                else:
                    no_growth = 0

            existing_lc = {str(h).lower() for h in state["existing_members"]}
            existing_lc.update(h.lower() for h in state["added"])
            existing_lc.update(h.lower() for h in state["skipped_existing"])
            existing_lc.update(member_api_handles)
            not_found_lc = {str(h).lower() for h in state["not_found"]}

            skipped = sorted(
                {t["username"] for t in targets if t["username_lower"] in existing_lc},
                key=str.lower,
            )
            to_add = [
                t
                for t in targets
                if t["username_lower"] not in existing_lc and t["username_lower"] not in not_found_lc
            ]
            state["existing_members"] = sorted(existing_lc)
            state["skipped_existing"] = list(dict.fromkeys([*state["skipped_existing"], *skipped]))
            state["remaining"] = [t["username"] for t in to_add]
            print(
                f"[x-list-sync][slot={slot_name}] api_members={len(member_api_handles)} "
                f"known_members={len(existing_lc)} skipped_targets={len(skipped)} "
                f"prior_not_found={len(not_found_lc)} to_add={len(to_add)}",
                flush=True,
            )

            if dry_run:
                print(
                    f"[x-list-sync][slot={slot_name}] DRY-RUN OK url={page.url} "
                    f"to_add={len(to_add)} sample={[t['username'] for t in to_add[:10]]}",
                    flush=True,
                )
                return 0

            sug_tab = dlg.get_by_role("tab", name=re.compile(r"Suggested|已推荐|推荐|推薦", re.I))
            if sug_tab.count() > 0:
                sug_tab.first.click()
                page.wait_for_timeout(1500)

            search_input = dlg.locator('input[placeholder*="Search" i], input[placeholder*="搜索"], input[type="search"]').first
            search_input.wait_for(state="visible", timeout=10000)

            batch = to_add[:limit] if limit > 0 else to_add
            consec_fail = 0
            consec_not_found = 0
            state["status"] = "running"
            save_state(state_path, state)

            for idx, item in enumerate(batch, 1):
                if _stop:
                    state["stop_reason"] = "signal_stop"
                    break
                if hard_stop_flag:
                    state["stop_reason"] = f"circuit:{hard_stop_flag[0]}"
                    print(f"[x-list-sync][slot={slot_name}] STOP hard_stop={hard_stop_flag}", flush=True)
                    break

                handle = item["username"]
                handle_lc = item["username_lower"]
                seq_before = search_membership_seq[0]

                try:
                    search_input.click()
                    search_input.press("Control+a")
                    search_input.press("Backspace")
                    page.wait_for_timeout(350)
                    search_input.type(handle, delay=55)

                    deadline = time.monotonic() + 8.0
                    while time.monotonic() < deadline and search_membership_seq[0] < seq_before + 1:
                        page.wait_for_timeout(250)
                    page.wait_for_timeout(1200)

                    if hard_stop_flag:
                        state["stop_reason"] = f"circuit:{hard_stop_flag[0]}"
                        append_log(log_path, {"ts_cst": now_cst(), "slot": slot_name, "handle": handle, "result": "hard_stop", "detail": hard_stop_flag[0]})
                        print(f"[x-list-sync][slot={slot_name}] STOP during search hard_stop={hard_stop_flag}", flush=True)
                        break

                    match = find_handle_action_button(dlg, handle_lc)
                    if not match.get("found"):
                        page.wait_for_timeout(1500)
                        match = find_handle_action_button(dlg, handle_lc)

                    if not match.get("found"):
                        state["not_found"].append(handle)
                        not_found_lc.add(handle_lc)
                        append_log(log_path, {"ts_cst": now_cst(), "slot": slot_name, "handle": handle, "result": "not_found", "detail": match})
                        print(f"[x-list-sync][slot={slot_name}] [{idx}/{len(batch)}] @{handle} NOT_FOUND totalActionBtns={match.get('totalActionBtns')}", flush=True)
                        if int(match.get("totalActionBtns") or 0) > 0:
                            # Search worked; handle genuinely missing/renamed on X.
                            consec_fail = 0
                            consec_not_found += 1
                        else:
                            consec_fail += 1
                            consec_not_found += 1
                    elif match["action"] == "remove":
                        state["skipped_existing"].append(handle)
                        existing_lc.add(handle_lc)
                        append_log(log_path, {"ts_cst": now_cst(), "slot": slot_name, "handle": handle, "result": "already_member"})
                        print(f"[x-list-sync][slot={slot_name}] [{idx}/{len(batch)}] @{handle} ALREADY_MEMBER", flush=True)
                        consec_fail = 0
                        consec_not_found = 0
                    else:
                        gql_click_before = len(gql_events)
                        dlg.locator("button").nth(match["btnIndex"]).click()
                        page.wait_for_timeout(2500)
                        if hard_stop_flag:
                            state["stop_reason"] = f"circuit:{hard_stop_flag[0]}"
                            append_log(log_path, {"ts_cst": now_cst(), "slot": slot_name, "handle": handle, "result": "hard_stop", "detail": hard_stop_flag[0]})
                            print(f"[x-list-sync][slot={slot_name}] STOP after Add hard_stop={hard_stop_flag}", flush=True)
                            break
                        new_gql = gql_events[gql_click_before:]
                        post_ok = any(g.get("method") == "POST" and g.get("status") == 200 for g in new_gql)
                        after = find_handle_action_button(dlg, handle_lc)
                        flipped = bool(after.get("found") and after.get("action") == "remove")
                        if flipped or post_ok:
                            state["added"].append(handle)
                            existing_lc.add(handle_lc)
                            append_log(log_path, {"ts_cst": now_cst(), "slot": slot_name, "handle": handle, "result": "added", "flipped": flipped, "post_ok": post_ok, "gql": new_gql})
                            print(f"[x-list-sync][slot={slot_name}] [{idx}/{len(batch)}] @{handle} ADDED flipped={flipped} post_ok={post_ok} total_added={len(state['added'])}", flush=True)
                            consec_fail = 0
                            consec_not_found = 0
                        else:
                            state["failed"].append(handle)
                            append_log(log_path, {"ts_cst": now_cst(), "slot": slot_name, "handle": handle, "result": "add_unconfirmed", "after": after, "gql": new_gql})
                            print(f"[x-list-sync][slot={slot_name}] [{idx}/{len(batch)}] @{handle} ADD_UNCONFIRMED gql={new_gql}", flush=True)
                            consec_fail += 1
                            consec_not_found = 0
                except Exception as exc:
                    state["failed"].append(handle)
                    append_log(log_path, {"ts_cst": now_cst(), "slot": slot_name, "handle": handle, "result": "exception", "error": f"{type(exc).__name__}: {str(exc)[:180]}"})
                    print(f"[x-list-sync][slot={slot_name}] [{idx}/{len(batch)}] @{handle} EXCEPTION {type(exc).__name__}: {str(exc)[:120]}", flush=True)
                    consec_fail += 1

                state["existing_members"] = sorted(existing_lc)
                state["remaining"] = [
                    t["username"]
                    for t in targets
                    if t["username_lower"] not in existing_lc and t["username_lower"] not in not_found_lc
                ]
                save_state(state_path, state)

                if consec_fail >= max_consec_fail:
                    state["stop_reason"] = f"consec_fail_{consec_fail}"
                    print(f"[x-list-sync][slot={slot_name}] STOP consec_fail={consec_fail}", flush=True)
                    break
                if consec_not_found >= 12:
                    state["stop_reason"] = f"consec_not_found_{consec_not_found}"
                    print(f"[x-list-sync][slot={slot_name}] STOP consec_not_found={consec_not_found}", flush=True)
                    break

                if idx < len(batch) and not _stop:
                    delay = random.uniform(min_delay, max_delay)
                    end_t = time.monotonic() + delay
                    while not _stop and time.monotonic() < end_t:
                        time.sleep(min(0.5, end_t - time.monotonic()))

            state["status"] = "completed" if not state["stop_reason"] else "stopped"
            save_state(state_path, state)
            print(
                f"[x-list-sync][slot={slot_name}] DONE status={state['status']} stop_reason={state['stop_reason']} "
                f"added={len(state['added'])} skipped={len(state['skipped_existing'])} "
                f"not_found={len(state['not_found'])} failed={len(state['failed'])} remaining={len(state['remaining'])}",
                flush=True,
            )
            return 0 if not state["stop_reason"] or state["stop_reason"] == "signal_stop" else 2
        finally:
            browser.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Serial multi-slot X List member sync")
    parser.add_argument("--env-file", default="/etc/odaily/hottopic-x-list-auth.env")
    parser.add_argument("--slots", default="1,2", help="Comma-separated slot numbers to sync serially")
    parser.add_argument("--state-dir", default="/var/lib/hottopic-x-list")
    parser.add_argument("--targets", default="", help="Override targets JSON path (single-slot)")
    parser.add_argument("--state-file", default="", help="Override sync state JSON path (single-slot)")
    parser.add_argument("--log-file", default="", help="Override sync log JSONL path (single-slot)")
    parser.add_argument("--export-hottopic-split", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--min-delay", type=float, default=20.0)
    parser.add_argument("--max-delay", type=float, default=40.0)
    parser.add_argument("--max-consec-fail", type=int, default=5)
    args = parser.parse_args()

    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)

    slots = [part.strip() for part in str(args.slots).split(",") if part.strip()]
    if not slots:
        raise RuntimeError("--slots must not be empty")
    state_dir = Path(args.state_dir)

    if args.export_hottopic_split:
        return export_hottopic_split(slots, state_dir)

    env_map = load_x_list_auth_env(args.env_file)
    auth_slots = {s.slot: s for s in parse_x_list_auth_slots(env_map, prefixes=DEFAULT_X_LIST_AUTH_PREFIXES)}
    if not auth_slots:
        raise RuntimeError(f"no valid X List credential slots found in {args.env_file}")

    overall_rc = 0
    for slot_name in slots:
        if _stop:
            break
        auth = auth_slots.get(slot_name)
        if auth is None:
            raise RuntimeError(f"slot {slot_name} not found in {args.env_file}; available={sorted(auth_slots)}")
        targets_path = Path(args.targets) if (args.targets and len(slots) == 1) else state_dir / f"targets_{slot_name}.json"
        state_path = Path(args.state_file) if (args.state_file and len(slots) == 1) else state_dir / f"sync_state_{slot_name}.json"
        log_path = Path(args.log_file) if (args.log_file and len(slots) == 1) else state_dir / f"sync_log_{slot_name}.jsonl"
        rc = sync_one_slot(
            slot_name=slot_name,
            list_id=auth.list_id,
            auth_token=auth.auth_token,
            ct0=auth.ct0,
            targets_path=targets_path,
            state_path=state_path,
            log_path=log_path,
            dry_run=args.dry_run,
            limit=args.limit,
            min_delay=args.min_delay,
            max_delay=args.max_delay,
            max_consec_fail=args.max_consec_fail,
        )
        if rc != 0:
            overall_rc = rc
    return overall_rc


if __name__ == "__main__":
    raise SystemExit(main())
