from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import re
import sys
import time

import cv2
import numpy as np
from rapidocr_onnxruntime import RapidOCR

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from wechat_window_rapidocr import (  # noqa: E402
    INPUT,
    INPUT_KEYBOARD,
    INPUTUNION,
    KEYBDINPUT,
    KEYEVENTF_KEYUP,
    POINT,
    capture_bgr,
    focus_window,
    get_wechat_windows,
    left_click_at,
    run_ocr,
    send_inputs,
    user32,
)

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

VK_BACK = 0x08
VK_CONTROL = 0x11
VK_ESCAPE = 0x1B
VK_A = 0x41
VK_F = 0x46
VK_V = 0x56

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

DEFAULT_TEXT = (
    "媒体老师，我司研究员团队出了一篇解析谷歌论证比特币目前不受安全威胁的投教文章，"
    "想投稿一篇专栏，辛苦编辑老师帮忙审核～"
)

STOP_SECTION_LABELS = ("聊天记录", "搜一搜", "网络查找", "公众号", "小程序", "文章", "视频号")
SKIP_HEADER_LABELS = {"群聊", "联系人", "最常使用", "功能"}

# Explicit 64-bit-safe Win32 clipboard / memory signatures
user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.OpenClipboard.restype = wintypes.BOOL
user32.CloseClipboard.argtypes = []
user32.CloseClipboard.restype = wintypes.BOOL
user32.EmptyClipboard.argtypes = []
user32.EmptyClipboard.restype = wintypes.BOOL
user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.GetClipboardData.restype = wintypes.HANDLE
user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
user32.SetClipboardData.restype = wintypes.HANDLE
user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
user32.IsClipboardFormatAvailable.restype = wintypes.BOOL

kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalFree.restype = wintypes.HGLOBAL
kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalUnlock.restype = wintypes.BOOL


def _open_clipboard_with_retry(attempts: int = 5, delay_s: float = 0.05) -> None:
    for idx in range(attempts):
        if user32.OpenClipboard(None):
            return
        if idx + 1 < attempts:
            time.sleep(delay_s)
    err = ctypes.get_last_error()
    raise RuntimeError(f"OpenClipboard failed after {attempts} attempts (Win32 error {err}).")


def get_clipboard_text() -> str | None:
    if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
        return None
    _open_clipboard_with_retry()
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return None
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return None
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def set_clipboard_text(text: str) -> None:
    encoded = (text + "\x00").encode("utf-16-le")
    _open_clipboard_with_retry()
    hmem = None
    ownership_transferred = False
    try:
        if not user32.EmptyClipboard():
            raise RuntimeError(f"EmptyClipboard failed (Win32 error {ctypes.get_last_error()}).")
        hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
        if not hmem:
            raise RuntimeError(f"GlobalAlloc failed (Win32 error {ctypes.get_last_error()}).")
        ptr = kernel32.GlobalLock(hmem)
        if not ptr:
            raise RuntimeError(f"GlobalLock failed (Win32 error {ctypes.get_last_error()}).")
        try:
            ctypes.memmove(ptr, encoded, len(encoded))
        finally:
            kernel32.GlobalUnlock(hmem)
        if not user32.SetClipboardData(CF_UNICODETEXT, hmem):
            raise RuntimeError(f"SetClipboardData failed (Win32 error {ctypes.get_last_error()}).")
        ownership_transferred = True
    finally:
        user32.CloseClipboard()
        if hmem and not ownership_transferred:
            kernel32.GlobalFree(hmem)


def send_hotkey(mod_vk: int, key_vk: int) -> None:
    events = [
        INPUT(type=INPUT_KEYBOARD, u=INPUTUNION(ki=KEYBDINPUT(wVk=mod_vk, dwFlags=0))),
        INPUT(type=INPUT_KEYBOARD, u=INPUTUNION(ki=KEYBDINPUT(wVk=key_vk, dwFlags=0))),
        INPUT(type=INPUT_KEYBOARD, u=INPUTUNION(ki=KEYBDINPUT(wVk=key_vk, dwFlags=KEYEVENTF_KEYUP))),
        INPUT(type=INPUT_KEYBOARD, u=INPUTUNION(ki=KEYBDINPUT(wVk=mod_vk, dwFlags=KEYEVENTF_KEYUP))),
    ]
    send_inputs(events)


def send_key(vk: int) -> None:
    events = [
        INPUT(type=INPUT_KEYBOARD, u=INPUTUNION(ki=KEYBDINPUT(wVk=vk, dwFlags=0))),
        INPUT(type=INPUT_KEYBOARD, u=INPUTUNION(ki=KEYBDINPUT(wVk=vk, dwFlags=KEYEVENTF_KEYUP))),
    ]
    send_inputs(events)


