from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
from datetime import datetime, timezone
from difflib import SequenceMatcher
import os
from pathlib import Path
import re
import sys
import time
from typing import Any
from uuid import uuid4

import cv2
import numpy as np
from rapidocr_onnxruntime import RapidOCR
import requests

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from wechat_search_input_test import crop_ratio, verify_header_title  # noqa: E402
from wechat_window_rapidocr import (  # noqa: E402
    INPUT,
    INPUT_MOUSE,
    INPUTUNION,
    MOUSEINPUT,
    POINT,
    capture_bgr,
    focus_window,
    get_wechat_windows,
    left_click_at,
    run_ocr,
    send_inputs,
    user32,
)

MOUSEEVENTF_WHEEL = 0x0800
WHEEL_DELTA = 120

DEFAULT_GROUP_NAME = "快讯新群0613"
DEFAULT_API_URL = "https://api.odaily.uk/internal/wechat-contributions/ingest"
DEFAULT_TOKEN_FILE = SCRIPT_DIR / ".wechat_contribution_token"

_TIMESTAMP_PATTERN = re.compile(
    r"^(?:\d{1,2}:\d{2}|昨天(?:\s*\d{1,2}:\d{2})?|前天(?:\s*\d{1,2}:\d{2})?|"
    r"星期[一二三四五六日天](?:\s*\d{1,2}:\d{2})?|\d{4}[年/-]\d{1,2}[月/-]\d{1,2}.*)$"
)
_NOISE_PATTERNS = ("跳转到最新消息", "以下为新消息", "以上为历史消息", "撤回了一条消息")


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


GA_ROOT = 2

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32.GetLastInputInfo.argtypes = [ctypes.POINTER(LASTINPUTINFO)]
user32.GetLastInputInfo.restype = wintypes.BOOL
user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
user32.GetCursorPos.restype = wintypes.BOOL
user32.WindowFromPoint.argtypes = [POINT]
user32.WindowFromPoint.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND
kernel32.GetTickCount.argtypes = []
kernel32.GetTickCount.restype = wintypes.DWORD


def is_window_uncovered(hwnd: int, points: list[tuple[int, int]]) -> bool:
    """Return True only if every sampled screen point belongs to hwnd."""
    for x, y in points:
        hit = user32.WindowFromPoint(POINT(int(x), int(y)))
        if not hit:
            return False
        root = user32.GetAncestor(hit, GA_ROOT)
        if int(root or hit) != int(hwnd):
            return False
    return True


def get_desktop_idle_seconds() -> float:
    info = LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(LASTINPUTINFO)
    if not user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    now_ms = int(kernel32.GetTickCount())
    elapsed_ms = (now_ms - int(info.dwTime)) & 0xFFFFFFFF
    return elapsed_ms / 1000.0


def scroll_at_without_focus(x: int, y: int, notches: int) -> None:
    if not user32.SetCursorPos(x, y):
        raise RuntimeError(f"SetCursorPos failed for ({x}, {y}).")
    time.sleep(0.03)
    delta = (int(notches) * WHEEL_DELTA) & 0xFFFFFFFF
    wheel = INPUT(
        type=INPUT_MOUSE,
        u=INPUTUNION(mi=MOUSEINPUT(mouseData=delta, dwFlags=MOUSEEVENTF_WHEEL)),
    )
    send_inputs([wheel])


def estimate_chat_background(pane_bgr: np.ndarray) -> np.ndarray:
    h, w = pane_bgr.shape[:2]
    x1 = max(0, int(w * 0.90))
    x2 = max(x1 + 1, int(w * 0.97))
    strip = pane_bgr[::2, x1:x2:2].reshape(-1, 3)
    if strip.size == 0:
        return np.array([245, 245, 245], dtype=np.uint8)
    quant = (
        ((strip[:, 2] >> 2).astype(np.int32) << 12)
        | ((strip[:, 1] >> 2).astype(np.int32) << 6)
        | (strip[:, 0] >> 2).astype(np.int32)
    )
    vals, counts = np.unique(quant, return_counts=True)
    best_q = int(vals[np.argmax(counts)])
    bg_r, bg_g, bg_b = ((best_q >> 12) & 63) << 2, ((best_q >> 6) & 63) << 2, (best_q & 63) << 2
    close_mask = (
        (np.abs(strip[:, 2].astype(np.int32) - bg_r) <= 6)
        & (np.abs(strip[:, 1].astype(np.int32) - bg_g) <= 6)
        & (np.abs(strip[:, 0].astype(np.int32) - bg_b) <= 6)
    )
    if np.any(close_mask):
        mean_bgr = np.mean(strip[close_mask], axis=0).astype(np.uint8)
        return mean_bgr
    return np.array([bg_b, bg_g, bg_r], dtype=np.uint8)


