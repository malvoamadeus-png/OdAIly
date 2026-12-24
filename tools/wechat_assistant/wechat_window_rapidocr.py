import argparse
import ctypes
from ctypes import wintypes
import re
import sys
import time

import cv2
import numpy as np
from PIL import ImageGrab
from rapidocr_onnxruntime import RapidOCR

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
VK_RETURN = 0x0D
VK_CONTROL = 0x11
SW_RESTORE = 9
MONITOR_DEFAULTTONEAREST = 2


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", RECT),
        ("rcWork", RECT),
        ("dwFlags", wintypes.DWORD),
        ("szDevice", wintypes.WCHAR * 32),
    ]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", INPUTUNION)]


EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

user32.EnumWindows.argtypes = [EnumWindowsProc, wintypes.LPARAM]
user32.EnumWindows.restype = wintypes.BOOL
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.IsIconic.argtypes = [wintypes.HWND]
user32.IsIconic.restype = wintypes.BOOL
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
user32.GetWindowRect.restype = wintypes.BOOL
user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
user32.GetClientRect.restype = wintypes.BOOL
user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(POINT)]
user32.ClientToScreen.restype = wintypes.BOOL
user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.MonitorFromWindow.restype = wintypes.HANDLE
user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFOEXW)]
user32.GetMonitorInfoW.restype = wintypes.BOOL
user32.GetDpiForWindow.argtypes = [wintypes.HWND]
user32.GetDpiForWindow.restype = wintypes.UINT
user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
user32.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.BringWindowToTop.argtypes = [wintypes.HWND]
user32.BringWindowToTop.restype = wintypes.BOOL
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL
user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
user32.AttachThreadInput.restype = wintypes.BOOL
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.SetCursorPos.restype = wintypes.BOOL
user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT

kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
kernel32.GetCurrentThreadId.argtypes = []
kernel32.GetCurrentThreadId.restype = wintypes.DWORD

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def get_process_exe_name(pid: int) -> str:
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(512)
        size = wintypes.DWORD(len(buf))
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value.rsplit("\\", 1)[-1].lower()
        return ""
    finally:
        kernel32.CloseHandle(handle)


def get_window_text(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buf, len(buf))
    return buf.value


def get_window_class(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, len(buf))
    return buf.value


def get_wechat_windows():
    found = []

    @EnumWindowsProc
    def callback(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if get_process_exe_name(pid.value) != "weixin.exe":
            return True
        title = get_window_text(hwnd)
        if not title or not title.strip():
            return True

        w_rect = RECT()
        c_rect = RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(w_rect)):
            return True
        if not user32.GetClientRect(hwnd, ctypes.byref(c_rect)):
            return True

        origin = POINT(0, 0)
        user32.ClientToScreen(hwnd, ctypes.byref(origin))
        monitor = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
        mon_info = MONITORINFOEXW()
        mon_info.cbSize = ctypes.sizeof(MONITORINFOEXW)
        user32.GetMonitorInfoW(monitor, ctypes.byref(mon_info))

        found.append(
            {
                "pid": int(pid.value),
                "hwnd": int(hwnd),
                "title": title,
                "class": get_window_class(hwnd),
                "minimized": bool(user32.IsIconic(hwnd)),
                "window_x": int(w_rect.left),
                "window_y": int(w_rect.top),
                "window_w": int(w_rect.right - w_rect.left),
                "window_h": int(w_rect.bottom - w_rect.top),
                "client_x": int(origin.x),
                "client_y": int(origin.y),
                "client_w": int(c_rect.right - c_rect.left),
                "client_h": int(c_rect.bottom - c_rect.top),
                "monitor": mon_info.szDevice.rstrip("\x00"),
                "dpi": int(user32.GetDpiForWindow(hwnd)),
            }
        )
        return True

    user32.EnumWindows(callback, 0)
    found.sort(key=lambda item: (item["client_x"], item["client_y"]))
    return found


def focus_window(hwnd: int) -> bool:
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    if user32.GetForegroundWindow() == hwnd:
        return True

    fg = user32.GetForegroundWindow()
    fg_thread = user32.GetWindowThreadProcessId(fg, None) if fg else 0
    cur_thread = kernel32.GetCurrentThreadId()
    attached = False
    try:
        if fg_thread and fg_thread != cur_thread:
            attached = bool(user32.AttachThreadInput(cur_thread, fg_thread, True))
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        if attached:
            user32.AttachThreadInput(cur_thread, fg_thread, False)
    return user32.GetForegroundWindow() == hwnd


