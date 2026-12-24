from __future__ import annotations

import argparse
import ctypes
from pathlib import Path
import sys
import time

import cv2
import numpy as np
from rapidocr_onnxruntime import RapidOCR

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from wechat_search_input_test import (  # noqa: E402
    DEFAULT_TEXT,
    VK_CONTROL,
    VK_V,
    crop_ratio,
    get_clipboard_text,
    normalize_title,
    send_hotkey,
    set_clipboard_text,
    verify_header_title,
)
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

GROUP_PRESETS: dict[str, dict[str, object]] = {
    "pow": {
        "label": "星球日报🌏新POW群",
        "list_hints": ["新POW", "POW", "星球日报"],
        "verify_tokens": ["星球日报", "新POW群"],
        "forbid_tokens": ["产品", "舰队"],
        "prefer_blue_emoji": True,
    },
    "kuaixun": {
        "label": "快讯新群0613",
        "list_hints": ["快讯新群0613", "快讯新群"],
        "verify_tokens": ["快讯新群0613"],
        "forbid_tokens": [],
        "prefer_blue_emoji": False,
    },
    "team": {
        "label": "学习小team",
        "list_hints": ["学习小team", "学习小"],
        "verify_tokens": ["学习小team"],
        "forbid_tokens": [],
        "prefer_blue_emoji": False,
    },
    "team0802": {
        "label": "学习小team0802",
        "list_hints": ["学习小team0802", "team0802", "学习小team"],
        "verify_tokens": ["学习小team0802"],
        "forbid_tokens": [],
        "prefer_blue_emoji": False,
    },
}


def scroll_at(x: int, y: int, notches: int) -> None:
    """Scroll mouse wheel at (x, y). Negative notches scroll down."""
    if not user32.SetCursorPos(x, y):
        raise RuntimeError(f"SetCursorPos failed for ({x}, {y}).")
    time.sleep(0.04)
    delta = (int(notches) * WHEEL_DELTA) & 0xFFFFFFFF
    wheel = INPUT(
        type=INPUT_MOUSE,
        u=INPUTUNION(mi=MOUSEINPUT(mouseData=delta, dwFlags=MOUSEEVENTF_WHEEL)),
    )
    send_inputs([wheel])


def _has_blue_emoji_right_of_box(list_bgr: np.ndarray, line: dict) -> float:
    h, w = list_bgr.shape[:2]
    x1 = max(0, min(w - 1, int(line["right"])))
    x2 = max(x1 + 1, min(w, x1 + 28))
    y1 = max(0, int(line["top"]) - 2)
    y2 = max(y1 + 1, min(h, int(line["bottom"]) + 2))
    patch = list_bgr[y1:y2, x1:x2]
    if patch.size == 0:
        return 0.0
    b = patch[:, :, 0].astype(np.int16)
    r = patch[:, :, 2].astype(np.int16)
    blue_mask = (b > 130) & ((b - r) >= 25)
    return float(np.mean(blue_mask))


def rank_list_candidates(
    ocr_lines: list[dict],
    list_bgr: np.ndarray | None,
    *,
    list_hints: list[str],
    forbid_tokens: list[str],
    prefer_blue_emoji: bool = False,
) -> list[dict]:
    norm_hints = [normalize_title(h) for h in list_hints if normalize_title(h)]
    norm_forbids = [normalize_title(f) for f in forbid_tokens if normalize_title(f)]

    ranked: list[tuple[tuple[int, int, int, float, int], dict]] = []
    for line in ocr_lines:
        raw_text = str(line.get("text") or "")
        norm_text = normalize_title(raw_text)
        if not norm_text:
            continue
        if any(forbid in norm_text for forbid in norm_forbids):
            continue

        matched_lens = [len(hint) for hint in norm_hints if hint in norm_text]
        if not matched_lens:
            continue

        is_title_like = 0 if (":" in raw_text or "：" in raw_text) else 1
        best_hint_len = max(matched_lens)

        blue_ratio = 0.0
        blue_hit = 0
        if prefer_blue_emoji and list_bgr is not None:
            blue_ratio = _has_blue_emoji_right_of_box(list_bgr, line)
            blue_hit = 1 if blue_ratio >= 0.03 else 0

        enriched = dict(line)
        enriched["_blue_ratio"] = round(blue_ratio, 4)
        enriched["_best_hint_len"] = best_hint_len
        enriched["_is_title_like"] = is_title_like

        sort_key = (
            is_title_like,
            best_hint_len,
            blue_hit,
            float(line.get("score") or 0.0),
            -int(line["top"]),
        )
        ranked.append((sort_key, enriched))

    ranked.sort(key=lambda item: item[0], reverse=True)
    return [item[1] for item in ranked]