def classify_ocr_line(
    pane_bgr: np.ndarray,
    bg_bgr: np.ndarray,
    line: dict[str, Any],
) -> str:
    text = str(line.get("text") or "").strip()
    if not text:
        return "ignore"
    compact = re.sub(r"\s+", "", text)
    if any(noise in compact for noise in _NOISE_PATTERNS):
        return "ignore"
    if _TIMESTAMP_PATTERN.match(compact):
        return "timestamp"

    h, w = pane_bgr.shape[:2]
    x1 = max(0, int(line["left"]) - 8)
    x2 = min(w, int(line["right"]) + 8)
    y1 = max(0, int(line["top"]) - 3)
    y2 = min(h, int(line["bottom"]) + 3)
    patch = pane_bgr[y1:y2, x1:x2]
    if patch.size == 0:
        return "other_bubble"

    b = patch[:, :, 0].astype(np.int16)
    g = patch[:, :, 1].astype(np.int16)
    r = patch[:, :, 2].astype(np.int16)
    green_ratio = float(np.mean((g >= 150) & ((g - r) >= 25) & ((g - b) >= 25)))
    if green_ratio >= 0.20:
        return "self_bubble"

    # Left margin strip inside the bubble vs chat background.
    mx1 = max(0, int(line["left"]) - 10)
    mx2 = max(mx1 + 1, int(line["left"]) - 2)
    margin = pane_bgr[y1:y2, mx1:mx2].astype(np.int16)
    if margin.size == 0:
        margin = patch.astype(np.int16)

    bg_lum = (int(bg_bgr[0]) + int(bg_bgr[1]) + int(bg_bgr[2])) // 3
    m_lum = (margin[:, :, 0] + margin[:, :, 1] + margin[:, :, 2]) // 3
    # Exclude dark/bright ink pixels; inspect actual surface color.
    if bg_lum > 128:
        surface = m_lum[m_lum >= bg_lum - 35]
        if surface.size == 0:
            surface = m_lum
        surface_lum = float(np.median(surface))
        is_bubble = abs(surface_lum - bg_lum) >= 5.0
    else:
        surface = m_lum[m_lum <= bg_lum + 45]
        if surface.size == 0:
            surface = m_lum
        surface_lum = float(np.median(surface))
        is_bubble = abs(surface_lum - bg_lum) >= 8.0

    if is_bubble:
        return "other_bubble"

    # Non-bubble text on the left side of the pane is sender name; centered is timestamp/system.
    center_x = (int(line["left"]) + int(line["right"])) / 2.0
    if int(line["left"]) <= int(w * 0.35) and center_x <= w * 0.60:
        return "sender_name"
    return "ignore"


def extract_chat_messages(
    pane_bgr: np.ndarray,
    ocr_lines: list[dict[str, Any]],
    *,
    self_person_key: str = "malvo",
) -> list[dict[str, Any]]:
    ordered = sorted(ocr_lines, key=lambda item: (item["top"], item["left"]))
    if not ordered:
        return []

    bg_bgr = estimate_chat_background(pane_bgr)
    heights = [max(1, int(item["bottom"]) - int(item["top"])) for item in ordered]
    median_h = float(np.median(heights)) if heights else 18.0

    annotated: list[tuple[str, dict[str, Any]]] = []
    for line in ordered:
        kind = classify_ocr_line(pane_bgr, bg_bgr, line)
        if kind != "ignore":
            annotated.append((kind, line))

    messages: list[dict[str, Any]] = []
    current_sender = ""
    current_kind = ""
    current_lines: list[dict[str, Any]] = []

    def flush_current() -> None:
        nonlocal current_kind, current_lines
        if not current_lines:
            return
        is_self = current_kind == "self_bubble"
        sender_raw = self_person_key if is_self else current_sender
        top_y = int(current_lines[0]["top"])
        bottom_y = int(current_lines[-1]["bottom"])
        line_count = len(current_lines)
        title = _extract_first_paragraph_title(current_lines, median_h=median_h)
        top_clipped = (not is_self) and (line_count >= 5) and (top_y <= 28) and (not sender_raw)
        messages.append(
            {
                "is_self": is_self,
                "sender_raw": sender_raw,
                "title": title,
                "line_count": line_count,
                "top": top_y,
                "bottom": bottom_y,
                "top_clipped": top_clipped,
                "lines": [str(item["text"]) for item in current_lines],
            }
        )
        current_kind = ""
        current_lines = []

    for kind, line in annotated:
        if kind == "timestamp":
            flush_current()
            current_sender = ""
            continue
        if kind == "sender_name":
            flush_current()
            current_sender = str(line["text"]).strip()
            continue

        if current_lines:
            prev = current_lines[-1]
            v_gap = int(line["top"]) - int(prev["bottom"])
            same_kind = kind == current_kind
            # Large gap (> 3.0 * line height) indicates a separate bubble without a visible sender header.
            if (not same_kind) or v_gap > max(42.0, median_h * 3.0):
                flush_current()
                if not same_kind and kind == "self_bubble":
                    current_sender = ""
        current_kind = kind
        current_lines.append(line)

    flush_current()
    return messages