def send_inputs(items):
    arr = (INPUT * len(items))(*items)
    sent = user32.SendInput(len(items), arr, ctypes.sizeof(INPUT))
    if sent != len(items):
        err = ctypes.get_last_error()
        raise RuntimeError(f"SendInput sent {sent} of {len(items)} events (Win32 error {err}).")


def left_click_at(x: int, y: int):
    if not user32.SetCursorPos(x, y):
        raise RuntimeError(f"SetCursorPos failed for ({x}, {y}).")
    time.sleep(0.04)
    down = INPUT(type=INPUT_MOUSE, u=INPUTUNION(mi=MOUSEINPUT(dwFlags=MOUSEEVENTF_LEFTDOWN)))
    up = INPUT(type=INPUT_MOUSE, u=INPUTUNION(mi=MOUSEINPUT(dwFlags=MOUSEEVENTF_LEFTUP)))
    send_inputs([down, up])


def send_unicode_text(text: str):
    if not text:
        return
    events = []
    for ch in text:
        code = ord(ch)
        events.append(
            INPUT(type=INPUT_KEYBOARD, u=INPUTUNION(ki=KEYBDINPUT(wVk=0, wScan=code, dwFlags=KEYEVENTF_UNICODE)))
        )
        events.append(
            INPUT(
                type=INPUT_KEYBOARD,
                u=INPUTUNION(ki=KEYBDINPUT(wVk=0, wScan=code, dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)),
            )
        )
    send_inputs(events)


def send_enter(use_ctrl_enter: bool):
    if use_ctrl_enter:
        events = [
            INPUT(type=INPUT_KEYBOARD, u=INPUTUNION(ki=KEYBDINPUT(wVk=VK_CONTROL, dwFlags=0))),
            INPUT(type=INPUT_KEYBOARD, u=INPUTUNION(ki=KEYBDINPUT(wVk=VK_RETURN, dwFlags=0))),
            INPUT(type=INPUT_KEYBOARD, u=INPUTUNION(ki=KEYBDINPUT(wVk=VK_RETURN, dwFlags=KEYEVENTF_KEYUP))),
            INPUT(type=INPUT_KEYBOARD, u=INPUTUNION(ki=KEYBDINPUT(wVk=VK_CONTROL, dwFlags=KEYEVENTF_KEYUP))),
        ]
    else:
        events = [
            INPUT(type=INPUT_KEYBOARD, u=INPUTUNION(ki=KEYBDINPUT(wVk=VK_RETURN, dwFlags=0))),
            INPUT(type=INPUT_KEYBOARD, u=INPUTUNION(ki=KEYBDINPUT(wVk=VK_RETURN, dwFlags=KEYEVENTF_KEYUP))),
        ]
    send_inputs(events)


def capture_bgr(x: int, y: int, width: int, height: int) -> np.ndarray:
    pil_img = ImageGrab.grab(bbox=(x, y, x + width, y + height), all_screens=True)
    return cv2.cvtColor(np.array(pil_img), cv2.COLOR_RGB2BGR)