def normalize_title(text: str) -> str:
    cleaned = re.sub(r"\s+", "", text or "")
    cleaned = re.sub(r"[（(]\d+[）)]", "", cleaned)
    cleaned = re.sub(r"[^\w\u4e00-\u9fff]+", "", cleaned)
    return cleaned.lower()


def parse_tokens(raw: str) -> list[str]:
    return [tok.strip() for tok in (raw or "").split(",") if tok.strip()]


def verify_header_title(
    header_text: str,
    required_tokens: list[str],
    forbid_tokens: list[str],
) -> tuple[bool, str]:
    normalized = normalize_title(header_text)
    if not normalized:
        return False, normalized
    for forbid in forbid_tokens:
        norm_forbid = normalize_title(forbid)
        if norm_forbid and norm_forbid in normalized:
            return False, normalized
    for req in required_tokens:
        norm_req = normalize_title(req)
        if norm_req and norm_req not in normalized:
            return False, normalized
    return True, normalized


def select_search_result(
    ocr_lines: list[dict],
    query: str,
    required_tokens: list[str],
    forbid_tokens: list[str],
) -> dict | None:
    ordered = sorted(ocr_lines, key=lambda item: (item["top"], item["left"]))
    norm_query = normalize_title(query)
    norm_required = [normalize_title(tok) for tok in required_tokens if normalize_title(tok)]
    norm_forbid = [normalize_title(tok) for tok in forbid_tokens if normalize_title(tok)]
    norm_stops = [normalize_title(lbl) for lbl in STOP_SECTION_LABELS]
    norm_skips = {normalize_title(lbl) for lbl in SKIP_HEADER_LABELS}

    candidates: list[tuple[int, int, int, float, dict]] = []
    for line in ordered:
        norm_line = normalize_title(str(line.get("text") or ""))
        if not norm_line:
            continue
        if any(stop in norm_line for stop in norm_stops):
            break
        if norm_line in norm_skips:
            continue
        if any(forbid in norm_line for forbid in norm_forbid):
            continue

        req_hits = sum(1 for req in norm_required if req in norm_line)
        query_hit = 1 if (norm_query and norm_query in norm_line) else 0
        if req_hits == 0 and query_hit == 0:
            continue
        # Rank higher req_hits and query_hit first, then higher position (smaller top), then OCR score.
        candidates.append((req_hits, query_hit, -int(line["top"]), float(line.get("score") or 0.0), line))

    if not candidates:
        return None
    candidates.sort(reverse=True)
    return candidates[0][4]


def crop_ratio(img: np.ndarray, x1_r: float, y1_r: float, x2_r: float, y2_r: float) -> tuple[np.ndarray, int, int]:
    h, w = img.shape[:2]
    x1 = max(0, min(w - 1, int(w * x1_r)))
    y1 = max(0, min(h - 1, int(h * y1_r)))
    x2 = max(x1 + 1, min(w, int(w * x2_r)))
    y2 = max(y1 + 1, min(h, int(h * y2_r)))
    return img[y1:y2, x1:x2], x1, y1


def locate_search_bar_from_image(
    ocr_engine: RapidOCR,
    img: np.ndarray,
    *,
    scale: float,
    min_score: float,
    fallback_x_ratio: float,
    fallback_y_ratio: float,
) -> tuple[int, int, str]:
    h, w = img.shape[:2]
    crop, ox, oy = crop_ratio(img, 0.09, 0.03, 0.34, 0.11)
    lines = run_ocr(ocr_engine, crop, scale, min_score=min_score)
    for line in lines:
        if "搜" in line["text"]:
            cx = ox + (line["left"] + line["right"]) // 2
            cy = oy + (line["top"] + line["bottom"]) // 2
            return cx, cy, f'OCR("{line["text"]}")'
    return int(w * fallback_x_ratio), int(h * fallback_y_ratio), "calibrated_ratio"