def _extract_first_paragraph_title(lines: list[dict[str, Any]], *, median_h: float) -> str:
    if not lines:
        return ""
    title_parts = [str(lines[0]["text"]).strip()]
    blank_gap_threshold = max(12.0, median_h * 1.15)
    for idx in range(1, len(lines)):
        gap = int(lines[idx]["top"]) - int(lines[idx - 1]["bottom"])
        if gap > blank_gap_threshold:
            break
        if len(title_parts) >= 4:
            break
        title_parts.append(str(lines[idx]["text"]).strip())
    return "".join(title_parts).strip()


def normalize_local_key(text: str) -> str:
    return re.sub(r"[^\w\u4e00-\u9fff]+", "", str(text or "")).lower()


def _common_prefix_len(a: str, b: str) -> int:
    limit = min(len(a), len(b))
    idx = 0
    while idx < limit and a[idx] == b[idx]:
        idx += 1
    return idx


def local_title_similarity(a_raw: str, b_raw: str) -> float:
    a = normalize_local_key(a_raw)
    b = normalize_local_key(b_raw)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if len(b) >= 12 and a.startswith(b):
        return 1.0
    if len(a) >= 15 and b.startswith(a):
        return 1.0
    cp = _common_prefix_len(a, b)
    if cp >= 16 and cp / min(len(a), len(b)) >= 0.70:
        return 1.0
    return SequenceMatcher(None, a, b).ratio()


def is_odaily_share_card(msg: dict[str, Any]) -> bool:
    title_lower = str(msg.get("title") or "").lower()
    if "odaily星球日报讯" in title_lower:
        return True
    lines = [str(item or "").strip() for item in (msg.get("lines") or []) if str(item or "").strip()]
    if not lines:
        return False
    joined_lower = " ".join(lines).lower()
    if "odaily.news" in joined_lower or "odaily.xyz" in joined_lower:
        return True
    last_norm = normalize_local_key(lines[-1])
    if last_norm in {"odaily星球日报", "odaily星球日报app", "星球日报", "odaily"}:
        return True
    return False


def is_post_dedup_notice(msg: dict[str, Any]) -> bool:
    body = normalize_local_key(" ".join([str(msg.get("title") or ""), *(str(line) for line in (msg.get("lines") or []))]))
    return body.startswith("有实质新增但多数一致建议合并") or (body.startswith("请检查") and "高度重复" in body)


def is_locally_seen(
    seen: list[tuple[float, str]],
    title: str,
    *,
    now_ts: float,
    ttl_seconds: float = 7200.0,
) -> bool:
    seen[:] = [(ts, t) for ts, t in seen if now_ts - ts <= ttl_seconds]
    norm_t = normalize_local_key(title)
    for _ts, prev_t in seen:
        if local_title_similarity(norm_t, prev_t) >= 0.80:
            return True
    return False


def inspect_left_list_target(
    list_bgr: np.ndarray,
    list_lines: list[dict[str, Any]],
    *,
    group_name: str,
) -> dict[str, Any] | None:
    ordered = sorted(list_lines, key=lambda item: (item["top"], item["left"]))
    norm_target = normalize_local_key(group_name)
    matched_line: dict[str, Any] | None = None
    for line in ordered:
        text = str(line.get("text") or "").strip()
        if not text:
            continue
        ok, _ = verify_header_title(text, [group_name], [])
        if ok or (norm_target and norm_target in normalize_local_key(text)):
            matched_line = line
            break
    if matched_line is None:
        return None

    h, _w = list_bgr.shape[:2]
    left = int(matched_line["left"])
    top = int(matched_line["top"])
    right = int(matched_line["right"])
    bottom = int(matched_line["bottom"])

    ax1 = max(0, left - 22)
    ax2 = max(ax1 + 1, left - 2)
    ay1 = max(0, top - 12)
    ay2 = min(h, top + 12)
    patch = list_bgr[ay1:ay2, ax1:ax2].astype(np.int16)
    if patch.size > 0:
        r_ch, g_ch, b_ch = patch[:, :, 2], patch[:, :, 1], patch[:, :, 0]
        red_pixels = int(np.sum((r_ch >= 200) & ((r_ch - g_ch) >= 90) & ((r_ch - b_ch) >= 90)))
    else:
        red_pixels = 0

    row_parts: list[str] = []
    for line in ordered:
        if line is matched_line:
            continue
        ly = int(line["top"])
        if (top - 4) <= ly <= (bottom + 34):
            row_parts.append(normalize_local_key(str(line.get("text") or "")))
    signature = "|".join(part for part in row_parts if part)

    return {
        "click_x_rel": (left + right) // 2,
        "click_y_rel": (top + bottom) // 2,
        "has_unread_dot": red_pixels >= 18,
        "red_pixels": red_pixels,
        "signature": signature,
        "text": str(matched_line["text"]),
    }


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


_NON_MAIN_WECHAT_TITLES = frozenset(
    {"搜索聊天记录", "图片和视频", "图片查看", "视频号", "朋友圈", "小程序", "微信输入法", "聊天文件", "笔记"}
)