def mask_avatars_and_images(bgr: np.ndarray, filter_images: bool):
    """Mask left/right avatar columns and optionally mask non-bubble media/image blocks."""
    out = bgr.copy()
    h, w = out.shape[:2]
    if w < 140 or h < 60:
        return out, []

    left_avatar = min(64, max(40, int(w * 0.12)))
    right_avatar = min(58, max(36, int(w * 0.11)))

    # Estimate chat background BGR from clean strip before right avatar column.
    sx1 = max(left_avatar + 10, w - right_avatar - 36)
    sx2 = max(sx1 + 1, w - right_avatar - 4)
    strip = out[::2, sx1:sx2:2].reshape(-1, 3)
    quant = (strip[:, 2] >> 2).astype(np.int32) << 12 | (strip[:, 1] >> 2).astype(np.int32) << 6 | (strip[:, 0] >> 2).astype(np.int32)
    vals, counts = np.unique(quant, return_counts=True)
    best_q = int(vals[np.argmax(counts)])
    bg_r, bg_g, bg_b = ((best_q >> 12) & 63) << 2, ((best_q >> 6) & 63) << 2, (best_q & 63) << 2
    close_mask = (
        (np.abs(strip[:, 2].astype(np.int32) - bg_r) <= 6)
        & (np.abs(strip[:, 1].astype(np.int32) - bg_g) <= 6)
        & (np.abs(strip[:, 0].astype(np.int32) - bg_b) <= 6)
    )
    if np.any(close_mask):
        bg_b, bg_g, bg_r = np.mean(strip[close_mask], axis=0).astype(np.uint8).tolist()

    bg_color = np.array([bg_b, bg_g, bg_r], dtype=np.uint8)
    out[:, :left_avatar] = bg_color
    out[:, max(0, w - right_avatar) :] = bg_color

    detected = []
    if not filter_images:
        return out, detected

    bg_lum = (int(bg_r) + int(bg_g) + int(bg_b)) // 3
    is_light = bg_lum > 128

    roi = out[:, left_avatar : max(left_avatar + 1, w - right_avatar)].astype(np.int16)
    diff = np.max(np.abs(roi - np.array([bg_b, bg_g, bg_r], dtype=np.int16)), axis=2) > 6
    active_rows = np.sum(diff[:, ::2], axis=1) >= 4

    y = 0
    while y < h:
        if not active_rows[y]:
            y += 1
            continue
        top = y
        gap = 0
        while y < h:
            if active_rows[y]:
                gap = 0
            else:
                gap += 1
                if gap > 4:
                    break
            y += 1
        bottom = y - gap - 1
        bh = bottom - top + 1
        if bh < 65:
            continue

        xs = np.where(np.any(diff[top : bottom + 1], axis=0))[0]
        if len(xs) == 0:
            continue
        min_x = int(xs[0]) + left_avatar
        max_x = int(xs[-1]) + left_avatar
        bw = max_x - min_x + 1
        if bw < 40:
            continue

        block = out[top : bottom + 1 : 2, min_x : max_x + 1 : 2].astype(np.int16)
        b_ch, g_ch, r_ch = block[:, :, 0], block[:, :, 1], block[:, :, 2]
        sat = np.maximum(np.maximum(r_ch, g_ch), b_ch) - np.minimum(np.minimum(r_ch, g_ch), b_ch)
        lum = (r_ch + g_ch + b_ch) // 3
        is_green = (g_ch >= 175) & ((g_ch - r_ch) >= 35) & ((g_ch - b_ch) >= 45)
        if is_light:
            is_gray = (sat <= 18) & (lum >= 215) & (lum <= min(245, bg_lum - 4))
        else:
            is_gray = (sat <= 18) & (lum >= (bg_lum + 8)) & (lum <= 85)

        bubble_ratio = float(np.mean(is_green | is_gray))
        if bubble_ratio < 0.16:
            detected.append(
                {
                    "left": min_x,
                    "top": top,
                    "right": max_x,
                    "bottom": bottom,
                    "bubble_fill": round(bubble_ratio, 3),
                }
            )
            pad_l = max(0, min_x - 2)
            pad_r = min(w, max_x + 3)
            out[top : bottom + 1, pad_l:pad_r] = bg_color

    return out, detected


