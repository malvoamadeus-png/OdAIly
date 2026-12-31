from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from typing import Any
from urllib.parse import unquote

import numpy as np
from rapidocr_onnxruntime import RapidOCR
import requests

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from wechat_direct_input_test import (  # noqa: E402
    GROUP_PRESETS,
    find_standalone_group_window,
    rank_list_candidates,
    scroll_at,
)
from wechat_search_input_test import (  # noqa: E402
    VK_CONTROL,
    VK_V,
    get_clipboard_text,
    send_hotkey,
    set_clipboard_text,
    verify_header_title,
)
from wechat_window_rapidocr import (  # noqa: E402
    POINT,
    capture_bgr,
    focus_window,
    get_wechat_windows,
    left_click_at,
    run_ocr,
    send_enter,
    user32,
)

DEFAULT_API_BASE = "https://api.odaily.uk"
DEFAULT_TOKEN_FILE = SCRIPT_DIR / ".wechat_contribution_token"
DEFAULT_TEMP_DIR = Path(tempfile.gettempdir()) / "odaily_article_docs"
CF_HDROP = 15
GMEM_MOVEABLE = 0x0002
_SAFE_NAME_RE = re.compile(r"[^\w.\-\u4e00-\u9fff ]+", re.UNICODE)
_MSX_SOURCE_RE = re.compile(r"(?<![A-Za-z0-9])msx(?![A-Za-z0-9])", re.IGNORECASE)
MSX_MUTED_ARTICLE_KEYWORD = "每日观察"
MSX_MUTED_ARTICLE_FORWARD_REASON = "命中 MSX 每日观察屏蔽规则，已静默不转发微信群"


def is_article_forward_muted(item: dict[str, Any]) -> bool:
    """Silently mute MSX articles whose name/text contains 每日观察."""
    is_msx = any(
        _MSX_SOURCE_RE.search(str(source or ""))
        for source in (item.get("customer_name"), item.get("chat_title"))
    )
    if not is_msx:
        return False
    haystacks = (
        str(item.get("document_name") or ""),
        str(item.get("raw_text") or ""),
        str(item.get("forward_text") or ""),
        unquote(str(item.get("source_url") or "")),
    )
    return any(MSX_MUTED_ARTICLE_KEYWORD in text for text in haystacks)


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


# Dedicated WinDLL handle so argtypes never collide with other modules defining LASTINPUTINFO.
_idle_user32 = ctypes.WinDLL("user32", use_last_error=True)
_idle_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_idle_user32.GetLastInputInfo.argtypes = [ctypes.POINTER(_LASTINPUTINFO)]
_idle_user32.GetLastInputInfo.restype = wintypes.BOOL
_idle_kernel32.GetTickCount.argtypes = []
_idle_kernel32.GetTickCount.restype = wintypes.DWORD


def get_desktop_idle_seconds() -> float:
    info = _LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(_LASTINPUTINFO)
    if not _idle_user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    now_ms = int(_idle_kernel32.GetTickCount())
    elapsed_ms = (now_ms - int(info.dwTime)) & 0xFFFFFFFF
    return elapsed_ms / 1000.0


def resolve_token(args: argparse.Namespace) -> str:
    if args.token.strip():
        return args.token.strip()
    env_tok = (os.getenv("WECHAT_CONTRIBUTION_API_TOKEN") or "").strip()
    if env_tok:
        return env_tok
    token_path = Path(args.token_file)
    if token_path.is_file():
        return token_path.read_text(encoding="utf-8").strip()
    return ""

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = ctypes.c_void_p
kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
kernel32.GlobalUnlock.restype = wintypes.BOOL
kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
kernel32.GlobalFree.restype = ctypes.c_void_p

user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.OpenClipboard.restype = wintypes.BOOL
user32.EmptyClipboard.argtypes = []
user32.EmptyClipboard.restype = wintypes.BOOL
user32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
user32.SetClipboardData.restype = ctypes.c_void_p
user32.CloseClipboard.argtypes = []
user32.CloseClipboard.restype = wintypes.BOOL


class DROPFILES(ctypes.Structure):
    _fields_ = [
        ("pFiles", wintypes.DWORD),
        ("pt", POINT),
        ("fNC", wintypes.BOOL),
        ("fWide", wintypes.BOOL),
    ]