def _filter_main_chat_windows(windows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    main = [w for w in windows if str(w.get("title") or "").strip() == "微信"]
    if main:
        return main
    return [w for w in windows if str(w.get("title") or "").strip() not in _NON_MAIN_WECHAT_TITLES]


def resolve_pane_geometry(args: argparse.Namespace) -> tuple[int, int, int, int, int, bool]:
    windows = get_wechat_windows()
    if not windows:
        raise RuntimeError("No visible Weixin.exe window found.")
    forced_hwnd = int(getattr(args, "hwnd", 0) or 0)
    if forced_hwnd:
        for win in windows:
            if int(win["hwnd"]) == forced_hwnd:
                if win.get("minimized"):
                    raise RuntimeError(f"Selected WeChat window hwnd={forced_hwnd} is minimized.")
                is_standalone = str(win.get("title") or "").strip() != "微信"
                return (
                    int(win["hwnd"]),
                    int(win["client_x"]),
                    int(win["client_y"]),
                    int(win["client_w"]),
                    int(win["client_h"]),
                    is_standalone,
                )
        raise RuntimeError(f"No visible Weixin.exe window with hwnd={forced_hwnd}.")
    for win in windows:
        if win.get("minimized"):
            continue
        ok, _ = verify_header_title(str(win.get("title") or ""), [args.group_name], [])
        if ok:
            return (
                int(win["hwnd"]),
                int(win["client_x"]),
                int(win["client_y"]),
                int(win["client_w"]),
                int(win["client_h"]),
                True,
            )

    candidates = _filter_main_chat_windows(windows)
    idx = args.window_index
    if idx == 0:
        if len(candidates) == 1:
            idx = 1
        else:
            summary = ", ".join(
                f"#{i} hwnd={w['hwnd']} {w.get('monitor','')}" for i, w in enumerate(candidates, 1)
            )
            raise RuntimeError(
                f"Multiple main Weixin.exe windows found ({summary}); specify --window-index N or --hwnd H."
            )
    if idx < 1 or idx > len(candidates):
        raise RuntimeError(f"--window-index {idx} out of range (1..{len(candidates)} main chat windows).")
    win = candidates[idx - 1]
    if win.get("minimized"):
        raise RuntimeError("Selected WeChat window is minimized.")
    return (
        int(win["hwnd"]),
        int(win["client_x"]),
        int(win["client_y"]),
        int(win["client_w"]),
        int(win["client_h"]),
        False,
    )


def recover_clipped_top(
    *,
    ocr_engine: RapidOCR,
    pane_x: int,
    pane_y: int,
    pane_w: int,
    pane_h: int,
    scale: float,
    min_score: float,
    self_person_key: str,
    idle_seconds: float,
    scroll_steps: int,
) -> tuple[list[dict[str, Any]], bool]:
    if get_desktop_idle_seconds() < idle_seconds:
        print(f"Skipping scroll-up recovery (user active, idle < {idle_seconds}s).")
        return [], False

    saved_cursor = POINT(0, 0)
    has_saved_cursor = bool(user32.GetCursorPos(ctypes.byref(saved_cursor)))
    mid_x = pane_x + pane_w // 2
    mid_y = pane_y + pane_h // 2

    recovered: list[dict[str, Any]] = []
    try:
        prev_bgr: np.ndarray | None = None
        for step in range(scroll_steps):
            scroll_at_without_focus(mid_x, mid_y, 5)
            time.sleep(0.35)
            bgr = capture_bgr(pane_x, pane_y, pane_w, pane_h)
            if prev_bgr is not None:
                diff = float(np.mean(np.abs(bgr.astype(np.int16) - prev_bgr.astype(np.int16))))
                if diff < 1.2:
                    break
            prev_bgr = bgr
            lines = run_ocr(ocr_engine, bgr, scale, min_score=min_score)
            msgs = extract_chat_messages(bgr, lines, self_person_key=self_person_key)
            if msgs and not msgs[0]["top_clipped"] and msgs[0]["sender_raw"]:
                recovered = msgs
                break
            print(f"Scroll-up step {step + 1}: top still clipped, continuing...")
    finally:
        # Return chat view to bottom.
        try:
            end_bgr = capture_bgr(pane_x, pane_y, pane_w, pane_h)
            end_lines = run_ocr(ocr_engine, end_bgr, scale, min_score=min_score)
            jump_btn = next((l for l in end_lines if "跳转到最新消息" in str(l["text"])), None)
            if jump_btn is not None:
                jx = pane_x + (int(jump_btn["left"]) + int(jump_btn["right"])) // 2
                jy = pane_y + (int(jump_btn["top"]) + int(jump_btn["bottom"])) // 2
                left_click_at(jx, jy)
                time.sleep(0.20)
            else:
                scroll_at_without_focus(mid_x, mid_y, -24)
        except Exception:
            pass
        if has_saved_cursor:
            user32.SetCursorPos(int(saved_cursor.x), int(saved_cursor.y))
    return recovered, True


def post_candidate(
    *,
    session: requests.Session,
    api_url: str,
    token: str,
    group_name: str,
    msg: dict[str, Any],
    self_person_key: str,
) -> dict[str, Any]:
    payload = {
        "group_name": group_name,
        "sender_raw": msg["sender_raw"],
        "is_self": bool(msg["is_self"]),
        "self_person_key": self_person_key,
        "title": msg["title"],
        "line_count": int(msg["line_count"]),
        "captured_at": datetime.now(timezone.utc).isoformat(),
    }
    resp = session.post(
        api_url,
        json=payload,
        headers={"Authorization": f"Bearer {token}"},
        timeout=10,
    )
    resp.raise_for_status()
    return resp.json()


def run_offline_check(args: argparse.Namespace, ocr_engine: RapidOCR) -> int:
    img = cv2.imread(args.offline_image)
    if img is None:
        raise RuntimeError(f"Cannot read offline image: {args.offline_image}")
    h, w = img.shape[:2]
    print(f"Offline image: {args.offline_image} ({w}x{h})")
    header_crop, _, _ = crop_ratio(img, args.chat_pane_left_ratio, 0.02, 0.90, 0.12)
    header_lines = run_ocr(ocr_engine, header_crop, args.scale, min_score=args.min_score)
    header_text = " | ".join(line["text"] for line in header_lines)
    ok_header, _ = verify_header_title(header_text, [args.group_name], [])
    print(f'Header OCR: "{header_text}" verified={ok_header}')

    pane_crop, _, _ = crop_ratio(
        img,
        args.chat_pane_left_ratio,
        args.message_top_ratio,
        1.0,
        args.offline_bottom_ratio,
    )
    lines = run_ocr(ocr_engine, pane_crop, args.scale, min_score=args.min_score)
    msgs = extract_chat_messages(pane_crop, lines, self_person_key=args.self_person)
    print(f"Detected {len(msgs)} message block(s):")
    for idx, m in enumerate(msgs, 1):
        share_card = is_odaily_share_card(m)
        qualifies = (m["line_count"] >= args.min_lines) and (not share_card) and (not is_post_dedup_notice(m))
        print(
            f"  [{idx}] lines={m['line_count']} share_card={share_card} qualifies(>={args.min_lines})={qualifies} "
            f"self={m['is_self']} clipped={m['top_clipped']} sender=\"{m['sender_raw']}\" "
            f"title=\"{m['title']}\""
        )
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(
        description="OdAIly 微信助手：贡献快讯追踪、商务稿件转发、后查重通知"
    )
    parser.add_argument("--window-index", type=int, default=1, help="Main WeChat window index (only counts title=='微信').")
    parser.add_argument("--hwnd", type=int, default=0, help="Pin watcher to a specific WeChat hwnd (overrides --window-index).")
    parser.add_argument("--group-name", type=str, default=DEFAULT_GROUP_NAME)
    parser.add_argument("--interval", type=float, default=30.0, help="OCR & alert poll interval in seconds (default 30).")
    parser.add_argument("--article-interval", type=float, default=5.0, help="Business article poll interval in seconds (default 5; rechecks idle every 1s once pending).")
    parser.add_argument("--min-lines", type=int, default=5, help="Minimum OCR lines (>4 means >=5).")
    parser.add_argument("--self-person", type=str, default="malvo", help="Roster person_key for green self bubbles.")
    parser.add_argument("--api-url", type=str, default=DEFAULT_API_URL)
    parser.add_argument("--api-base", type=str, default="https://api.odaily.uk")
    parser.add_argument("--token", type=str, default="")
    parser.add_argument("--token-file", type=str, default=str(DEFAULT_TOKEN_FILE))
    parser.add_argument("--no-article-forward", action="store_true", help="Disable polling and forwarding business articles to 新POW群.")
    parser.add_argument("--no-post-dedup", action="store_true", help="Disable post-dedup alerts in 快讯新群0613.")
    parser.add_argument("--no-hot-topic-alerts", action="store_true", help="Disable HotTopic threshold alerts in 学习小team0802.")
    parser.add_argument("--pow-window-index", type=int, default=0, help="WeChat window index for 新POW群 (0 = same as --window-index).")
    parser.add_argument("--forward-limit", type=int, default=5)
    parser.add_argument("--max-scroll-pages", type=int, default=4)
    parser.add_argument("--ctrl-enter", action="store_true")
    parser.add_argument("--input-click-y-ratio", type=float, default=0.88)
    parser.add_argument("--no-restore-clipboard", action="store_true")
    parser.add_argument("--no-restore-focus", action="store_true")
    parser.add_argument("--disable-scroll-up", action="store_true", help="Disable idle-gated scroll-up for clipped top.")
    parser.add_argument("--no-auto-switch", action="store_true", help="Do not click into target group when unread activity is detected.")
    parser.add_argument("--idle-seconds", type=float, default=1.5)
    parser.add_argument("--scroll-steps", type=int, default=4)
    parser.add_argument("--once", action="store_true", help="Run one scan tick and exit.")
    parser.add_argument("--dry-run", action="store_true", help="Print detected qualifying messages without POSTing.")
    parser.add_argument("--offline-image", type=str, default="")

    parser.add_argument("--chat-pane-left-ratio", type=float, default=0.365)
    parser.add_argument("--list-left-ratio", type=float, default=0.08)
    parser.add_argument("--list-right-ratio", type=float, default=0.37)
    parser.add_argument("--list-top-ratio", type=float, default=0.09)
    parser.add_argument("--list-bottom-ratio", type=float, default=0.98)
    parser.add_argument("--header-top-ratio", type=float, default=0.03)
    parser.add_argument("--header-bottom-ratio", type=float, default=0.115)
    parser.add_argument("--message-top-ratio", type=float, default=0.115)
    parser.add_argument("--message-bottom-ratio", type=float, default=0.79)
    parser.add_argument("--offline-bottom-ratio", type=float, default=1.0)
    parser.add_argument("--scale", type=float, default=1.5)
    parser.add_argument("--min-score", type=float, default=0.45)
    args = parser.parse_args()

    ocr_engine = RapidOCR()
    if args.offline_image:
        sys.exit(run_offline_check(args, ocr_engine))

    token = resolve_token(args)
    if not args.dry_run and not token:
        raise RuntimeError(
            f"Missing API token. Pass --token, set WECHAT_CONTRIBUTION_API_TOKEN, or create {args.token_file}."
        )

    ctypes.windll.kernel32.SetConsoleTitleW("OdAIly 微信助手")
    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    session = requests.Session()
    seen: list[tuple[float, str]] = []
    seen_clipped: list[tuple[float, str]] = []
    last_list_signature: str | None = None
    pending_jump = False
    last_waiting_header: str | None = None
    was_covered = False

    forward_enabled = not args.no_article_forward
    post_dedup_enabled = not args.no_post_dedup
    hot_topic_enabled = not args.no_hot_topic_alerts
    post_dedup_session = uuid4().hex
    hot_topic_session = uuid4().hex
    forward_mod = None
    if forward_enabled or post_dedup_enabled or hot_topic_enabled:
        import wechat_article_forwarder as _forward_mod

        forward_mod = _forward_mod

    article_interval = max(1.0, float(args.article_interval))
    next_ocr_at = 0.0
    next_article_at = 0.0
    article_waiting_for_idle = False
    last_article_wait_log = 0.0

    def _sleep_next() -> None:
        wake_at = next_ocr_at
        if forward_mod is not None and forward_enabled and token:
            wake_at = min(wake_at, next_article_at)
        time.sleep(max(0.1, wake_at - time.monotonic()))

    print(
        f"[OdAIly 微信助手] started group={args.group_name} interval={args.interval}s "
        f"article_interval={article_interval}s "
        f"min_lines={args.min_lines} self={args.self_person} "
        f"article_forward={forward_enabled} post_dedup={post_dedup_enabled} hot_topic_alerts={hot_topic_enabled} dry_run={args.dry_run}"
    )

    while True:
        try:
            now = time.monotonic()
            if forward_mod is not None and forward_enabled and token and now >= next_article_at:
                try:
                    if article_waiting_for_idle and get_desktop_idle_seconds() < args.idle_seconds:
                        if now - last_article_wait_log >= 10.0:
                            print(
                                f"[article-forwarder] pending article waiting for {args.idle_seconds}s "
                                "desktop idle (rechecking every 1s)..."
                            )
                            last_article_wait_log = now
                        next_article_at = time.monotonic() + 1.0
                    else:
                        pow_args = argparse.Namespace(
                            window_index=args.pow_window_index or args.window_index,
                            hwnd=args.hwnd if not args.pow_window_index else 0,
                            max_scroll_pages=args.max_scroll_pages,
                            ctrl_enter=args.ctrl_enter,
                            dry_run=args.dry_run,
                            idle_seconds=args.idle_seconds,
                            no_restore_clipboard=args.no_restore_clipboard,
                            no_restore_focus=args.no_restore_focus,
                            chat_pane_left_ratio=args.chat_pane_left_ratio,
                            list_left_ratio=args.list_left_ratio,
                            list_right_ratio=args.list_right_ratio,
                            list_top_ratio=args.list_top_ratio,
                            list_bottom_ratio=args.list_bottom_ratio,
                            header_top_ratio=args.header_top_ratio,
                            header_bottom_ratio=args.header_bottom_ratio,
                            input_click_y_ratio=args.input_click_y_ratio,
                            scale=args.scale,
                            min_score=args.min_score,
                        )
                        _, article_waiting_for_idle = forward_mod.poll_and_forward_articles_tick(
                            session=session,
                            api_base=args.api_base,
                            token=token,
                            ocr_engine=ocr_engine,
                            args=pow_args,
                            limit=args.forward_limit,
                        )
                        if article_waiting_for_idle:
                            last_article_wait_log = time.monotonic()
                            print(
                                f"[article-forwarder] pending article waiting for {args.idle_seconds}s "
                                "desktop idle (rechecking every 1s)..."
                            )
                            next_article_at = last_article_wait_log + 1.0
                        else:
                            next_article_at = time.monotonic() + article_interval
                except Exception as exc:
                    article_waiting_for_idle = False
                    next_article_at = time.monotonic() + article_interval
                    print(f"[article-forwarder] tick error: {exc}", file=sys.stderr)

            if time.monotonic() < next_ocr_at:
                if args.once:
                    break
                _sleep_next()
                continue
            next_ocr_at = time.monotonic() + args.interval

            if forward_mod is not None and post_dedup_enabled and token:
                try:
                    forward_mod.poll_and_send_post_dedup_once(session=session,api_base=args.api_base,token=token,
                        session_id=post_dedup_session,ocr_engine=ocr_engine,args=args)
                except Exception as exc:
                    print(f"[post-dedup] tick error: {exc}", file=sys.stderr)
            if forward_mod is not None and hot_topic_enabled and token:
                try:
                    forward_mod.poll_and_send_hottopic_once(session=session,api_base=args.api_base,token=token,
                        session_id=hot_topic_session,ocr_engine=ocr_engine,args=args)
                except Exception as exc:
                    print(f"[hottopic] tick error: {exc}", file=sys.stderr)

            hwnd, cx, cy, cw, ch, standalone = resolve_pane_geometry(args)
            pane_x = cx if standalone else cx + int(cw * args.chat_pane_left_ratio)
            pane_w = cw if standalone else max(1, cw - int(cw * args.chat_pane_left_ratio))

            sample_points = [
                (pane_x + int(pane_w * 0.40), cy + int(ch * 0.06)),
                (pane_x + int(pane_w * 0.50), cy + int(ch * 0.45)),
            ]
            if not standalone:
                sample_points.append((cx + int(cw * 0.20), cy + int(ch * 0.25)))
            if not is_window_uncovered(hwnd, sample_points):
                if not was_covered:
                    print(f"[watcher] WeChat window #{args.window_index} (hwnd={hwnd}) is covered by another window; pausing OCR until uncovered.")
                    was_covered = True
                if args.once:
                    break
                _sleep_next()
                continue
            if was_covered:
                print(f"[watcher] WeChat window #{args.window_index} (hwnd={hwnd}) is uncovered; resuming OCR.")
                was_covered = False

            restore_fg: int = 0
            if not standalone:
                hdr_y = cy + int(ch * args.header_top_ratio)
                hdr_h = max(1, int(ch * (args.header_bottom_ratio - args.header_top_ratio)))
                hdr_bgr = capture_bgr(pane_x, hdr_y, int(pane_w * 0.85), hdr_h)
                hdr_lines = run_ocr(ocr_engine, hdr_bgr, args.scale, min_score=args.min_score)
                hdr_text = " | ".join(l["text"] for l in hdr_lines)
                ok_hdr, _ = verify_header_title(hdr_text, [args.group_name], [])
                if not ok_hdr:
                    if hdr_text != last_waiting_header:
                        print(f'[watcher] watching left list for {args.group_name} (current chat: "{hdr_text or "<empty>"}")')
                        last_waiting_header = hdr_text

                    list_x = cx + int(cw * args.list_left_ratio)
                    list_y = cy + int(ch * args.list_top_ratio)
                    list_w = max(1, int(cw * (args.list_right_ratio - args.list_left_ratio)))
                    list_h = max(1, int(ch * (args.list_bottom_ratio - args.list_top_ratio)))
                    list_bgr = capture_bgr(list_x, list_y, list_w, list_h)
                    list_lines = run_ocr(ocr_engine, list_bgr, args.scale, min_score=args.min_score)
                    target_row = inspect_left_list_target(list_bgr, list_lines, group_name=args.group_name)
                    if target_row is not None:
                        if target_row["has_unread_dot"]:
                            pending_jump = True
                        elif last_list_signature is not None and target_row["signature"] != last_list_signature:
                            pending_jump = True
                        last_list_signature = str(target_row["signature"])

                    switched = False
                    if pending_jump and target_row is not None and not args.no_auto_switch:
                        if get_desktop_idle_seconds() >= args.idle_seconds:
                            prev_fg = user32.GetForegroundWindow()
                            saved_cursor = POINT(0, 0)
                            has_saved_cursor = bool(user32.GetCursorPos(ctypes.byref(saved_cursor)))
                            try:
                                if focus_window(hwnd) or user32.GetForegroundWindow() == hwnd:
                                    time.sleep(0.15)
                                    pt = POINT(0, 0)
                                    user32.ClientToScreen(hwnd, ctypes.byref(pt))
                                    click_x = int(pt.x) + int(cw * args.list_left_ratio) + int(target_row["click_x_rel"])
                                    click_y = int(pt.y) + int(ch * args.list_top_ratio) + int(target_row["click_y_rel"])
                                    print(
                                        f'[watcher] detected activity in "{target_row["text"]}" '
                                        f'(red={target_row["red_pixels"]}); switching to inspect...'
                                    )
                                    left_click_at(click_x, click_y)
                                    time.sleep(0.50)
                                    pane_x = int(pt.x) + int(cw * args.chat_pane_left_ratio)
                                    hdr_y2 = int(pt.y) + int(ch * args.header_top_ratio)
                                    hdr_bgr2 = capture_bgr(pane_x, hdr_y2, int(pane_w * 0.85), hdr_h)
                                    hdr_lines2 = run_ocr(ocr_engine, hdr_bgr2, args.scale, min_score=args.min_score)
                                    hdr_text2 = " | ".join(l["text"] for l in hdr_lines2)
                                    ok_hdr2, _ = verify_header_title(hdr_text2, [args.group_name], [])
                                    if ok_hdr2:
                                        cx, cy = int(pt.x), int(pt.y)
                                        pending_jump = False
                                        last_waiting_header = None
                                        switched = True
                                        if prev_fg and prev_fg != hwnd:
                                            restore_fg = prev_fg
                                    else:
                                        print(f'[watcher] post-click header "{hdr_text2}" != {args.group_name}; retrying next tick')
                            finally:
                                if has_saved_cursor:
                                    user32.SetCursorPos(int(saved_cursor.x), int(saved_cursor.y))
                                if not switched and prev_fg and prev_fg != hwnd:
                                    focus_window(prev_fg)
                        else:
                            print(f"[watcher] new activity in {args.group_name}; waiting for {args.idle_seconds}s desktop idle...")

                    if not switched:
                        if args.once:
                            break
                        _sleep_next()
                        continue
                else:
                    last_waiting_header = None
                    pending_jump = False

            try:
                msg_y = cy + int(ch * args.message_top_ratio)
                msg_h = max(1, int(ch * (args.message_bottom_ratio - args.message_top_ratio)))
                pane_bgr = capture_bgr(pane_x, msg_y, pane_w, msg_h)
                ocr_lines = run_ocr(ocr_engine, pane_bgr, args.scale, min_score=args.min_score)
                messages = extract_chat_messages(pane_bgr, ocr_lines, self_person_key=args.self_person)

                if (
                    not args.disable_scroll_up
                    and messages
                    and messages[0].get("top_clipped")
                ):
                    now_clip_ts = time.time()
                    clip_sig = normalize_local_key("".join(messages[0].get("lines", [])[-3:]))
                    if clip_sig and not is_locally_seen(seen_clipped, clip_sig, now_ts=now_clip_ts):
                        print("[watcher] detected clipped top on long message; attempting idle-gated scroll-up recovery...")
                        recovered, attempted = recover_clipped_top(
                            ocr_engine=ocr_engine,
                            pane_x=pane_x,
                            pane_y=msg_y,
                            pane_w=pane_w,
                            pane_h=msg_h,
                            scale=args.scale,
                            min_score=args.min_score,
                            self_person_key=args.self_person,
                            idle_seconds=args.idle_seconds,
                            scroll_steps=args.scroll_steps,
                        )
                        if attempted:
                            seen_clipped.append((now_clip_ts, clip_sig))
                        if recovered:
                            messages = recovered + messages[1:]
            finally:
                if restore_fg:
                    focus_window(restore_fg)

            now_ts = time.time()
            for msg in messages:
                if msg["line_count"] < args.min_lines:
                    continue
                if not msg["sender_raw"] or not msg["title"]:
                    continue
                if is_locally_seen(seen, msg["title"], now_ts=now_ts):
                    continue
                if is_odaily_share_card(msg) or is_post_dedup_notice(msg):
                    print(
                        f'[watcher] skipped odaily share card/link: sender="{msg["sender_raw"]}" '
                        f'title="{msg["title"]}"'
                    )
                    seen.append((now_ts, normalize_local_key(msg["title"])))
                    continue

                if args.dry_run:
                    print(
                        f'[watcher][dry-run] QUALIFIED lines={msg["line_count"]} '
                        f'sender="{msg["sender_raw"]}" self={msg["is_self"]} title="{msg["title"]}"'
                    )
                    seen.append((now_ts, normalize_local_key(msg["title"])))
                else:
                    res = post_candidate(
                        session=session,
                        api_url=args.api_url,
                        token=token,
                        group_name=args.group_name,
                        msg=msg,
                        self_person_key=args.self_person,
                    )
                    seen.append((now_ts, normalize_local_key(msg["title"])))
                    data = res.get("data") or {}
                    print(
                        f'[watcher] uploaded id={data.get("id")} dedup={data.get("deduplicated")} '
                        f'person={data.get("sender_person_key")} sender="{msg["sender_raw"]}" '
                        f'lines={msg["line_count"]} title="{msg["title"]}"'
                    )
        except KeyboardInterrupt:
            print("[watcher] stopped by user")
            break
        except Exception as exc:
            print(f"[watcher] tick error: {exc}", file=sys.stderr)

        if args.once:
            break
        _sleep_next()


if __name__ == "__main__":
    main()
