"""macOS window discovery, activation, Retina-safe capture, and caffeinate guard."""

from __future__ import annotations

import os
import subprocess
import time
from dataclasses import dataclass
from typing import List, Optional, Tuple

import ApplicationServices
import cv2
import mss
import numpy as np
import Quartz
from AppKit import (
    NSApplicationActivateIgnoringOtherApps,
    NSRunningApplication,
    NSWorkspace,
)


@dataclass
class WindowInfo:
    window_id: int
    owner_name: str
    title: str
    x: int
    y: int
    width: int
    height: int
    pid: int

    @property
    def display_label(self) -> str:
        if self.title and self.title != self.owner_name:
            return f"{self.owner_name} — {self.title}"
        return self.owner_name


@dataclass
class CaptureFrame:
    """Captured window interior (below macOS titlebar) with exact coordinate mapping."""
    full_bgr: np.ndarray
    content_bgr: np.ndarray
    win: WindowInfo
    scale_x: float
    scale_y: float
    titlebar_px: int

    @property
    def content_h(self) -> int:
        return self.content_bgr.shape[0]

    @property
    def content_w(self) -> int:
        return self.content_bgr.shape[1]

    def content_px_to_screen_pt(self, cx: float, cy: float) -> Tuple[float, float]:
        """Convert (cx, cy) inside content_bgr to macOS logical screen points for PyAutoGUI."""
        sx = self.win.x + (cx / self.scale_x)
        sy = self.win.y + ((self.titlebar_px + cy) / self.scale_y)
        return (sx, sy)

    def content_box_to_screen_box(
        self, box: Tuple[float, float, float, float]
    ) -> Tuple[float, float, float, float]:
        x1, y1, x2, y2 = box
        sx1, sy1 = self.content_px_to_screen_pt(x1, y1)
        sx2, sy2 = self.content_px_to_screen_pt(x2, y2)
        return (sx1, sy1, sx2, sy2)


def list_macos_windows(min_width: int = 300, min_height: int = 200) -> List[WindowInfo]:
    """List visible normal application windows on macOS via Quartz (no System Events needed)."""
    options = (
        Quartz.kCGWindowListOptionOnScreenOnly
        | Quartz.kCGWindowListExcludeDesktopElements
    )
    raw_list = Quartz.CGWindowListCopyWindowInfo(options, Quartz.kCGNullWindowID) or []
    results: List[WindowInfo] = []
    seen_keys = set()

    my_pid = os.getpid()
    for w in raw_list:
        if w.get("kCGWindowLayer", 0) != 0:
            continue
        pid = int(w.get("kCGWindowOwnerPID", 0))
        if pid == my_pid:
            continue
        owner = str(w.get("kCGWindowOwnerName") or "").strip()
        if not owner or owner in {
            "Window Server",
            "Control Center",
            "Dock",
            "Notification Center",
            "E7 Secret Shop Refresh",
        }:
            continue

        bounds = w.get("kCGWindowBounds") or {}
        width = int(round(bounds.get("Width", 0)))
        height = int(round(bounds.get("Height", 0)))
        if width < min_width or height < min_height:
            continue

        title = str(w.get("kCGWindowName") or "").strip()
        if "e7 shop auto" in title.lower() or "secret shop refresh" in title.lower():
            continue
        wid = int(w.get("kCGWindowNumber", 0))
        x = int(round(bounds.get("X", 0)))
        y = int(round(bounds.get("Y", 0)))

        dedup_key = (owner, title, width, height)
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)

        results.append(
            WindowInfo(
                window_id=wid,
                owner_name=owner,
                title=title,
                x=x,
                y=y,
                width=width,
                height=height,
                pid=pid,
            )
        )

    # Put Epic Seven at the top if present
    results.sort(
        key=lambda item: (
            0 if "epic seven" in item.owner_name.lower() or "epic seven" in item.title.lower() else 1,
            item.owner_name.lower(),
        )
    )
    return results


def find_window_by_label_or_owner(query: str) -> Optional[WindowInfo]:
    """Find the latest bounds of a window by display_label, owner_name, or title."""
    q = query.strip().lower()
    if not q:
        return None
    windows = list_macos_windows()
    for w in windows:
        if w.display_label.lower() == q:
            return w
    for w in windows:
        if w.owner_name.lower() == q or w.title.lower() == q:
            return w
    for w in windows:
        if q in w.display_label.lower():
            return w
    return None


def activate_window(win: WindowInfo) -> bool:
    """Bring the target application window to the foreground using native AppKit + open fallback."""
    try:
        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(win.pid)
        if app is not None:
            app.activateWithOptions_(NSApplicationActivateIgnoringOtherApps)
            time.sleep(0.18)
            front = NSWorkspace.sharedWorkspace().frontmostApplication()
            if front is not None and int(front.processIdentifier()) == win.pid:
                return True
    except Exception:
        pass
    try:
        subprocess.run(
            ["open", "-a", win.owner_name],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2,
            check=False,
        )
        time.sleep(0.20)
        return True
    except Exception:
        return False