def find_standalone_group_window(
    windows: list[dict],
    required_tokens: list[str],
    forbid_tokens: list[str],
) -> dict | None:
    for win in windows:
        if win.get("minimized"):
            continue
        ok, _ = verify_header_title(str(win.get("title") or ""), required_tokens, forbid_tokens)
        if ok:
            return win
    return None


def _paste_and_readback(
    *,
    hwnd: int,
    ocr_engine: RapidOCR,
    cx: int,
    cy: int,
    pane_x: int,
    pane_w: int,
    ch: int,
    input_x: int,
    input_y: int,
    input_top_ratio: float,
    input_bottom_ratio: float,
    scale: float,
    min_score: float,
    text_to_paste: str,
    restore_clipboard: bool,
) -> None:
    if user32.GetForegroundWindow() != hwnd:
        raise RuntimeError("WeChat lost foreground focus before clicking input box.")
    print(f"Clicking input box at ({input_x},{input_y}) and pasting {len(text_to_paste)} chars (NO SEND)...")
    left_click_at(input_x, input_y)
    time.sleep(0.15)
    if user32.GetForegroundWindow() != hwnd:
        raise RuntimeError("WeChat lost foreground focus after clicking input box.")

    prior_clipboard = get_clipboard_text()
    try:
        set_clipboard_text(text_to_paste)
        send_hotkey(VK_CONTROL, VK_V)
        time.sleep(0.35)
    finally:
        if restore_clipboard and prior_clipboard is not None:
            try:
                set_clipboard_text(prior_clipboard)
            except Exception as exc:
                print(f"Warning: failed to restore clipboard ({exc})", file=sys.stderr)

    in_y1 = cy + int(ch * input_top_ratio)
    in_h = max(1, int(ch * (input_bottom_ratio - input_top_ratio)))
    in_bgr = capture_bgr(pane_x, in_y1, pane_w, in_h)
    in_lines = run_ocr(ocr_engine, in_bgr, scale, min_score=min_score)
    in_text = " ".join(line["text"] for line in in_lines)
    print(f'Input box OCR readback: {in_text or "<empty>"}')
    print("DONE: Text pasted into target group's input box. NO Enter/Send was triggered.")