def run_ocr(ocr_engine: RapidOCR, bgr: np.ndarray, scale: float, hint: str = "", min_score: float = 0.45):
    if scale != 1.0:
        img = cv2.resize(bgr, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    else:
        img = bgr

    raw_results, _ = ocr_engine(img)
    if not raw_results:
        return []

    norm_hint = re.sub(r"\s+", "", hint)
    out = []
    for box, text, score in raw_results:
        sc = float(score)
        if sc < min_score:
            continue
        if norm_hint:
            norm_line = re.sub(r"\s+", "", text)
            if norm_hint.lower() not in norm_line.lower():
                continue

        xs = [pt[0] / scale for pt in box]
        ys = [pt[1] / scale for pt in box]
        out.append(
            {
                "text": text,
                "score": sc,
                "left": int(np.floor(min(xs))),
                "top": int(np.floor(min(ys))),
                "right": int(np.ceil(max(xs))),
                "bottom": int(np.ceil(max(ys))),
            }
        )

    out.sort(key=lambda item: (item["top"], item["left"]))
    return out


def normalize_ws(text: str) -> str:
    return re.sub(r"\s+", "", text).lower()


def main():
    parser = argparse.ArgumentParser(description="Locate WeChat window, click chat, optionally send text, and read messages with RapidOCR.")
    parser.add_argument("--list", action="store_true", help="List visible Weixin.exe windows sorted left to right.")
    parser.add_argument("--window-index", type=int, default=0, help="1-based window index from --list.")
    parser.add_argument("--hint", type=str, default="", help="Group name fragment to match.")
    parser.add_argument("--dry-run", action="store_true", help="Preview coordinates without clicking or typing.")
    parser.add_argument("--list-width-ratio", type=float, default=0.33)
    parser.add_argument("--chat-pane-left-ratio", type=float, default=0.33)
    parser.add_argument("--title-height-ratio", type=float, default=0.13)
    parser.add_argument("--message-bottom-ratio", type=float, default=0.78)
    parser.add_argument("--scale", type=float, default=1.5, help="Upscale factor before RapidOCR (default 1.5).")
    parser.add_argument("--min-score", type=float, default=0.45, help="Minimum OCR confidence threshold.")
    parser.add_argument("--match-index", type=int, default=1, help="1-based chat-list match to click.")
    parser.add_argument("--click-delay-ms", type=int, default=500)
    parser.add_argument("--skip-title-check", action="store_true")
    parser.add_argument("--input-text", type=str, default="")
    parser.add_argument("--press-enter", action="store_true")
    parser.add_argument("--use-ctrl-enter", action="store_true")
    parser.add_argument("--input-y-ratio", type=float, default=0.88)
    parser.add_argument("--filter-images", action="store_true", help="Mask non-bubble photos/screenshots/stickers before OCR.")
    args = parser.parse_args()

    # Per-monitor DPI awareness v2 (-4)
    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))

    windows = get_wechat_windows()
    if not windows:
        raise RuntimeError("No visible Weixin.exe window with a non-empty title was found. Run from your interactive Windows desktop.")

    if args.list:
        for idx, w in enumerate(windows, 1):
            print(
                f"[{idx}] pid={w['pid']} monitor={w['monitor']} dpi={w['dpi']} minimized={w['minimized']} "
                f"client=({w['client_x']},{w['client_y']},{w['client_w']},{w['client_h']}) title={w['title']}"
            )
        return

    if args.window_index < 1 or args.window_index > len(windows):
        for idx, w in enumerate(windows, 1):
            print(f"[{idx}] pid={w['pid']} client=({w['client_x']},{w['client_y']},{w['client_w']},{w['client_h']}) monitor={w['monitor']}")
        raise RuntimeError("Choose one window with --window-index N.")
    if not args.hint.strip():
        raise RuntimeError("Provide a group-name fragment with --hint.")
    if args.press_enter and not args.input_text:
        raise RuntimeError("--press-enter requires --input-text.")
    if args.input_text:
        if "\r" in args.input_text or "\n" in args.input_text:
            raise RuntimeError("--input-text must be single-line.")
        if args.skip_title_check:
            raise RuntimeError("Refusing to send --input-text when --skip-title-check is set.")

    selected = windows[args.window_index - 1]
    if selected["minimized"]:
        raise RuntimeError("Selected WeChat window is minimized; restore it first.")

    hwnd = selected["hwnd"]
    if not args.dry_run:
        focused = focus_window(hwnd)
        time.sleep(0.15)
        if not focused and user32.GetForegroundWindow() != hwnd:
            raise RuntimeError("Failed to bring the selected WeChat window to foreground. Aborting before click.")
        pt = POINT(0, 0)
        user32.ClientToScreen(hwnd, ctypes.byref(pt))
        selected["client_x"] = int(pt.x)
        selected["client_y"] = int(pt.y)

    ocr_engine = RapidOCR()

    pane_offset_x = int(selected["client_w"] * args.chat_pane_left_ratio)
    pane_w = max(1, selected["client_w"] - pane_offset_x)
    pane_x = selected["client_x"] + pane_offset_x
    title_h = max(1, int(selected["client_h"] * args.title_height_ratio))
    norm_hint = normalize_ws(args.hint)

    print(
        f"Selected window: index={args.window_index}, pid={selected['pid']}, monitor={selected['monitor']}, "
        f"client=({selected['client_x']},{selected['client_y']},{selected['client_w']},{selected['client_h']}), RapidOCR scale={args.scale}x"
    )

    pre_header_bgr = capture_bgr(pane_x, selected["client_y"], pane_w, title_h)
    pre_header_lines = run_ocr(ocr_engine, pre_header_bgr, args.scale, min_score=args.min_score)
    pre_header_text = " | ".join(line["text"] for line in pre_header_lines)
    print(f"Current header OCR: {pre_header_text or '<empty>'}")

    already_in_group = norm_hint in normalize_ws(pre_header_text)
    if already_in_group:
        print(f'Already in target session containing "{args.hint}"; skipping chat-list click.')
        if args.dry_run:
            if args.input_text:
                in_x = pane_x + pane_w // 2
                in_y = selected["client_y"] + int(selected["client_h"] * args.input_y_ratio)
                print(f'DryRun: already in group; would click input ({in_x},{in_y}), type "{args.input_text}", press_enter={args.press_enter}.')
            return
    else:
        list_w = max(1, int(selected["client_w"] * args.list_width_ratio))
        list_bgr = capture_bgr(selected["client_x"], selected["client_y"], list_w, selected["client_h"])
        matches = run_ocr(ocr_engine, list_bgr, args.scale, hint=args.hint, min_score=args.min_score)
        if not matches:
            print(f'No OCR line containing "{args.hint}" was found in the chat-list crop (0..{list_w}px).')
            return

        print(f"Found {len(matches)} chat-list match(es):")
        for i, m in enumerate(matches, 1):
            cx = selected["client_x"] + (m["left"] + m["right"]) // 2
            cy = selected["client_y"] + (m["top"] + m["bottom"]) // 2
            print(f'  [{i}] "{m["text"]}" (score={m["score"]:.2f}) click=({cx},{cy})')

        if args.match_index < 1 or args.match_index > len(matches):
            raise RuntimeError(f"--match-index {args.match_index} out of range (1..{len(matches)}).")

        target = matches[args.match_index - 1]
        click_x = selected["client_x"] + (target["left"] + target["right"]) // 2
        click_y = selected["client_y"] + (target["top"] + target["bottom"]) // 2

        if args.dry_run:
            print(f"DryRun: would click match [{args.match_index}] at ({click_x},{click_y}).")
            return

        print(f"Clicking match [{args.match_index}] at ({click_x},{click_y})...")
        left_click_at(click_x, click_y)
        time.sleep(args.click_delay_ms / 1000.0)

        pane_offset_x = max(int(selected["client_w"] * args.chat_pane_left_ratio), target["right"] + 24)
        pane_offset_x = min(pane_offset_x, max(1, selected["client_w"] - 80))
        pane_w = max(1, selected["client_w"] - pane_offset_x)
        pane_x = selected["client_x"] + pane_offset_x

        post_header_bgr = capture_bgr(pane_x, selected["client_y"], pane_w, title_h)
        post_header_lines = run_ocr(ocr_engine, post_header_bgr, args.scale, min_score=args.min_score)
        post_header_text = " | ".join(line["text"] for line in post_header_lines)
        print(f"Header OCR after click: {post_header_text or '<empty>'}")
        if not args.skip_title_check and norm_hint not in normalize_ws(post_header_text):
            raise RuntimeError(f'Session header OCR ("{post_header_text}") did not contain "{args.hint}". Aborting.')

    if args.input_text:
        if user32.GetForegroundWindow() != hwnd:
            raise RuntimeError("WeChat window lost foreground focus before typing.")
        in_x = pane_x + pane_w // 2
        in_y = selected["client_y"] + int(selected["client_h"] * args.input_y_ratio)
        print(f'Focusing input box at ({in_x},{in_y}) and typing "{args.input_text}"...')
        left_click_at(in_x, in_y)
        time.sleep(0.15)
        if user32.GetForegroundWindow() != hwnd:
            raise RuntimeError("WeChat window lost foreground focus after clicking input box.")
        send_unicode_text(args.input_text)
        time.sleep(0.12)
        if args.press_enter:
            print(f"Pressing Enter (ctrl_enter={args.use_ctrl_enter})...")
            send_enter(args.use_ctrl_enter)
            time.sleep(args.click_delay_ms / 1000.0)

    msg_y = selected["client_y"] + title_h
    msg_h = max(1, int(selected["client_h"] * args.message_bottom_ratio) - title_h)
    msg_bgr = capture_bgr(pane_x, msg_y, pane_w, msg_h)
    masked_bgr, img_blocks = mask_avatars_and_images(msg_bgr, args.filter_images)
    msg_lines = run_ocr(ocr_engine, masked_bgr, args.scale, min_score=args.min_score)

    combined = []
    for line in msg_lines:
        combined.append((msg_y + line["top"], pane_x + line["left"], f"(score={line['score']:.2f}) {line['text']}"))
    for blk in img_blocks:
        bw = blk["right"] - blk["left"] + 1
        bh = blk["bottom"] - blk["top"] + 1
        combined.append((msg_y + blk["top"], pane_x + blk["left"], f"[IMAGE {bw}x{bh} bubbleFill={blk['bubble_fill']}]"))
    combined.sort(key=lambda item: (item[0], item[1]))

    print(f"--- Message Area RapidOCR ({len(msg_lines)} text lines, {len(img_blocks)} masked image blocks) ---")
    for top, left, label in combined:
        print(f"[{left},{top}] {label}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