def detect_titlebar_px(full_bgr: np.ndarray, scale_y: float) -> int:
    """
    Detect standard macOS window titlebar height in image pixels.
    In macOS native/iPadOS apps, the titlebar is a ~24-32pt bright/flat strip at top.
    """
    h, w = full_bgr.shape[:2]
    max_scan = min(int(round(44 * scale_y)), h // 6)
    if max_scan <= 4:
        return 0

    gray = cv2.cvtColor(full_bgr[:max_scan, :], cv2.COLOR_BGR2GRAY)
    row_means = gray.mean(axis=1)
    row_stds = gray.std(axis=1)

    # Check if top rows look like a light/dark flat macOS titlebar transitioning into game canvas
    # Light titlebar (mean > 210, low std) transitioning sharply to dark game border (mean < 90)
    if row_means[min(6, max_scan - 1)] > 200:
        for y in range(int(14 * scale_y), max_scan):
            if row_means[y] < 120:
                return y

    # Dark mode macOS titlebar (uniform gray mean 30..75, std < 18) transitioning to black border
    if 25 <= row_means[min(6, max_scan - 1)] <= 85 and row_stds[min(6, max_scan - 1)] < 20:
        for y in range(int(18 * scale_y), max_scan):
            if row_means[y] < 18:
                return y

    # If window is fullscreen without a visible white titlebar, return 0
    return 0


def capture_window(win: WindowInfo) -> Optional[CaptureFrame]:
    """Capture the exact macOS window region via mss and compute Retina scale."""
    monitor = {
        "left": int(win.x),
        "top": int(win.y),
        "width": int(win.width),
        "height": int(win.height),
    }
    try:
        with mss.MSS() as sct:
            raw = sct.grab(monitor)
            bgra = np.asarray(raw, dtype=np.uint8)
            full_bgr = cv2.cvtColor(bgra, cv2.COLOR_BGRA2BGR)
    except Exception:
        return None

    if full_bgr.size == 0 or win.width <= 0 or win.height <= 0:
        return None

    img_h, img_w = full_bgr.shape[:2]
    scale_x = img_w / float(win.width)
    scale_y = img_h / float(win.height)
    titlebar_px = detect_titlebar_px(full_bgr, scale_y)
    content_bgr = full_bgr[titlebar_px:, :].copy() if titlebar_px > 0 else full_bgr

    return CaptureFrame(
        full_bgr=full_bgr,
        content_bgr=content_bgr,
        win=win,
        scale_x=scale_x,
        scale_y=scale_y,
        titlebar_px=titlebar_px,
    )


def check_macos_permissions() -> Tuple[bool, bool]:
    """Return (screen_recording_ok, accessibility_ok) using macOS native APIs."""
    try:
        sr_ok = bool(Quartz.CGPreflightScreenCaptureAccess())
    except Exception:
        sr_ok = False
    try:
        ax_ok = bool(ApplicationServices.AXIsProcessTrusted())
    except Exception:
        ax_ok = False
    return sr_ok, ax_ok


def is_window_frontmost(win: WindowInfo) -> bool:
    """Return True if the application owning win is currently frontmost."""
    try:
        front = NSWorkspace.sharedWorkspace().frontmostApplication()
        return front is not None and int(front.processIdentifier()) == win.pid
    except Exception:
        return False


def send_macos_notification(
    title: str,
    message: str,
    subtitle: str = "",
    sound: bool = True,
) -> None:
    """Display a native macOS Notification Center alert via osascript."""
    def _esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")

    parts = [f'display notification "{_esc(message)}" with title "{_esc(title)}"']
    if subtitle:
        parts.append(f'subtitle "{_esc(subtitle)}"')
    if sound:
        parts.append('sound name "Glass"')
    script = " ".join(parts)
    try:
        subprocess.Popen(
            ["osascript", "-e", script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        pass


def check_screen_recording_permission(win: WindowInfo) -> Tuple[bool, str]:
    """
    Quick sanity check: if Screen Recording permission is missing on macOS,
    mss captures only wallpaper/blank or solid colors instead of app content.
    """
    sr_ok, _ = check_macos_permissions()
    if not sr_ok:
        return False, "Chưa bật quyền Screen Recording trong System Settings → Privacy & Security."
    frame = capture_window(win)
    if frame is None:
        return False, "Không chụp được cửa sổ. Kiểm tra lại quyền Screen Recording."
    if frame.content_bgr.std() < 3.0:
        return False, "Ảnh chụp bị trống/đồng màu — hãy cấp quyền Screen Recording cho ứng dụng."
    return True, "OK"


class CaffeinateGuard:
    """Prevents macOS display sleep while auto-refresh is running."""

    def __init__(self) -> None:
        self._proc: Optional[subprocess.Popen] = None

    def start(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            return
        try:
            self._proc = subprocess.Popen(
                ["caffeinate", "-d", "-i"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            self._proc = None

    def stop(self) -> None:
        if self._proc is not None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=1.5)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            finally:
                self._proc = None
