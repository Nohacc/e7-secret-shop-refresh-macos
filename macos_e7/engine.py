"""Main macOS auto-refresh engine: 3-state startup, Pause/Resume, Safety Guard, Anti-Ban loop, Live Stats, CSV history."""

from __future__ import annotations

import csv
import os
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Dict, List, Optional

import pyautogui
import Quartz

from .humanizer import HumanizeConfig, Humanizer
from .vision import DetectedItem, ScreenAnalysis, VisionEngine
from .window_manager import (
    CaffeinateGuard,
    CaptureFrame,
    WindowInfo,
    activate_window,
    capture_window,
    check_macos_permissions,
    check_screen_recording_permission,
    find_window_by_label_or_owner,
    send_macos_notification,
)


@dataclass
class RunConfig:
    window_query: str = "Epic Seven"
    enabled_items: List[str] = field(default_factory=lambda: ["cov", "mys"])
    skystone_budget: int = 300         # 0 = unlimited
    max_gold_budget: int = 0           # 0 = unlimited (Gold)
    max_duration_min: int = 30         # 0 = unlimited
    target_cov: int = 0                # 0 = unlimited (bookmarks, e.g. 50)
    target_mys: int = 0                # 0 = unlimited (medals, e.g. 250)
    match_threshold: float = 0.72
    keep_screen_awake: bool = True
    notify_on_finish: bool = True
    play_sound: bool = True
    debug_log: bool = False
    language: str = "vi"
    humanize: HumanizeConfig = field(default_factory=HumanizeConfig)


@dataclass
class SessionStats:
    start_time: datetime = field(default_factory=datetime.now)
    refresh_count: int = 0
    item_counts: Dict[str, int] = field(default_factory=lambda: {"cov": 0, "mys": 0, "fb": 0})
    gold_spent: int = 0
    status: str = "Sẵn sàng"
    paused_total_sec: float = 0.0
    _paused_since: Optional[float] = None

    @property
    def skystone_spent(self) -> int:
        return self.refresh_count * 3

    @property
    def elapsed_seconds(self) -> int:
        raw = (datetime.now() - self.start_time).total_seconds()
        paused = self.paused_total_sec
        if self._paused_since is not None:
            paused += max(0.0, time.monotonic() - self._paused_since)
        return max(0, int(raw - paused))

    def mark_paused(self) -> None:
        if self._paused_since is None:
            self._paused_since = time.monotonic()

    def mark_resumed(self) -> None:
        if self._paused_since is not None:
            self.paused_total_sec += max(0.0, time.monotonic() - self._paused_since)
            self._paused_since = None

    def avg_ss_per(self, key: str) -> Optional[float]:
        cnt = self.item_counts.get(key, 0)
        if cnt <= 0:
            return None
        return self.skystone_spent / float(cnt)