def run_offline_check(args: argparse.Namespace, ocr_engine: RapidOCR) -> int:
    img_path = Path(args.offline_image)
    if not img_path.is_file():
        raise RuntimeError(f"Offline image not found: {img_path}")
    img = cv2.imread(str(img_path))
    if img is None:
        raise RuntimeError(f"Failed to read offline image: {img_path}")
    h, w = img.shape[:2]
    print(f"Offline image: {img_path} ({w}x{h})")

    sx, sy, s_src = locate_search_bar_from_image(
        ocr_engine,
        img,
        scale=args.scale,
        min_score=args.min_score,
        fallback_x_ratio=args.search_x_ratio,
        fallback_y_ratio=args.search_y_ratio,
    )
    print(f"Search bar target: ({sx},{sy}) via {s_src}")

    header_crop, _, _ = crop_ratio(
        img,
        args.chat_pane_left_ratio,
        args.header_top_ratio,
        args.header_right_ratio,
        args.header_bottom_ratio,
    )
    header_lines = run_ocr(ocr_engine, header_crop, args.scale, min_score=args.min_score)
    header_text = " | ".join(line["text"] for line in header_lines)
    required = parse_tokens(args.verify_tokens)
    forbid = parse_tokens(args.forbid_tokens)
    ok, norm_header = verify_header_title(header_text, required, forbid)
    print(f"Header OCR: {header_text or '<empty>'}")
    print(f"Header normalized: {norm_header or '<empty>'} -> verified={ok} (required={required}, forbid={forbid})")

    list_crop, lx, ly = crop_ratio(
        img,
        args.list_left_ratio,
        args.search_results_top_ratio,
        args.list_right_ratio,
        args.search_results_bottom_ratio,
    )
    list_lines = run_ocr(ocr_engine, list_crop, args.scale, min_score=args.min_score)
    print(f"Left pane OCR lines ({len(list_lines)}):")
    for idx, line in enumerate(list_lines, 1):
        print(f"  [{idx}] ({lx + line['left']},{ly + line['top']}) {line['text']} (score={line['score']:.2f})")

    chosen = select_search_result(list_lines, args.search_query, required, forbid)
    if chosen:
        cx = lx + (chosen["left"] + chosen["right"]) // 2
        cy = ly + (chosen["top"] + chosen["bottom"]) // 2
        print(f'Left pane simulated match: "{chosen["text"]}" at ({cx},{cy})')
    else:
        print("Left pane simulated match: <none>")

    return 0 if ok else 2


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Test locating a WeChat group via search bar, strictly verifying the chat header, "
            "and pasting text into the input box via clipboard WITHOUT sending."
        )
    )
    parser.add_argument("--list", action="store_true", help="List visible Weixin.exe windows sorted left to right.")
    parser.add_argument("--window-index", type=int, default=0, help="1-based window index from --list (auto-selects if only 1 window).")
    parser.add_argument("--search-query", type=str, default="新POW群", help="Text pasted into WeChat search box.")
    parser.add_argument("--verify-tokens", type=str, default="星球日报,新POW群", help="Comma-separated tokens that MUST all appear in header.")
    parser.add_argument("--forbid-tokens", type=str, default="产品", help="Comma-separated tokens that MUST NOT appear in header or selected result.")
    parser.add_argument("--text", type=str, default=DEFAULT_TEXT, help="Text to paste into target group's input box (never sent).")
    parser.add_argument("--text-file", type=str, default="", help="Optional UTF-8 file containing multi-line text to paste.")
    parser.add_argument("--dry-run", action="store_true", help="Report window/ROI/current header without clicking, searching, or pasting.")
    parser.add_argument("--use-ctrl-f", action="store_true", help="Trigger search with Ctrl+F instead of clicking the search box.")
    parser.add_argument("--no-restore-clipboard", action="store_true", help="Leave pasted text in clipboard instead of restoring prior clipboard text.")
    parser.add_argument("--offline-image", type=str, default="", help="Run offline OCR & ROI verification on a screenshot file.")

    parser.add_argument("--search-x-ratio", type=float, default=0.20)
    parser.add_argument("--search-y-ratio", type=float, default=0.068)
    parser.add_argument("--list-left-ratio", type=float, default=0.08)
    parser.add_argument("--list-right-ratio", type=float, default=0.37)
    parser.add_argument("--search-results-top-ratio", type=float, default=0.10)
    parser.add_argument("--search-results-bottom-ratio", type=float, default=0.88)
    parser.add_argument("--chat-pane-left-ratio", type=float, default=0.365)
    parser.add_argument("--header-top-ratio", type=float, default=0.03)
    parser.add_argument("--header-bottom-ratio", type=float, default=0.115)
    parser.add_argument("--header-right-ratio", type=float, default=0.88)
    parser.add_argument("--input-y-ratio", type=float, default=0.86)
    parser.add_argument("--input-top-ratio", type=float, default=0.79)
    parser.add_argument("--input-bottom-ratio", type=float, default=0.94)
    parser.add_argument("--search-delay-ms", type=int, default=700)
    parser.add_argument("--click-delay-ms", type=int, default=600)
    parser.add_argument("--scale", type=float, default=1.5)
    parser.add_argument("--min-score", type=float, default=0.45)
    args = parser.parse_args()

    ocr_engine = RapidOCR()

    if args.offline_image:
        sys.exit(run_offline_check(args, ocr_engine))

    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))

    windows = get_wechat_windows()
    if not windows:
        raise RuntimeError(
            "No visible Weixin.exe window with a non-empty title was found. "
            "Run from your interactive unlocked Windows desktop."
        )

    if args.list:
        for idx, win in enumerate(windows, 1):
            print(
                f"[{idx}] pid={win['pid']} monitor={win['monitor']} dpi={win['dpi']} minimized={win['minimized']} "
                f"client=({win['client_x']},{win['client_y']},{win['client_w']},{win['client_h']}) title={win['title']}"
            )
        return

    window_index = args.window_index
    if window_index == 0:
        if len(windows) == 1:
            window_index = 1
        else:
            for idx, win in enumerate(windows, 1):
                print(
                    f"[{idx}] pid={win['pid']} client=({win['client_x']},{win['client_y']},{win['client_w']},{win['client_h']}) "
                    f"monitor={win['monitor']} title={win['title']}"
                )
            raise RuntimeError("Multiple Weixin.exe windows found; specify one with --window-index N.")

    if window_index < 1 or window_index > len(windows):
        raise RuntimeError(f"--window-index {window_index} out of range (1..{len(windows)}).")

    selected = windows[window_index - 1]
    if selected["minimized"]:
        raise RuntimeError("Selected WeChat window is minimized; restore it first.")

    text_to_paste = args.text
    if args.text_file:
        text_to_paste = Path(args.text_file).read_text(encoding="utf-8")
    text_to_paste = text_to_paste.strip()
    if not text_to_paste:
        raise RuntimeError("Paste text is empty.")

    required_tokens = parse_tokens(args.verify_tokens)
    forbid_tokens = parse_tokens(args.forbid_tokens)
    if not required_tokens:
        raise RuntimeError("--verify-tokens cannot be empty.")

    hwnd = selected["hwnd"]
    if not args.dry_run:
        focused = focus_window(hwnd)
        time.sleep(0.20)
        if not focused and user32.GetForegroundWindow() != hwnd:
            raise RuntimeError("Failed to bring the selected WeChat window to foreground. Aborting.")
        pt = POINT(0, 0)
        user32.ClientToScreen(hwnd, ctypes.byref(pt))
        selected["client_x"] = int(pt.x)
        selected["client_y"] = int(pt.y)

    cx, cy = selected["client_x"], selected["client_y"]
    cw, ch = selected["client_w"], selected["client_h"]
    print(f"Selected window [{window_index}]: pid={selected['pid']} monitor={selected['monitor']} client=({cx},{cy},{cw},{ch})")

    client_bgr = capture_bgr(cx, cy, cw, ch)
    sx_rel, sy_rel, s_src = locate_search_bar_from_image(
        ocr_engine,
        client_bgr,
        scale=args.scale,
        min_score=args.min_score,
        fallback_x_ratio=args.search_x_ratio,
        fallback_y_ratio=args.search_y_ratio,
    )
    search_x = cx + sx_rel
    search_y = cy + sy_rel

    header_x1 = cx + int(cw * args.chat_pane_left_ratio)
    header_y1 = cy + int(ch * args.header_top_ratio)
    header_w = max(1, int(cw * (args.header_right_ratio - args.chat_pane_left_ratio)))
    header_h = max(1, int(ch * (args.header_bottom_ratio - args.header_top_ratio)))

    pane_x = cx + int(cw * args.chat_pane_left_ratio)
    pane_w = max(1, cw - int(cw * args.chat_pane_left_ratio))
    input_x = pane_x + int(pane_w * 0.45)
    input_y = cy + int(ch * args.input_y_ratio)

    if args.dry_run:
        pre_header_bgr = capture_bgr(header_x1, header_y1, header_w, header_h)
        pre_header_lines = run_ocr(ocr_engine, pre_header_bgr, args.scale, min_score=args.min_score)
        pre_header_text = " | ".join(line["text"] for line in pre_header_lines)
        ok, norm_header = verify_header_title(pre_header_text, required_tokens, forbid_tokens)
        print(f"DryRun: search_bar=({search_x},{search_y}) via {s_src}, use_ctrl_f={args.use_ctrl_f}")
        print(f"DryRun: current_header=\"{pre_header_text or '<empty>'}\" normalized=\"{norm_header}\" verified={ok}")
        print(f"DryRun: would search \"{args.search_query}\", click matched group, verify header, and paste {len(text_to_paste)} chars at ({input_x},{input_y}) WITHOUT sending.")
        return

    prior_clipboard = get_clipboard_text()
    try:
        # 1. Activate search bar and paste query
        if args.use_ctrl_f:
            print(f"Pressing Ctrl+F to focus search bar and searching \"{args.search_query}\"...")
            send_hotkey(VK_CONTROL, VK_F)
        else:
            print(f"Clicking search bar at ({search_x},{search_y}) [{s_src}] and searching \"{args.search_query}\"...")
            left_click_at(search_x, search_y)
        time.sleep(0.15)
        if user32.GetForegroundWindow() != hwnd:
            raise RuntimeError("WeChat lost foreground focus before typing search query.")

        send_hotkey(VK_CONTROL, VK_A)
        time.sleep(0.05)
        send_key(VK_BACK)
        time.sleep(0.05)
        set_clipboard_text(args.search_query)
        send_hotkey(VK_CONTROL, VK_V)
        time.sleep(args.search_delay_ms / 1000.0)

        # 2. Capture search results and pick matching group
        res_x = cx + int(cw * args.list_left_ratio)
        res_y = cy + int(ch * args.search_results_top_ratio)
        res_w = max(1, int(cw * (args.list_right_ratio - args.list_left_ratio)))
        res_h = max(1, int(ch * (args.search_results_bottom_ratio - args.search_results_top_ratio)))
        res_bgr = capture_bgr(res_x, res_y, res_w, res_h)
        res_lines = run_ocr(ocr_engine, res_bgr, args.scale, min_score=args.min_score)

        print(f"Search dropdown OCR ({len(res_lines)} line(s)):")
        for idx, line in enumerate(res_lines, 1):
            print(f"  [{idx}] ({res_x + line['left']},{res_y + line['top']}) {line['text']} (score={line['score']:.2f})")

        chosen = select_search_result(res_lines, args.search_query, required_tokens, forbid_tokens)
        if not chosen:
            send_key(VK_ESCAPE)
            raise RuntimeError(
                f'No safe search result matched query="{args.search_query}" '
                f'required={required_tokens} forbid={forbid_tokens}.'
            )

        click_x = res_x + (chosen["left"] + chosen["right"]) // 2
        click_y = res_y + (chosen["top"] + chosen["bottom"]) // 2
        print(f'Clicking matched search result "{chosen["text"]}" at ({click_x},{click_y})...')
        left_click_at(click_x, click_y)
        time.sleep(args.click_delay_ms / 1000.0)

        # 3. Strictly verify opened chat header before touching input box
        post_header_bgr = capture_bgr(header_x1, header_y1, header_w, header_h)
        post_header_lines = run_ocr(ocr_engine, post_header_bgr, args.scale, min_score=args.min_score)
        post_header_text = " | ".join(line["text"] for line in post_header_lines)
        ok, norm_header = verify_header_title(post_header_text, required_tokens, forbid_tokens)
        print(f'Post-click header OCR: "{post_header_text or "<empty>"}" -> normalized="{norm_header}" verified={ok}')
        if not ok:
            raise RuntimeError(
                f'Header verification failed! got="{post_header_text}" '
                f'required={required_tokens} forbid={forbid_tokens}. Aborting before input.'
            )

        # 4. Focus input box and paste text WITHOUT sending
        if user32.GetForegroundWindow() != hwnd:
            raise RuntimeError("WeChat lost foreground focus before clicking input box.")
        print(f"Clicking input box at ({input_x},{input_y}) and pasting {len(text_to_paste)} chars (NO SEND)...")
        left_click_at(input_x, input_y)
        time.sleep(0.15)
        if user32.GetForegroundWindow() != hwnd:
            raise RuntimeError("WeChat lost foreground focus after clicking input box.")

        set_clipboard_text(text_to_paste)
        send_hotkey(VK_CONTROL, VK_V)
        time.sleep(0.35)

        # 5. OCR readback of input box to confirm paste succeeded
        in_y1 = cy + int(ch * args.input_top_ratio)
        in_h = max(1, int(ch * (args.input_bottom_ratio - args.input_top_ratio)))
        in_bgr = capture_bgr(pane_x, in_y1, pane_w, in_h)
        in_lines = run_ocr(ocr_engine, in_bgr, args.scale, min_score=args.min_score)
        in_text = " ".join(line["text"] for line in in_lines)
        print(f'Input box OCR readback: {in_text or "<empty>"}')
        print("DONE: Text pasted into target group's input box. NO Enter/Send was triggered.")
    finally:
        if not args.no_restore_clipboard and prior_clipboard is not None:
            try:
                set_clipboard_text(prior_clipboard)
            except Exception as exc:
                print(f"Warning: failed to restore clipboard ({exc})", file=sys.stderr)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
