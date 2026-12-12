"""Anti-ban humanization engine: wide safe click spread, curved mouse paths, variable timing, and human breaks."""

from __future__ import annotations

import math
import random
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, Optional, Tuple

import pyautogui
import Quartz

# Enable instant emergency fail-safe: slam mouse to top-left corner (0, 0) to abort!
pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.0


SPEED_PRESETS = {
    "safe": {
        "label": "An toàn (Chậm, giống người nhất)",
        "move_mult": 1.35,
        "after_click": (0.45, 0.80),
        "after_confirm_buy": (0.70, 1.15),
        "after_confirm_refresh": (1.10, 1.65),
        "scroll_duration": (0.30, 0.48),
        "after_scroll": (0.65, 1.00),
    },
    "balanced": {
        "label": "Cân bằng (Khuyên dùng)",
        "move_mult": 1.00,
        "after_click": (0.30, 0.58),
        "after_confirm_buy": (0.50, 0.85),
        "after_confirm_refresh": (0.85, 1.30),
        "scroll_duration": (0.24, 0.38),
        "after_scroll": (0.62, 0.92),
    },
    "fast": {
        "label": "Nhanh (Ít nghỉ hơn)",
        "move_mult": 0.72,
        "after_click": (0.18, 0.36),
        "after_confirm_buy": (0.35, 0.62),
        "after_confirm_refresh": (0.68, 1.02),
        "scroll_duration": (0.16, 0.26),
        "after_scroll": (0.35, 0.56),
    },
}


@dataclass
class HumanizeConfig:
    """Anti-ban behavior tuning."""
    # Wide click spread inside the safe interior of buttons (0.40 .. 0.92). Default 0.80 = large spread!
    click_spread: float = 0.80
    # Minimum separation between two consecutive clicks on the same button (fraction of button width)
    min_repeat_sep_ratio: float = 0.22
    speed_preset: str = "balanced"
    enable_human_breaks: bool = True
    short_break_range: Tuple[int, int] = (15, 28)
    short_break_sec: Tuple[float, float] = (2.5, 6.0)
    long_break_range: Tuple[int, int] = (55, 90)
    long_break_sec: Tuple[float, float] = (10.0, 20.0)