class ShopRefreshEngine:
    """Thread-safe controller for Epic Seven Secret Shop Refresh on macOS."""

    def __init__(
        self,
        base_dir: str,
        history_dir: Optional[str] = None,
        on_log: Optional[Callable[[str], None]] = None,
        on_stats: Optional[Callable[[SessionStats], None]] = None,
        on_finish: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.base_dir = base_dir
        self.history_dir = history_dir or os.path.join(base_dir, "ShopRefreshHistory")
        self.vision = VisionEngine(base_dir)
        self.on_log = on_log
        self.on_stats = on_stats
        self.on_finish = on_finish

        self.stop_event = threading.Event()
        self.pause_event = threading.Event()
        self._manual_stop = False
        self._thread: Optional[threading.Thread] = None
        self._esc_thread: Optional[threading.Thread] = None
        self._esc_stop = threading.Event()
        self._caffeinate = CaffeinateGuard()
        self.stats = SessionStats()

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def is_paused(self) -> bool:
        return self.is_running and self.pause_event.is_set()

    def _log(self, msg: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        line = f"[{ts}] {msg}"
        try:
            os.makedirs(self.history_dir, exist_ok=True)
            with open(os.path.join(self.history_dir, "last_run.log"), "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass
        if self.on_log:
            self.on_log(line)
        else:
            print(line)

    def _emit_stats(self, status: Optional[str] = None) -> None:
        if status is not None:
            self.stats.status = status
        if self.on_stats:
            self.on_stats(self.stats)

    def _start_esc_listener(self) -> None:
        """
        Thread-safe macOS ESC watcher using Quartz CGEventSourceKeyState (keycode 53 = kVK_Escape).
        Avoids pynput/HIToolbox TSMGetInputSourceProperty main-thread assertion crash on macOS 15+.
        """
        self._esc_stop.clear()

        def watch_esc() -> None:
            while not self._esc_stop.is_set() and not self.stop_event.is_set():
                try:
                    if Quartz.CGEventSourceKeyState(
                        Quartz.kCGEventSourceStateCombinedSessionState, 53
                    ):
                        self._manual_stop = True
                        self._log("🛑 Nhận phím ESC — đang dừng ngay lập tức...")
                        self.pause_event.clear()
                        self.stop_event.set()
                        return
                except Exception:
                    return
                time.sleep(0.04)

        self._esc_thread = threading.Thread(target=watch_esc, daemon=True)
        self._esc_thread.start()

    def _stop_esc_listener(self) -> None:
        self._esc_stop.set()
        self._esc_thread = None

    def start(self, config: RunConfig) -> bool:
        if self.is_running:
            return False
        self.stop_event.clear()
        self.pause_event.clear()
        self._manual_stop = False
        self.stats = SessionStats()
        self._thread = threading.Thread(target=self._run_worker, args=(config,), daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._manual_stop = True
        self.pause_event.clear()
        self.stop_event.set()

    def pause(self) -> None:
        if self.is_running and not self.pause_event.is_set():
            self.pause_event.set()
            self.stats.mark_paused()
            self._emit_stats("Tạm dừng")

    def resume(self) -> None:
        if self.is_running and self.pause_event.is_set():
            self.stats.mark_resumed()
            self.pause_event.clear()
            self._emit_stats(f"Đang chạy... (Refresh #{self.stats.refresh_count})")

    def toggle_pause(self) -> bool:
        """Toggle pause state. Returns True if now paused, False if running."""
        if self.is_paused:
            self.resume()
            return False
        self.pause()
        return True

    def _wait_if_paused(self, config: RunConfig) -> bool:
        """Block cleanly while paused, then re-activate the game window on resume. Returns False if stopped."""
        if not self.pause_event.is_set():
            return not self.stop_event.is_set()
        self.stats.mark_paused()
        while self.pause_event.is_set():
            if self.stop_event.is_set():
                return False
            time.sleep(0.08)
        self.stats.mark_resumed()
        if self.stop_event.is_set():
            return False
        win = find_window_by_label_or_owner(config.window_query)
        if win is not None:
            activate_window(win)
            time.sleep(0.30)
        return not self.stop_event.is_set()

    def run_dry_preview(self, config: RunConfig) -> tuple[bool, str, Optional[str]]:
        """
        Dry-Run test: captures 1 frame from the selected window, runs state + item detection,
        and saves an annotated preview image without clicking anything.
        """
        win = find_window_by_label_or_owner(config.window_query)
        if win is None:
            return False, f"Không tìm thấy cửa sổ '{config.window_query}'. Hãy mở Epic Seven trên màn hình.", None

        activate_window(win)
        time.sleep(0.35)
        win = find_window_by_label_or_owner(config.window_query) or win

        ok, msg = check_screen_recording_permission(win)
        if not ok:
            return False, msg, None

        frame = capture_window(win)
        if frame is None:
            return False, "Không chụp được ảnh cửa sổ game.", None

        analysis = self.vision.detect_screen_state(frame.content_bgr)
        if analysis.state == "secret_shop":
            analysis.items = self.vision.find_items(
                frame.content_bgr,
                enabled_keys=config.enabled_items,
                threshold=config.match_threshold,
            )

        vis = self.vision.render_debug_preview(
            frame.content_bgr,
            analysis,
            click_spread=config.humanize.click_spread,
        )
        out_dir = self.history_dir
        os.makedirs(out_dir, exist_ok=True)
        out_path = os.path.join(out_dir, "dry_run_preview.png")
        cv2_ok = False
        try:
            import cv2
            cv2_ok = cv2.imwrite(out_path, vis)
        except Exception:
            cv2_ok = False

        summary_items = (
            ", ".join(
                f"{it.name} ({it.score:.2f}, {'1/1 BUY' if it.is_buyable else '0/1 SKIP'})"
                for it in analysis.items
            )
            if analysis.items
            else "Chưa thấy vé nào trên khung hình hiện tại"
        )
        summary = (
            f"Trạng thái: {analysis.state.upper()} | "
            f"Scale: {frame.scale_x:.2f}x | Titlebar: {frame.titlebar_px}px | "
            f"Phát hiện: {summary_items}"
        )
        return True, summary, (out_path if cv2_ok else None)

    def _capture_fresh(self, window_query: str) -> Optional[CaptureFrame]:
        win = find_window_by_label_or_owner(window_query)
        if win is None:
            return None
        return capture_window(win)

    def _ensure_in_secret_shop(self, config: RunConfig, hum: Humanizer) -> Optional[CaptureFrame]:
        """
        3-state smart startup:
        1. Already in Secret Shop -> proceed immediately.
        2. Lobby with visible HUD -> click Secret Shop icon.
        3. Lobby with hidden UI -> click safe center to wake HUD, then click Secret Shop.
        """
        frame = self._capture_fresh(config.window_query)
        if frame is None:
            self._log("❌ Không tìm thấy cửa sổ game.")
            return None

        analysis = self.vision.detect_screen_state(frame.content_bgr)
        self._log(
            f"🔍 Trạng thái ban đầu: {analysis.state} "
            f"(hdr={analysis.header_score:.2f}, ref={analysis.refresh_label_score:.2f}, lob={analysis.lobby_score:.2f})"
        )

        if analysis.state == "secret_shop":
            self._log("✅ Đang ở sẵn trong Secret Shop — bắt đầu luôn.")
            return frame

        # If idle/hidden UI, click safe middle area once to wake Lobby HUD
        if analysis.state == "idle_or_unknown":
            self._log("🌙 Màn hình đang ẩn UI (hoặc chưa nhận diện rõ) — thử đánh thức giao diện Lobby...")
            wake_box = frame.content_box_to_screen_box(
                self.vision.get_fallback_box(frame.content_bgr, "wake")
            )
            ok, _ = hum.click_box(wake_box, button_key="wake")
            if not ok or not hum.sleep(0.85, 1.35):
                return None

            frame = self._capture_fresh(config.window_query)
            if frame is None:
                return None
            analysis = self.vision.detect_screen_state(frame.content_bgr)
            self._log(
                f"🔍 Sau khi đánh thức: {analysis.state} "
                f"(hdr={analysis.header_score:.2f}, lob={analysis.lobby_score:.2f})"
            )
            if analysis.state == "secret_shop":
                return frame

        if analysis.state == "lobby":
            for attempt in range(2):
                lobby_box_px = analysis.lobby_shop_box or self.vision.get_fallback_box(
                    frame.content_bgr, "lobby_shop"
                )
                lobby_box_scr = frame.content_box_to_screen_box(lobby_box_px)
                if attempt == 0:
                    self._log("🏪 Đang ở Lobby — tự động bấm chính giữa nút Secret Shop...")
                else:
                    self._log("🔁 Vẫn đang ở Lobby — thử bấm lại chính giữa nút Secret Shop (lần 2/2)...")
                ok, _ = hum.click_box(lobby_box_scr, button_key="lobby_shop", click_center=True)
                if not ok:
                    return None

                # Wait up to ~3.5s per attempt for Secret Shop to load
                for _ in range(6):
                    if not hum.sleep(0.45, 0.65):
                        return None
                    frame = self._capture_fresh(config.window_query)
                    if frame is None:
                        return None
                    check = self.vision.detect_screen_state(frame.content_bgr)
                    if check.state == "secret_shop":
                        self._log("✅ Đã vào Secret Shop thành công!")
                        hum.sleep(0.35, 0.65)
                        return self._capture_fresh(config.window_query)
                    analysis = check

                if analysis.state != "lobby":
                    break

            self._log("❌ Đã bấm Secret Shop ở Lobby nhưng chưa thấy màn hình Secret Shop hiện ra.")
            return None

        self._log("❌ Không nhận diện được màn hình Secret Shop hoặc Lobby. Hãy mở Secret Shop rồi thử lại.")
        return None

    def _wait_for_secret_shop(
        self,
        config: RunConfig,
        hum: Humanizer,
        max_wait_sec: float = 6.0,
    ) -> tuple[Optional[CaptureFrame], bool]:
        """
        Wait patiently (up to max_wait_sec) for animations / server lag to settle back on Secret Shop.
        Returns (frame, window_missing).
        """
        deadline = time.monotonic() + max_wait_sec
        missing_streak = 0
        while time.monotonic() < deadline:
            if self.stop_event.is_set():
                return None, False
            if not self._wait_if_paused(config):
                return None, False
            fr = self._capture_fresh(config.window_query)
            if fr is None:
                missing_streak += 1
                if missing_streak >= 2:
                    return None, True
            else:
                missing_streak = 0
                st = self.vision.detect_screen_state(fr.content_bgr)
                if st.state == "secret_shop":
                    return fr, False
            if not hum.sleep(0.35, 0.55):
                return None, False
        return None, False

    def _click_confirm_modal(
        self,
        config: RunConfig,
        hum: Humanizer,
        kind: str,
        trigger_click_fn: Optional[Callable[[], bool]] = None,
    ) -> bool:
        """
        Wait for Confirm modal, detect Confirm button (Blue Confirm / Green Buy), and click it.
        If the initial click didn't register (screen still unobstructed Secret Shop), retries the
        trigger click up to 2 times. Also verifies the modal actually closes (retrying Confirm once if needed).
        """
        if not hum.sleep_phase("after_click"):
            return False

        for click_try in range(3):
            confirm_clicked = False

            for poll in range(4):
                frame = self._capture_fresh(config.window_query)
                if frame is None:
                    return False

                confirm_px = self.vision.find_confirm_button(frame.content_bgr, kind=kind)
                if confirm_px is not None:
                    scr_box = frame.content_box_to_screen_box(confirm_px)
                    ok, _ = hum.click_box(scr_box, button_key=f"confirm_{kind}")
                    if not ok:
                        return False
                    confirm_clicked = True
                    break

                # If background is visibly dimmed after 2 polls, use calibrated fallback box
                if poll >= 2 and self.vision.is_screen_dimmed(frame.content_bgr):
                    fallback_px = self.vision.get_fallback_box(frame.content_bgr, f"confirm_{kind}")
                    scr_box = frame.content_box_to_screen_box(fallback_px)
                    self._log(f"⚠️ Dùng vùng Confirm dự phòng ({kind})...")
                    ok, _ = hum.click_box(scr_box, button_key=f"confirm_{kind}")
                    if not ok:
                        return False
                    confirm_clicked = True
                    break

                if not hum.sleep(0.25, 0.40):
                    return False

            if confirm_clicked:
                # Wait briefly and verify the modal closed (retry Confirm once if lag swallowed the click)
                if not hum.sleep(0.35, 0.55):
                    return False
                post = self._capture_fresh(config.window_query)
                if post is not None:
                    still_btn = self.vision.find_confirm_button(post.content_bgr, kind=kind)
                    if still_btn is not None and self.vision.is_screen_dimmed(post.content_bgr):
                        self._log(f"🔁 Hộp thoại Confirm ({kind}) chưa đóng — bấm xác nhận lại 1 lần...")
                        scr_box = post.content_box_to_screen_box(still_btn)
                        ok, _ = hum.click_box(scr_box, button_key=f"confirm_{kind}_retry")
                        if not ok:
                            return False
                return True

            # Modal never opened: if we are still cleanly on unobstructed Secret Shop, retry click
            check_fr = self._capture_fresh(config.window_query)
            if (
                trigger_click_fn is not None
                and click_try < 2
                and check_fr is not None
                and self.vision.detect_screen_state(check_fr.content_bgr).state == "secret_shop"
            ):
                self._log(f"🔁 Click chưa mở hộp thoại ({kind}) — thử bấm lại lần {click_try + 2}/3...")
                if not trigger_click_fn():
                    return False
                if not hum.sleep_phase("after_click"):
                    return False
                continue

            return False

        return False

    def _targets_reached(self, config: RunConfig) -> Optional[str]:
        """Return completion message if all configured (> 0) item targets have been met."""
        checks = []
        parts = []
        if config.target_cov > 0:
            cov_qty = self.stats.item_counts.get("cov", 0) * 5
            checks.append(cov_qty >= config.target_cov)
            parts.append(f"Covenant {cov_qty:,}/{config.target_cov:,}")
        if config.target_mys > 0:
            mys_qty = self.stats.item_counts.get("mys", 0) * 50
            checks.append(mys_qty >= config.target_mys)
            parts.append(f"Mystic {mys_qty:,}/{config.target_mys:,}")
        if checks and all(checks):
            return f"Đã đạt mục tiêu mua: {' & '.join(parts)}!"
        return None

    def _buy_items_in_frame(
        self,
        frame: CaptureFrame,
        config: RunConfig,
        hum: Humanizer,
        phase_label: str,
    ) -> tuple[bool, Optional[str]]:
        """
        Scan current frame and purchase every buyable (1/1) enabled item.
        Returns (continue_running, stop_reason_if_any).
        """
        items = self.vision.find_items(
            frame.content_bgr,
            enabled_keys=config.enabled_items,
            threshold=config.match_threshold,
        )
        buyable = [it for it in items if it.is_buyable]
        skipped = [it for it in items if not it.is_buyable]

        if config.debug_log:
            for sk in skipped:
                self._log(f"⏭ Bỏ qua {sk.name} ({phase_label}) vì đã mua (0/1, g={sk.green_ratio:.2f}).")

        if not buyable:
            return True, None

        for idx, item in enumerate(buyable):
            if not self._wait_if_paused(config):
                return False, None

            # Check Gold budget before purchasing
            if config.max_gold_budget > 0 and (self.stats.gold_spent + item.price) > config.max_gold_budget:
                msg = (
                    f"Đã đạt giới hạn Gold ({self.stats.gold_spent:,} / {config.max_gold_budget:,} Gold) "
                    f"— dừng trước khi mua {item.name}."
                )
                self._log(f"🪙 {msg}")
                return False, msg

            # Re-capture if buying 2nd+ item in same view to keep coordinates fresh
            active_frame = frame if idx == 0 else self._capture_fresh(config.window_query)
            if active_frame is None:
                return False, "Mất cửa sổ game khi đang mua vật phẩm."

            buy_scr = active_frame.content_box_to_screen_box(item.buy_box)
            self._log(
                f"🎯 Phát hiện {item.name} ({phase_label}, score={item.score:.2f}) — đang mua..."
            )
            ok, _ = hum.click_box(buy_scr, button_key=f"buy_{item.key}")
            if not ok:
                return False, None

            def retry_buy_click(box=buy_scr, k=item.key) -> bool:
                ok_r, _ = hum.click_box(box, button_key=f"buy_{k}")
                return ok_r

            if not self._click_confirm_modal(config, hum, kind="buy", trigger_click_fn=retry_buy_click):
                msg = "Không thấy nút Confirm Buy (nghi hết Vàng hoặc popup bất thường) — dừng an toàn!"
                self._log(f"⚠️ {msg}")
                return False, msg

            if not hum.sleep_phase("after_confirm_buy"):
                return False, None

            # Wait up to 6s for purchase animation / server lag to return cleanly to Secret Shop
            post_fr, win_missing = self._wait_for_secret_shop(config, hum, max_wait_sec=6.0)
            if post_fr is None:
                if self.stop_event.is_set():
                    return False, None
                msg = (
                    "Cửa sổ game đã đóng hoặc bị thu nhỏ."
                    if win_missing
                    else "Sau khi bấm mua không quay lại Secret Shop (nghi hết Vàng / lỗi mạng) — dừng an toàn!"
                )
                self._log(f"⚠️ {msg}")
                return False, msg

            self.stats.item_counts[item.key] = self.stats.item_counts.get(item.key, 0) + 1
            self.stats.gold_spent += item.price
            self._emit_stats(f"Đã mua {item.name}!")
            self._log(
                f"✨ Đã mua {item.name}! (Tổng: Cov={self.stats.item_counts['cov']*5:,}, "
                f"Mys={self.stats.item_counts['mys']*50:,}, FB={self.stats.item_counts['fb']*50:,})"
            )

            target_msg = self._targets_reached(config)
            if target_msg is not None:
                self._log(f"🏆 {target_msg}")
                return False, target_msg

        return True, None

    def _write_csv(self) -> Optional[str]:
        if self.stats.refresh_count == 0 and sum(self.stats.item_counts.values()) == 0:
            return None
        out_dir = self.history_dir
        os.makedirs(out_dir, exist_ok=True)
        path = os.path.join(out_dir, "refresh_history_mac.csv")
        file_exists = os.path.isfile(path)
        secs = self.stats.elapsed_seconds
        h, rem = divmod(secs, 3600)
        m, s = divmod(rem, 60)
        duration = f"{h}:{m:02d}:{s:02d}"
        with open(path, "a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            if not file_exists:
                writer.writerow(
                    [
                        "StartTime",
                        "Duration",
                        "Refreshes",
                        "SkystoneSpent",
                        "GoldSpent",
                        "Covenant",
                        "Mystic",
                        "Friendship",
                    ]
                )
            writer.writerow(
                [
                    self.stats.start_time.strftime("%Y-%m-%d %H:%M:%S"),
                    duration,
                    self.stats.refresh_count,
                    self.stats.skystone_spent,
                    self.stats.gold_spent,
                    self.stats.item_counts.get("cov", 0),
                    self.stats.item_counts.get("mys", 0),
                    self.stats.item_counts.get("fb", 0),
                ]
            )
        return path

    def _run_worker(self, config: RunConfig) -> None:
        reason = "Đã dừng theo yêu cầu."
        hum = Humanizer(
            config.humanize,
            self.stop_event,
            pause_event=self.pause_event,
            log_fn=self._log,
        )

        try:
            # Start fresh session log file
            try:
                os.makedirs(self.history_dir, exist_ok=True)
                with open(os.path.join(self.history_dir, "last_run.log"), "w", encoding="utf-8") as f:
                    f.write(f"=== Session {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} ===\n")
            except Exception:
                pass

            sr_ok, ax_ok = check_macos_permissions()
            if not sr_ok or not ax_ok:
                missing = []
                if not sr_ok:
                    missing.append("Screen Recording")
                if not ax_ok:
                    missing.append("Accessibility")
                reason = f"Thiếu quyền macOS: {' & '.join(missing)}."
                self._log(f"❌ {reason}")
                return

            win = find_window_by_label_or_owner(config.window_query)
            if win is None:
                reason = f"Không tìm thấy cửa sổ '{config.window_query}'."
                self._log(f"❌ {reason}")
                return

            if config.keep_screen_awake:
                self._caffeinate.start()

            self._start_esc_listener()
            self._emit_stats("Đang kích hoạt cửa sổ...")
            activate_window(win)
            if not hum.sleep(0.45, 0.70):
                return

            win = find_window_by_label_or_owner(config.window_query) or win
            ok_perm, perm_msg = check_screen_recording_permission(win)
            if not ok_perm:
                reason = perm_msg
                self._log(f"❌ {reason}")
                return

            self._emit_stats("Đang kiểm tra màn hình...")
            frame = self._ensure_in_secret_shop(config, hum)
            if frame is None:
                reason = "Không vào được Secret Shop."
                return

            self.stats.start_time = datetime.now()
            self._emit_stats("Đang chạy...")
            unchanged_streak = 0
            last_top_fp = None

            while not self.stop_event.is_set():
                if not self._wait_if_paused(config):
                    break

                # 1. Check session time limit
                if config.max_duration_min > 0 and self.stats.elapsed_seconds >= config.max_duration_min * 60:
                    reason = f"Đạt giới hạn thời gian phiên ({config.max_duration_min} phút)."
                    self._log(f"⏱ {reason}")
                    break

                # 2. Capture & verify we are still on Secret Shop (Safety Guard)
                frame, win_missing = self._wait_for_secret_shop(config, hum, max_wait_sec=6.0)
                if frame is None:
                    if self.stop_event.is_set():
                        break
                    reason = (
                        "Cửa sổ game đã đóng hoặc bị thu nhỏ."
                        if win_missing
                        else "Safety Guard: Mất màn hình Secret Shop quá 6 giây (popup / reset ngày / rớt mạng)."
                    )
                    self._log(f"🛡️ {reason}")
                    break

                # 3. Safety Guard: check if shop list changed since previous refresh
                cur_top_fp = self.vision.compute_shop_fingerprint(frame.content_bgr)
                if last_top_fp is not None:
                    changed, diff_val = self.vision.shop_changed(last_top_fp, cur_top_fp)
                    if not changed:
                        unchanged_streak += 1
                        self._log(
                            f"⚠️ Shop không đổi sau Refresh (lần {unchanged_streak}/3, diff={diff_val:.2f})..."
                        )
                        if unchanged_streak >= 3:
                            reason = "Safety Guard: Danh sách shop không đổi 3 lần liên tiếp (hết Skystone hoặc lag mạng)."
                            self._log(f"🛡️ {reason}")
                            break
                    else:
                        unchanged_streak = 0
                last_top_fp = cur_top_fp

                # 4. Scan & buy items on TOP half
                cont, buy_reason = self._buy_items_in_frame(frame, config, hum, phase_label="Trên")
                if not cont:
                    if buy_reason:
                        reason = buy_reason
                    break

                if not self._wait_if_paused(config):
                    break

                # 5. Humanized scroll down inside safe middle column
                content_scr_box = frame.content_box_to_screen_box(
                    (0, 0, frame.content_w, frame.content_h)
                )
                if not hum.scroll_shop_down(content_scr_box):
                    break

                # 6. Capture & scan BOTTOM half
                bot_frame = self._capture_fresh(config.window_query)
                if bot_frame is None:
                    reason = "Mất cửa sổ game sau khi cuộn."
                    break
                cont, buy_reason = self._buy_items_in_frame(bot_frame, config, hum, phase_label="Dưới")
                if not cont:
                    if buy_reason:
                        reason = buy_reason
                    break

                if not self._wait_if_paused(config):
                    break

                # 7. Check Skystone budget BEFORE clicking Refresh
                if config.skystone_budget > 0 and (self.stats.skystone_spent + 3) > config.skystone_budget:
                    reason = f"Đã đạt ngân sách Skystone ({self.stats.skystone_spent:,}/{config.skystone_budget:,} SS)."
                    self._log(f"💎 {reason}")
                    break

                # 8. Click Refresh button (wait briefly if fade-out animation still finishing)
                ref_frame = None
                ref_box_px = None
                for _ in range(4):
                    ref_frame = self._capture_fresh(config.window_query)
                    if ref_frame is not None:
                        ref_box_px = self.vision.find_refresh_button(ref_frame.content_bgr)
                        if ref_box_px is not None:
                            break
                    if not hum.sleep(0.35, 0.50):
                        break

                if ref_frame is None or ref_box_px is None:
                    if self.stop_event.is_set():
                        break
                    reason = "Safety Guard: Không thấy nút Refresh (có thể bị popup che)."
                    self._log(f"🛡️ {reason}")
                    break

                ref_box_scr = ref_frame.content_box_to_screen_box(ref_box_px)
                ok, _ = hum.click_box(ref_box_scr, button_key="refresh")
                if not ok:
                    break

                def retry_refresh_click(box=ref_box_scr) -> bool:
                    ok_r, _ = hum.click_box(box, button_key="refresh")
                    return ok_r

                # 9. Click Confirm Refresh (with auto-retry if click swallowed by lag)
                if not self._click_confirm_modal(
                    config, hum, kind="refresh", trigger_click_fn=retry_refresh_click
                ):
                    if not self.stop_event.is_set():
                        reason = "Safety Guard: Không thấy nút Confirm Refresh (nghi hết Skystone hoặc lag)."
                        self._log(f"🛡️ {reason}")
                    break

                self.stats.refresh_count += 1
                self._emit_stats(f"Đang chạy... (Refresh #{self.stats.refresh_count})")

                # 10. Wait for new items slide-in animation
                if not hum.sleep_phase("after_confirm_refresh"):
                    break

                # 11. Periodic human break (anti-ban)
                if not hum.maybe_take_human_break():
                    break

        except pyautogui.FailSafeException:
            self._manual_stop = True
            reason = "🛑 Đã kích hoạt Fail-Safe (chuột ở góc trên-trái màn hình)!"
            self._log(reason)
        except Exception as exc:
            reason = f"Lỗi không mong muốn: {exc}"
            self._log(f"❌ {reason}")
        finally:
            self.pause_event.clear()
            self.stats.mark_resumed()
            self._stop_esc_listener()
            self._caffeinate.stop()
            csv_path = self._write_csv()
            if csv_path:
                self._log(f"💾 Đã lưu lịch sử vào: {csv_path}")
            if config.notify_on_finish and not self._manual_stop:
                cov_q = self.stats.item_counts.get("cov", 0) * 5
                mys_q = self.stats.item_counts.get("mys", 0) * 50
                summary = f"SS: {self.stats.skystone_spent:,} • Cov: {cov_q} • Mys: {mys_q}"
                send_macos_notification(
                    title="E7 Secret Shop Refresh",
                    subtitle=summary,
                    message=reason,
                    sound=config.play_sound,
                )
            self._emit_stats("Đã dừng")
            if self.on_finish:
                self.on_finish(reason)