def sanitize_local_filename(name: str, fallback: str = "document") -> str:
    base = Path(str(name or "")).name.strip()
    cleaned = _SAFE_NAME_RE.sub("_", base).strip(" ._")
    return cleaned[:120] if cleaned else fallback


def set_clipboard_files(paths: list[Path]) -> None:
    """Place one or more local file paths onto the Windows clipboard as CF_HDROP."""
    abs_paths = [str(p.resolve()) for p in paths]
    if not abs_paths:
        raise ValueError("No files supplied for CF_HDROP clipboard copy.")
    files_blob = ("\0".join(abs_paths) + "\0\0").encode("utf-16-le")
    header = DROPFILES(pFiles=ctypes.sizeof(DROPFILES), pt=POINT(0, 0), fNC=False, fWide=True)
    header_bytes = ctypes.string_at(ctypes.byref(header), ctypes.sizeof(header))
    payload = header_bytes + files_blob

    h_mem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(payload))
    if not h_mem:
        raise RuntimeError("GlobalAlloc failed for CF_HDROP.")
    locked = kernel32.GlobalLock(h_mem)
    if not locked:
        kernel32.GlobalFree(h_mem)
        raise RuntimeError("GlobalLock failed for CF_HDROP.")
    try:
        ctypes.memmove(locked, payload, len(payload))
    finally:
        kernel32.GlobalUnlock(h_mem)

    opened = False
    for _ in range(5):
        if user32.OpenClipboard(None):
            opened = True
            break
        time.sleep(0.05)
    if not opened:
        kernel32.GlobalFree(h_mem)
        raise RuntimeError("OpenClipboard failed for CF_HDROP.")
    try:
        user32.EmptyClipboard()
        if not user32.SetClipboardData(CF_HDROP, h_mem):
            kernel32.GlobalFree(h_mem)
            raise RuntimeError("SetClipboardData(CF_HDROP) failed.")
        # Ownership of h_mem transfers to the OS clipboard on success.
    finally:
        user32.CloseClipboard()


def _format_local_fallback_text(item: dict[str, Any]) -> str:
    server_text = str(item.get("forward_text") or "").strip()
    if server_text:
        return server_text
    display = str(item.get("customer_name") or item.get("chat_title") or "商务客户").strip()
    parts = [f"{display}有稿件"]
    url = str(item.get("source_url") or "").strip()
    if url:
        parts.append(url)
    raw = str(item.get("raw_text") or "").strip()
    if raw:
        cleaned_lines = []
        for line in raw.splitlines():
            no_at = re.sub(r"@\S+", "", line)
            collapsed = re.sub(r"[ \t\u3000]{2,}", " ", no_at).strip()
            if collapsed and collapsed != url:
                cleaned_lines.append(collapsed)
        if cleaned_lines:
            parts.append("\n".join(cleaned_lines))
    return "\n".join(parts)


def claim_articles(
    session: requests.Session,
    api_base: str,
    token: str,
    limit: int = 5,
    *,
    peek: bool = False,
) -> list[dict[str, Any]]:
    resp = session.post(
        f"{api_base.rstrip('/')}/internal/business-articles/claim",
        json={"limit": limit, "peek": bool(peek)},
        headers={"Authorization": f"Bearer {token}"},
        timeout=15,
    )
    resp.raise_for_status()
    payload = resp.json()
    return list((payload.get("data") or {}).get("items") or [])


def download_article_document(
    session: requests.Session,
    api_base: str,
    token: str,
    inbox_id: int,
    document_name: str,
    temp_dir: Path,
) -> Path:
    item_dir = temp_dir / str(int(inbox_id))
    item_dir.mkdir(parents=True, exist_ok=True)
    safe_name = sanitize_local_filename(document_name, fallback=f"article_{inbox_id}")
    dest = item_dir / safe_name
    with session.get(
        f"{api_base.rstrip('/')}/internal/business-articles/document",
        params={"id": inbox_id},
        headers={"Authorization": f"Bearer {token}"},
        stream=True,
        timeout=60,
    ) as resp:
        resp.raise_for_status()
        with dest.open("wb") as fh:
            for chunk in resp.iter_content(chunk_size=65536):
                if chunk:
                    fh.write(chunk)
    return dest