def run_offline_check(args: argparse.Namespace, ocr_engine: RapidOCR, preset: dict[str, object]) -> int:
    img_path = Path(args.offline_image)
    if not img_path.is_file():
        raise RuntimeError(f"Offline image not found: {img_path}")
    img = cv2.imread(str(img_path))
    if img is None:
        raise RuntimeError(f"Failed to read offline image: {img_path}")
    h, w = img.shape[:2]
    print(f"Offline image: {img_path} ({w}x{h}) preset={args.group} ({preset['label']})")

    header_crop, _, _ = crop_ratio(
        img,
        args.chat_pane_left_ratio,
        args.header_top_ratio,
        args.header_right_ratio,
        args.header_bottom_ratio,
    )
    header_lines = run_ocr(ocr_engine, header_crop, args.scale, min_score=args.min_score)
    header_text = " | ".join(line["text"] for line in header_lines)
    ok_header, norm_header = verify_header_title(
        header_text,
        list(preset["verify_tokens"]),  # type: ignore[arg-type]
        list(preset["forbid_tokens"]),  # type: ignore[arg-type]
    )
    print(f"Header OCR: {header_text or '<empty>'} -> normalized={norm_header} verified={ok_header}")

    list_crop, lx, ly = crop_ratio(
        img,
        args.list_left_ratio,
        args.list_top_ratio,
        args.list_right_ratio,
        args.list_bottom_ratio,
    )
    list_lines = run_ocr(ocr_engine, list_crop, args.scale, min_score=args.min_score)
    candidates = rank_list_candidates(
        list_lines,
        list_crop,
        list_hints=list(preset["list_hints"]),  # type: ignore[arg-type]
        forbid_tokens=list(preset["forbid_tokens"]),  # type: ignore[arg-type]
        prefer_blue_emoji=bool(preset["prefer_blue_emoji"]),
    )
    print(f"Direct list candidates ({len(candidates)}):")
    for idx, cand in enumerate(candidates, 1):
        cx = lx + (cand["left"] + cand["right"]) // 2
        cy = ly + (cand["top"] + cand["bottom"]) // 2
        print(
            f'  [{idx}] "{cand["text"]}" at ({cx},{cy}) '
            f'score={cand["score"]:.2f} hint_len={cand["_best_hint_len"]} blue={cand["_blue_ratio"]:.3f}'
        )
    if not candidates:
        print("ERROR: No list candidate matched offline image.", file=sys.stderr)
        return 2
    best = candidates[0]
    bx = lx + (best["left"] + best["right"]) // 2
    by = ly + (best["top"] + best["bottom"]) // 2
    print(f'Top direct-list pick: "{best["text"]}" at ({bx},{by})')
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Zero-search direct WeChat group locator & clipboard paste test (NO SEND). "
            "Supports standalone popped-out group windows or direct left-list matching with strict header verification."
        )
    )
    parser.add_argument("--group", choices=sorted(GROUP_PRESETS.keys()), default="pow", help="Target fixed group preset.")
    parser.add_argument("--list", action="store_true", help="List visible Weixin.exe windows sorted left to right.")
    parser.add_argument("--window-index", type=int, default=0, help="1-based main WeChat window index (auto-selects if only 1).")
    parser.add_argument("--text", type=str, default=DEFAULT_TEXT, help="Text to paste into input box (never sent).")
    parser.add_argument("--text-file", type=str, default="", help="Optional UTF-8 file containing multi-line text to paste.")
    parser.add_argument("--dry-run", action="store_true", help="Preview detected windows, header, and left-list candidates without clicking or pasting.")
    parser.add_argument("--force-list-click", action="store_true", help="Click left-list candidate even if target group is already open.")
    parser.add_argument("--max-scroll-pages", type=int, default=4, help="Scroll attempts down the left chat list if not found on page 0.")
    parser.add_argument("--no-restore-clipboard", action="store_true", help="Do not restore previous clipboard text after pasting.")
    parser.add_argument("--offline-image", type=str, default="", help="Run offline direct-list & header verification against a screenshot.")

    parser.add_argument("--chat-pane-left-ratio", type=float, default=0.365)
    parser.add_argument("--list-left-ratio", type=float, default=0.08)
    parser.add_argument("--list-right-ratio", type=float, default=0.37)
    parser.add_argument("--list-top-ratio", type=float, default=0.09)
    parser.add_argument("--list-bottom-ratio", type=float, default=0.98)
    parser.add_argument("--header-top-ratio", type=float, default=0.03)
    parser.add_argument("--header-bottom-ratio", type=float, default=0.115)
    parser.add_argument("--header-right-ratio", type=float, default=0.88)
    parser.add_argument("--input-y-ratio", type=float, default=0.86)
    parser.add_argument("--input-top-ratio", type=float, default=0.79)
    parser.add_argument("--input-bottom-ratio", type=float, default=0.94)
    parser.add_argument("--click-delay-ms", type=int, default=500)
    parser.add_argument("--scale", type=float, default=1.5)
    parser.add_argument("--min-score", type=float, default=0.45)
    args = parser.parse_args()

    preset = GROUP_PRESETS[args.group]
    ocr_engine = RapidOCR()

    if args.offline_image:
        sys.exit(run_offline_check(args, ocr_engine, preset))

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

    text_to_paste = Path(args.text_file).read_text(encoding="utf-8") if args.text_file else args.text
    text_to_paste = text_to_paste.strip()
    if not text_to_paste:
        raise RuntimeError("Paste text is empty.")

    required_tokens = list(preset["verify_tokens"])  # type: ignore[arg-type]
    forbid_tokens = list(preset["forbid_tokens"])  # type: ignore[arg-type]
    list_hints = list(preset["list_hints"])  # type: ignore[arg-type]
    prefer_blue = bool(preset["prefer_blue_emoji"])

    # 1. Check popped-out standalone group window first (zero search, zero list click).
    standalone = find_standalone_group_window(windows, required_tokens, forbid_tokens)
    if standalone is not None and not args.force_list_click:
        print(f"Found standalone popped-out window: pid={standalone['pid']} title={standalone['title']}")
        if args.dry_run:
            print("DryRun: would focus standalone group window and paste without sending.")
            return
        hwnd = standalone["hwnd"]
        if not focus_window(hwnd) and user32.GetForegroundWindow() != hwnd:
            raise RuntimeError("Failed to focus standalone WeChat window.")
        time.sleep(0.20)
        pt = POINT(0, 0)
        user32.ClientToScreen(hwnd, ctypes.byref(pt))
        cx, cy = int(pt.x), int(pt.y)
        cw, ch = standalone["client_w"], standalone["client_h"]
        _paste_and_readback(
            hwnd=hwnd,
            ocr_engine=ocr_engine,
            cx=cx,
            cy=cy,
            pane_x=cx,
            pane_w=cw,
            ch=ch,
            input_x=cx + int(cw * 0.50),
            input_y=cy + int(ch * args.input_y_ratio),
            input_top_ratio=args.input_top_ratio,
            input_bottom_ratio=args.input_bottom_ratio,
            scale=args.scale,
            min_score=args.min_score,
            text_to_paste=text_to_paste,
            restore_clipboard=not args.no_restore_clipboard,
        )
        return

    # 2. Select main WeChat window.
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
    print(
        f"Selected window [{window_index}] for preset={args.group} ({preset['label']}): "
        f"pid={selected['pid']} client=({cx},{cy},{cw},{ch})"
    )

    header_x1 = cx + int(cw * args.chat_pane_left_ratio)
    header_y1 = cy + int(ch * args.header_top_ratio)
    header_w = max(1, int(cw * (args.header_right_ratio - args.chat_pane_left_ratio)))
    header_h = max(1, int(ch * (args.header_bottom_ratio - args.header_top_ratio)))

    pane_x = cx + int(cw * args.chat_pane_left_ratio)
    pane_w = max(1, cw - int(cw * args.chat_pane_left_ratio))
    input_x = pane_x + int(pane_w * 0.45)
    input_y = cy + int(ch * args.input_y_ratio)

    def read_header() -> tuple[bool, str, str]:
        bgr = capture_bgr(header_x1, header_y1, header_w, header_h)
        lines = run_ocr(ocr_engine, bgr, args.scale, min_score=args.min_score)
        raw = " | ".join(line["text"] for line in lines)
        ok, norm = verify_header_title(raw, required_tokens, forbid_tokens)
        return ok, raw, norm

    already_ok, pre_raw, pre_norm = read_header()
    print(f'Current header OCR: "{pre_raw or "<empty>"}" -> normalized="{pre_norm}" verified={already_ok}')

    list_x = cx + int(cw * args.list_left_ratio)
    list_y = cy + int(ch * args.list_top_ratio)
    list_w = max(1, int(cw * (args.list_right_ratio - args.list_left_ratio)))
    list_h = max(1, int(ch * (args.list_bottom_ratio - args.list_top_ratio)))

    if args.dry_run:
        list_bgr = capture_bgr(list_x, list_y, list_w, list_h)
        list_lines = run_ocr(ocr_engine, list_bgr, args.scale, min_score=args.min_score)
        cands = rank_list_candidates(
            list_lines,
            list_bgr,
            list_hints=list_hints,
            forbid_tokens=forbid_tokens,
            prefer_blue_emoji=prefer_blue,
        )
        print(f"DryRun: direct-list candidates ({len(cands)}):")
        for idx, cand in enumerate(cands, 1):
            tx = list_x + (cand["left"] + cand["right"]) // 2
            ty = list_y + (cand["top"] + cand["bottom"]) // 2
            print(f'  [{idx}] "{cand["text"]}" at ({tx},{ty}) score={cand["score"]:.2f} blue={cand["_blue_ratio"]:.3f}')
        print(f"DryRun: would NOT use search; would verify header and paste {len(text_to_paste)} chars at ({input_x},{input_y}) WITHOUT sending.")
        return

    # 3. Direct-list lookup (only if not already on target, or --force-list-click is set)
    if not already_ok or args.force_list_click:
        verified = False
        prev_list_bgr: np.ndarray | None = None
        for page in range(max(0, args.max_scroll_pages) + 1):
            list_bgr = capture_bgr(list_x, list_y, list_w, list_h)
            if prev_list_bgr is not None:
                diff = float(np.mean(np.abs(list_bgr.astype(np.int16) - prev_list_bgr.astype(np.int16))))
                if diff < 1.5:
                    print(f"Left list stopped scrolling at page {page} (diff={diff:.2f}).")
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
            print(f"Page {page}: {len(cands)} direct-list candidate(s)")
            for cand in cands[:3]:
                tx = list_x + (cand["left"] + cand["right"]) // 2
                ty = list_y + (cand["top"] + cand["bottom"]) // 2
                print(f'  Clicking "{cand["text"]}" at ({tx},{ty}) [blue={cand["_blue_ratio"]:.3f}]...')
                left_click_at(tx, ty)
                time.sleep(args.click_delay_ms / 1000.0)
                ok_post, post_raw, post_norm = read_header()
                print(f'  Post-click header OCR: "{post_raw or "<empty>"}" -> normalized="{post_norm}" verified={ok_post}')
                if ok_post:
                    verified = True
                    break
            if verified:
                break
            if page < max(0, args.max_scroll_pages):
                mid_x = list_x + list_w // 2
                mid_y = list_y + list_h // 2
                print(f"Target not verified on page {page}; scrolling left list down at ({mid_x},{mid_y})...")
                scroll_at(mid_x, mid_y, -5)
                time.sleep(0.35)

        if not verified:
            raise RuntimeError(
                f'Could not directly locate and verify "{preset["label"]}" in left list '
                f'(checked {max(0, args.max_scroll_pages) + 1} page(s)). Aborting before input.'
            )

    # 4. Paste into input box without sending
    _paste_and_readback(
        hwnd=hwnd,
        ocr_engine=ocr_engine,
        cx=cx,
        cy=cy,
        pane_x=pane_x,
        pane_w=pane_w,
        ch=ch,
        input_x=input_x,
        input_y=input_y,
        input_top_ratio=args.input_top_ratio,
        input_bottom_ratio=args.input_bottom_ratio,
        scale=args.scale,
        min_score=args.min_score,
        text_to_paste=text_to_paste,
        restore_clipboard=not args.no_restore_clipboard,
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