class Humanizer:
    """Executes humanized mouse moves, wide-spread safe clicks, natural scrolls, and breaks."""

    def __init__(
        self,
        config: HumanizeConfig,
        stop_event: threading.Event,
        pause_event: Optional[threading.Event] = None,
        log_fn: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.config = config
        self.stop_event = stop_event
        self.pause_event = pause_event
        self.log_fn = log_fn
        self._last_points: Dict[str, Tuple[float, float]] = {}
        self._next_short_break = random.randint(*config.short_break_range)
        self._next_long_break = random.randint(*config.long_break_range)
        self._since_short_break = 0
        self._since_long_break = 0

    @property
    def preset(self) -> dict:
        return SPEED_PRESETS.get(self.config.speed_preset, SPEED_PRESETS["balanced"])

    def sleep(self, lo: float, hi: float, allow_pause: bool = True) -> bool:
        """Interruptible randomized sleep (triangular distribution). Respects pause_event. Returns False if stopped."""
        mode = lo + (hi - lo) * random.uniform(0.30, 0.65)
        remaining = max(0.0, random.triangular(lo, hi, mode))
        last_ts = time.monotonic()
        while remaining > 0.0:
            if self.stop_event.is_set():
                return False
            if allow_pause and self.pause_event is not None and self.pause_event.is_set():
                time.sleep(0.05)
                last_ts = time.monotonic()
                continue
            now = time.monotonic()
            remaining -= max(0.0, now - last_ts)
            last_ts = now
            if remaining > 0.0:
                time.sleep(min(0.04, max(0.005, remaining)))
        return not self.stop_event.is_set()

    def sleep_phase(self, phase: str) -> bool:
        lo, hi = self.preset[phase]
        return self.sleep(lo, hi)

    def get_safe_inner_box(
        self,
        box: Tuple[float, float, float, float],
        margin_x_ratio: float = 0.08,
        margin_y_ratio: float = 0.14,
    ) -> Tuple[float, float, float, float]:
        """Compute the safe inner rectangle inside a button box scaled by click_spread."""
        x1, y1, x2, y2 = box
        w = max(4.0, x2 - x1)
        h = max(4.0, y2 - y1)

        # Safe outer border inset so clicks never spill onto the button border
        safe_x1 = x1 + w * margin_x_ratio
        safe_x2 = x2 - w * margin_x_ratio
        safe_y1 = y1 + h * margin_y_ratio
        safe_y2 = y2 - h * margin_y_ratio

        safe_w = max(2.0, safe_x2 - safe_x1)
        safe_h = max(2.0, safe_y2 - safe_y1)
        cx = (safe_x1 + safe_x2) * 0.5
        cy = (safe_y1 + safe_y2) * 0.5

        spread = max(0.25, min(0.95, self.config.click_spread))
        half_w = (safe_w * spread) * 0.5
        half_h = (safe_h * spread) * 0.5
        return (cx - half_w, cy - half_h, cx + half_w, cy + half_h)

    def sample_point_in_box(
        self,
        box: Tuple[float, float, float, float],
        button_key: str = "generic",
        margin_x_ratio: float = 0.08,
        margin_y_ratio: float = 0.14,
    ) -> Tuple[float, float]:
        """
        Sample a wide, well-spread random point inside the button's safe interior.
        Uses a broad Beta(1.35, 1.35) / Uniform mix and avoids repeating near the previous click.
        """
        ix1, iy1, ix2, iy2 = self.get_safe_inner_box(box, margin_x_ratio, margin_y_ratio)
        iw = max(2.0, ix2 - ix1)
        ih = max(2.0, iy2 - iy1)
        min_sep = iw * self.config.min_repeat_sep_ratio
        last_pt = self._last_points.get(button_key)

        chosen = ((ix1 + ix2) * 0.5, (iy1 + iy2) * 0.5)
        best_dist = -1.0

        for _ in range(8):
            # 60% broad uniform across safe zone + 40% wide Beta(1.35, 1.35)
            if random.random() < 0.60:
                rx = random.uniform(0.0, 1.0)
                ry = random.uniform(0.0, 1.0)
            else:
                rx = random.betavariate(1.35, 1.35)
                ry = random.betavariate(1.35, 1.35)

            px = ix1 + rx * iw
            py = iy1 + ry * ih

            if last_pt is None:
                chosen = (px, py)
                break

            dist = math.hypot(px - last_pt[0], py - last_pt[1])
            if dist >= min_sep:
                chosen = (px, py)
                break
            if dist > best_dist:
                best_dist = dist
                chosen = (px, py)

        self._last_points[button_key] = chosen
        return chosen

    def move_to(
        self,
        tx: float,
        ty: float,
        duration: Optional[float] = None,
        dragging: bool = False,
    ) -> bool:
        """
        Move mouse smoothly along a randomized cubic Bézier curve with human easing.
        When dragging=True, posts native macOS kCGEventLeftMouseDragged events so iPadOS/macOS
        scroll gestures in Epic Seven register smoothly.
        """
        if self.stop_event.is_set():
            return False

        sx, sy = pyautogui.position()
        dist = math.hypot(tx - sx, ty - sy)
        if dist < 2.0:
            return True

        mult = self.preset["move_mult"]
        if duration is None:
            # Fitts's-law-inspired duration: faster for short moves, natural arc for longer ones
            base = (0.10 + 0.00024 * dist) * mult
            duration = random.uniform(base * 0.80, base * 1.28)
            duration = max(0.08, min(0.45 * mult, duration))

        # Perpendicular vector for organic curve bow
        dx = tx - sx
        dy = ty - sy
        nx = -dy / dist
        ny = dx / dist

        bow_limit = min(20.0 if dragging else 55.0, dist * (0.08 if dragging else 0.20))
        bow1 = random.uniform(-bow_limit, bow_limit)
        bow2 = random.uniform(-bow_limit * 0.7, bow_limit * 0.7)

        t1 = random.uniform(0.22, 0.42)
        t2 = random.uniform(0.58, 0.80)
        c1x = sx + dx * t1 + nx * bow1
        c1y = sy + dy * t1 + ny * bow1
        c2x = sx + dx * t2 + nx * bow2
        c2y = sy + dy * t2 + ny * bow2

        steps = max(10, min(46, int(duration * 80)))
        step_sleep = duration / steps

        for i in range(1, steps + 1):
            if self.stop_event.is_set():
                return False
            u = i / float(steps)
            # Smooth ease-in-out cubic
            t = 3 * u * u - 2 * u * u * u
            omt = 1.0 - t
            px = (
                (omt ** 3) * sx
                + 3 * (omt ** 2) * t * c1x
                + 3 * omt * (t ** 2) * c2x
                + (t ** 3) * tx
            )
            py = (
                (omt ** 3) * sy
                + 3 * (omt ** 2) * t * c1y
                + 3 * omt * (t ** 2) * c2y
                + (t ** 3) * ty
            )
            # Tiny hand-tremor jitter in middle of travel (zero at endpoint)
            if 0.15 < u < 0.88:
                px += random.uniform(-0.8, 0.8)
                py += random.uniform(-0.8, 0.8)

            if dragging:
                ev = Quartz.CGEventCreateMouseEvent(
                    None,
                    Quartz.kCGEventLeftMouseDragged,
                    (px, py),
                    Quartz.kCGMouseButtonLeft,
                )
                Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
            else:
                pyautogui.moveTo(px, py, _pause=False)
            time.sleep(step_sleep * random.uniform(0.75, 1.25))

        return not self.stop_event.is_set()

    def click_box(
        self,
        box: Tuple[float, float, float, float],
        button_key: str = "generic",
        margin_x_ratio: float = 0.08,
        margin_y_ratio: float = 0.14,
        click_center: bool = False,
    ) -> Tuple[bool, Tuple[float, float]]:
        """
        Move to a target point inside box and perform a natural press-hold-release click.
        When click_center=True, clicks the exact center of box (no random spread).
        """
        if click_center:
            x1, y1, x2, y2 = box
            tx, ty = (x1 + x2) * 0.5, (y1 + y2) * 0.5
        else:
            tx, ty = self.sample_point_in_box(box, button_key, margin_x_ratio, margin_y_ratio)
        if not self.move_to(tx, ty):
            return False, (tx, ty)

        # Tiny pre-click human pause
        if not self.sleep(0.025, 0.075):
            return False, (tx, ty)

        # Natural press-and-release duration using explicit coordinates
        pyautogui.mouseDown(x=tx, y=ty, button="left", _pause=False)
        if not self.sleep(0.045, 0.100, allow_pause=False):
            pyautogui.mouseUp(x=tx, y=ty, button="left", _pause=False)
            return False, (tx, ty)
        pyautogui.mouseUp(x=tx, y=ty, button="left", _pause=False)

        # Occasional subtle post-click micro-drift (like resting finger lifting)
        if random.random() < 0.35 and not self.stop_event.is_set():
            pyautogui.moveRel(
                random.uniform(-4.0, 4.0),
                random.uniform(-3.0, 3.0),
                duration=random.uniform(0.03, 0.07),
                _pause=False,
            )

        return True, (tx, ty)

    def scroll_shop_down(
        self,
        content_screen_box: Tuple[float, float, float, float],
    ) -> bool:
        """
        Drag upward inside the safe middle item-description column (away from Buy buttons)
        using native macOS kCGEventLeftMouseDragged events + pause at top to dampen inertia.
        """
        if self.stop_event.is_set():
            return False

        x1, y1, x2, y2 = content_screen_box
        w = x2 - x1
        h = y2 - y1

        # Safe middle text column: x in [0.50, 0.68], start y in [0.68, 0.79]
        start_x = x1 + w * random.uniform(0.50, 0.67)
        start_y = y1 + h * random.uniform(0.68, 0.79)
        drag_dy = h * random.uniform(0.36, 0.45)
        end_x = start_x + w * random.uniform(-0.025, 0.025)
        end_y = max(y1 + h * 0.22, start_y - drag_dy)

        if not self.move_to(start_x, start_y):
            return False
        if not self.sleep(0.04, 0.09):
            return False

        lo_d, hi_d = self.preset["scroll_duration"]
        drag_dur = random.uniform(lo_d, hi_d)

        pyautogui.mouseDown(x=start_x, y=start_y, button="left", _pause=False)
        try:
            if not self.sleep(0.04, 0.09, allow_pause=False):
                return False
            if not self.move_to(end_x, end_y, duration=drag_dur, dragging=True):
                return False
            # Hold briefly at end of drag to cancel scroll momentum/inertia on iPadOS/macOS app
            if not self.sleep(0.08, 0.14, allow_pause=False):
                return False
        finally:
            pyautogui.mouseUp(x=end_x, y=end_y, button="left", _pause=False)

        # Wait for list to settle completely
        return self.sleep_phase("after_scroll")

    def maybe_take_human_break(self) -> bool:
        """
        Periodically insert realistic human pauses (short every ~15-28 refreshes,
        longer every ~55-90 refreshes). Returns False if stopped during break.
        """
        if not self.config.enable_human_breaks:
            return not self.stop_event.is_set()

        self._since_short_break += 1
        self._since_long_break += 1

        if self._since_long_break >= self._next_long_break:
            sec = random.uniform(*self.config.long_break_sec)
            self._since_long_break = 0
            self._since_short_break = 0
            self._next_long_break = random.randint(*self.config.long_break_range)
            self._next_short_break = random.randint(*self.config.short_break_range)
            if self.log_fn:
                self.log_fn(f"☕ Nghỉ nhịp người (dài): tạm dừng {sec:.1f}s để tránh pattern bot...")
            return self.sleep(sec, sec + 0.2)

        if self._since_short_break >= self._next_short_break:
            sec = random.uniform(*self.config.short_break_sec)
            self._since_short_break = 0
            self._next_short_break = random.randint(*self.config.short_break_range)
            if self.log_fn:
                self.log_fn(f"⏸ Nghỉ nhịp người (ngắn): tạm dừng {sec:.1f}s...")
            return self.sleep(sec, sec + 0.1)

        return not self.stop_event.is_set()