def cleanup_temp_file(local_file: Path | None) -> None:
    if local_file is None:
        return
    try:
        local_file.unlink(missing_ok=True)
        parent = local_file.parent
        if parent.name.isdigit() and parent.is_dir():
            try:
                parent.rmdir()
            except OSError:
                pass
    except OSError:
        pass


def ack_article(
    session: requests.Session,
    api_base: str,
    token: str,
    inbox_id: int,
    *,
    ok: bool,
    note: str = "",
    muted: bool = False,
) -> None:
    payload: dict[str, Any] = {"id": int(inbox_id), "ok": bool(ok), "note": note[:300]}
    if muted:
        payload["muted"] = True
    resp = session.post(
        f"{api_base.rstrip('/')}/internal/business-articles/ack",
        json=payload,
        headers={"Authorization": f"Bearer {token}"},
        timeout=15,
    )
    resp.raise_for_status()


def focus_pow_chat(
    args: argparse.Namespace,
    ocr_engine: RapidOCR,
    *,
    group_key: str = "pow",
) -> tuple[int, int, int, int, int, int, int, int]:
    """Locate and focus 星球日报🌏新POW群. Returns (hwnd, cx, cy, cw, ch, pane_x, pane_w, prev_fg)."""
    preset = GROUP_PRESETS[group_key]
    required_tokens = list(preset["verify_tokens"])  # type: ignore[arg-type]
    forbid_tokens = list(preset["forbid_tokens"])  # type: ignore[arg-type]
    list_hints = list(preset["list_hints"])  # type: ignore[arg-type]
    prefer_blue = bool(preset["prefer_blue_emoji"])

    windows = get_wechat_windows()
    if not windows:
        raise RuntimeError("No visible Weixin.exe window found.")

    standalone_win = find_standalone_group_window(windows, required_tokens, forbid_tokens)
    prev_fg = int(user32.GetForegroundWindow() or 0)
    if standalone_win is not None:
        win = standalone_win
        if win.get("minimized"):
            raise RuntimeError("Standalone 新POW群 window is minimized.")
        hwnd = int(win["hwnd"])
        if not focus_window(hwnd):
            raise RuntimeError("Failed to focus standalone 新POW群 window.")
        time.sleep(0.15)
        cx, cy, cw, ch = int(win["client_x"]), int(win["client_y"]), int(win["client_w"]), int(win["client_h"])
        return hwnd, cx, cy, cw, ch, cx, cw, prev_fg

    main_windows = [w for w in windows if str(w.get("title") or "").strip() == "微信"] or windows
    forced_hwnd = int(getattr(args, "hwnd", 0) or 0)
    if forced_hwnd:
        matched = [w for w in windows if int(w["hwnd"]) == forced_hwnd]
        if not matched:
            raise RuntimeError(f"No visible Weixin.exe window with hwnd={forced_hwnd}.")
        win = matched[0]
    else:
        idx = max(1, min(len(main_windows), int(args.window_index)))
        win = main_windows[idx - 1]
    if win.get("minimized"):
        raise RuntimeError("Main WeChat window is minimized.")
    hwnd = int(win["hwnd"])
    if not focus_window(hwnd):
        raise RuntimeError("Failed to focus main WeChat window.")
    time.sleep(0.15)
    cx, cy, cw, ch = int(win["client_x"]), int(win["client_y"]), int(win["client_w"]), int(win["client_h"])
    pane_x = cx + int(cw * args.chat_pane_left_ratio)
    pane_w = max(1, cw - int(cw * args.chat_pane_left_ratio))

    def read_header() -> tuple[bool, str]:
        hdr_y = cy + int(ch * args.header_top_ratio)
        hdr_h = max(1, int(ch * (args.header_bottom_ratio - args.header_top_ratio)))
        hdr_bgr = capture_bgr(pane_x, hdr_y, int(pane_w * 0.85), hdr_h)
        lines = run_ocr(ocr_engine, hdr_bgr, args.scale, min_score=args.min_score)
        raw = " | ".join(line["text"] for line in lines)
        ok, _ = verify_header_title(raw, required_tokens, forbid_tokens)
        return ok, raw

    ok, raw = read_header()
    if ok:
        return hwnd, cx, cy, cw, ch, pane_x, pane_w, prev_fg

    list_x = cx + int(cw * args.list_left_ratio)
    list_y = cy + int(ch * args.list_top_ratio)
    list_w = max(1, int(cw * (args.list_right_ratio - args.list_left_ratio)))
    list_h = max(1, int(ch * (args.list_bottom_ratio - args.list_top_ratio)))
    prev_list_bgr: np.ndarray | None = None

    for page in range(max(0, args.max_scroll_pages) + 1):
        list_bgr = capture_bgr(list_x, list_y, list_w, list_h)
        if prev_list_bgr is not None:
            diff = float(np.mean(np.abs(list_bgr.astype(np.int16) - prev_list_bgr.astype(np.int16))))
            if diff < 1.5:
                break
        prev_list_bgr = list_bgr
        list_lines = run_ocr(ocr_engine, list_bgr, args.scale, min_score=args.min_score)
        cands = rank_list_candidates(
            list_lines,
            list_bgr,
            list_hints=list_hints,
            forbid_tokens=forbid_tokens,
            prefer_blue_emoji=prefer_blue,
        )
        for cand in cands[:3]:
            tx = list_x + (int(cand["left"]) + int(cand["right"])) // 2
            ty = list_y + (int(cand["top"]) + int(cand["bottom"])) // 2
            left_click_at(tx, ty)
            time.sleep(0.45)
            ok_post, _ = read_header()
            if ok_post:
                return hwnd, cx, cy, cw, ch, pane_x, pane_w, prev_fg
        if page < max(0, args.max_scroll_pages):
            scroll_at(list_x + list_w // 2, list_y + list_h // 2, -5)
            time.sleep(0.35)

    raise RuntimeError(f'Could not locate "{preset["label"]}" in WeChat left list (last header="{raw}").')


def send_text_and_optional_file(
    args: argparse.Namespace,
    ocr_engine: RapidOCR,
    *,
    text: str,
    file_path: Path | None,
    group_key: str = "pow",
) -> None:
    hwnd, cx, cy, cw, ch, pane_x, pane_w, prev_fg = focus_pow_chat(args, ocr_engine, group_key=group_key)
    input_x = pane_x + pane_w // 2
    input_y = cy + int(ch * args.input_click_y_ratio)
    saved_cursor = POINT(0, 0)
    has_saved_cursor = bool(user32.GetCursorPos(ctypes.byref(saved_cursor)))
    prior_clipboard = get_clipboard_text()
    try:
        if text:
            left_click_at(input_x, input_y)
            time.sleep(0.15)
            set_clipboard_text(text)
            send_hotkey(VK_CONTROL, VK_V)
            time.sleep(0.35)
            if not args.dry_run:
                send_enter(args.ctrl_enter)
                time.sleep(0.35)
        if file_path is not None and file_path.is_file():
            left_click_at(input_x, input_y)
            time.sleep(0.15)
            set_clipboard_files([file_path])
            send_hotkey(VK_CONTROL, VK_V)
            time.sleep(0.60)
            if not args.dry_run:
                send_enter(args.ctrl_enter)
                time.sleep(0.40)
    finally:
        if prior_clipboard is not None and not args.no_restore_clipboard:
            try:
                set_clipboard_text(prior_clipboard)
            except Exception:
                pass
        if has_saved_cursor:
            user32.SetCursorPos(int(saved_cursor.x), int(saved_cursor.y))
        if prev_fg and prev_fg != hwnd and not args.no_restore_focus:
            focus_window(prev_fg)


def poll_and_send_post_dedup_once(*, session: requests.Session, api_base: str, token: str,
                                  session_id: str, ocr_engine: RapidOCR, args: argparse.Namespace) -> int:
    """Deliver current online-only post-dedup alerts to the verified newsflash group."""
    if args.dry_run:
        return 0
    headers = {"Authorization": f"Bearer {token}"}
    url = api_base.rstrip("/") + "/internal/post-dedup/wechat/"
    response = session.post(url + "poll", headers=headers, json={"session_id":session_id,
        "ready":get_desktop_idle_seconds() >= args.idle_seconds}, timeout=12)
    response.raise_for_status()
    items = response.json()["data"]["items"]
    for item in items:
        ok = False
        note = ""
        try:
            send_text_and_optional_file(args, ocr_engine, text=str(item["message"]),file_path=None,group_key="kuaixun")
            ok = True
            print(f"[post-dedup] sent alert={item['id']}")
        except Exception as exc:
            note = str(exc)
            print(f"[post-dedup] failed alert={item['id']}: {exc}", file=sys.stderr)
        response = session.post(url + "ack",headers=headers,json={"id":item["id"],"session_id":session_id,"ok":ok,"note":note},timeout=12)
        response.raise_for_status()
    return len(items)


def poll_and_send_hottopic_once(*, session: requests.Session, api_base: str, token: str,
                                session_id: str, ocr_engine: RapidOCR, args: argparse.Namespace) -> int:
    """Deliver first-crossing HotTopic alerts to the verified study group."""
    if args.dry_run:
        return 0
    headers = {"Authorization": f"Bearer {token}"}
    url = api_base.rstrip("/") + "/internal/hottopic/wechat/"
    response = session.post(url + "poll", headers=headers, json={"session_id":session_id,
        "ready":get_desktop_idle_seconds() >= args.idle_seconds}, timeout=12)
    response.raise_for_status()
    items = response.json()["data"]["items"]
    for item in items:
        ok = False
        note = ""
        try:
            send_text_and_optional_file(args, ocr_engine, text=str(item["message"]),file_path=None,group_key="team0802")
            ok = True
            print(f"[hottopic] sent alert={item['id']}")
        except Exception as exc:
            note = str(exc)
            print(f"[hottopic] failed alert={item['id']}: {exc}", file=sys.stderr)
        response = session.post(url + "ack",headers=headers,json={"id":item["id"],"session_id":session_id,"ok":ok,"note":note},timeout=12)
        response.raise_for_status()
    return len(items)


def poll_and_forward_articles_tick(
    *,
    session: requests.Session,
    api_base: str,
    token: str,
    ocr_engine: RapidOCR,
    args: argparse.Namespace,
    limit: int = 5,
    temp_dir: Path = DEFAULT_TEMP_DIR,
) -> tuple[int, bool]:
    """Claim pending business articles and forward them to 新POW群.

    Returns ``(processed_count, waiting_for_idle)``. When the desktop is busy,
    this performs a lightweight non-claiming ``peek`` so pending articles trigger
    1-second idle rechecks instead of waiting for a full poll interval.
    """
    if get_desktop_idle_seconds() < args.idle_seconds:
        pending = [
            item
            for item in claim_articles(session, api_base, token, limit=limit, peek=True)
            if not is_article_forward_muted(item)
        ]
        return 0, bool(pending)

    items = claim_articles(session, api_base, token, limit=limit, peek=args.dry_run)
    processed = 0
    for item in items:
        inbox_id = int(item["id"])
        if is_article_forward_muted(item):
            if args.dry_run:
                print(f"[article-forwarder][dry-run] muted id={inbox_id} (MSX 每日观察)")
            else:
                try:
                    ack_article(
                        session,
                        api_base,
                        token,
                        inbox_id,
                        ok=True,
                        muted=True,
                        note=MSX_MUTED_ARTICLE_FORWARD_REASON,
                    )
                    print(f"[article-forwarder] muted id={inbox_id} (MSX 每日观察)")
                except Exception as exc:
                    print(f"[article-forwarder] mute-ack failed id={inbox_id} error={exc}", file=sys.stderr)
            continue
        forward_text = _format_local_fallback_text(item)
        local_file: Path | None = None
        try:
            if item.get("has_document") and item.get("document_name"):
                local_file = download_article_document(
                    session,
                    api_base,
                    token,
                    inbox_id,
                    str(item["document_name"]),
                    temp_dir,
                )
            send_text_and_optional_file(args, ocr_engine, text=forward_text, file_path=local_file)
            if args.dry_run:
                print(f"[article-forwarder][dry-run] pasted id={inbox_id} file={local_file}")
            else:
                ack_article(
                    session,
                    api_base,
                    token,
                    inbox_id,
                    ok=True,
                    note=f"已转发微信新POW群{'（含附件）' if local_file else ''}",
                )
                print(f"[article-forwarder] forwarded id={inbox_id} file={local_file}")
            processed += 1
        except Exception as exc:
            print(f"[article-forwarder] failed id={inbox_id} error={exc}", file=sys.stderr)
            if not args.dry_run:
                try:
                    ack_article(session, api_base, token, inbox_id, ok=False, note=str(exc))
                except Exception:
                    pass
        finally:
            cleanup_temp_file(local_file)
    return processed, False


def poll_and_forward_articles_once(
    *,
    session: requests.Session,
    api_base: str,
    token: str,
    ocr_engine: RapidOCR,
    args: argparse.Namespace,
    limit: int = 5,
    temp_dir: Path = DEFAULT_TEMP_DIR,
) -> int:
    """Backward-compatible wrapper returning only the processed article count."""
    processed, _ = poll_and_forward_articles_tick(
        session=session,
        api_base=api_base,
        token=token,
        ocr_engine=ocr_engine,
        args=args,
        limit=limit,
        temp_dir=temp_dir,
    )
    return processed


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Poll business-news articles from api.odaily.uk and forward them to 星球日报🌏新POW群."
    )
    parser.add_argument("--api-base", type=str, default=DEFAULT_API_BASE)
    parser.add_argument("--token", type=str, default="")
    parser.add_argument("--token-file", type=str, default=str(DEFAULT_TOKEN_FILE))
    parser.add_argument("--interval", type=float, default=15.0)
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--idle-seconds", type=float, default=1.5)
    parser.add_argument("--window-index", type=int, default=1)
    parser.add_argument("--max-scroll-pages", type=int, default=4)
    parser.add_argument("--ctrl-enter", action="store_true")
    parser.add_argument("--dry-run", action="store_true", help="Paste without pressing Enter or acking sent.")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--no-restore-clipboard", action="store_true")
    parser.add_argument("--no-restore-focus", action="store_true")

    parser.add_argument("--chat-pane-left-ratio", type=float, default=0.365)
    parser.add_argument("--list-left-ratio", type=float, default=0.08)
    parser.add_argument("--list-right-ratio", type=float, default=0.37)
    parser.add_argument("--list-top-ratio", type=float, default=0.09)
    parser.add_argument("--list-bottom-ratio", type=float, default=0.98)
    parser.add_argument("--header-top-ratio", type=float, default=0.03)
    parser.add_argument("--header-bottom-ratio", type=float, default=0.115)
    parser.add_argument("--input-click-y-ratio", type=float, default=0.88)
    parser.add_argument("--scale", type=float, default=1.5)
    parser.add_argument("--min-score", type=float, default=0.45)
    args = parser.parse_args()

    token = resolve_token(args)
    if not token:
        raise RuntimeError(
            f"Missing API token. Pass --token, set WECHAT_CONTRIBUTION_API_TOKEN, or create {args.token_file}."
        )

    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    ocr_engine = RapidOCR()
    session = requests.Session()
    print(f"[article-forwarder] started api_base={args.api_base} interval={args.interval}s dry_run={args.dry_run}")

    waiting_for_idle = False
    last_wait_log = 0.0
    while True:
        try:
            if waiting_for_idle and get_desktop_idle_seconds() < args.idle_seconds:
                now = time.monotonic()
                if now - last_wait_log >= 10.0:
                    print(f"[article-forwarder] pending article waiting for {args.idle_seconds}s desktop idle...")
                    last_wait_log = now
            else:
                _, waiting_for_idle = poll_and_forward_articles_tick(
                    session=session,
                    api_base=args.api_base,
                    token=token,
                    ocr_engine=ocr_engine,
                    args=args,
                    limit=args.limit,
                )
                if waiting_for_idle:
                    last_wait_log = time.monotonic()
                    print(f"[article-forwarder] pending article waiting for {args.idle_seconds}s desktop idle...")
        except KeyboardInterrupt:
            print("[article-forwarder] stopped by user")
            break
        except Exception as exc:
            waiting_for_idle = False
            print(f"[article-forwarder] tick error: {exc}", file=sys.stderr)

        if args.once:
            break
        time.sleep(1.0 if waiting_for_idle else args.interval)


if __name__ == "__main__":
    main()
