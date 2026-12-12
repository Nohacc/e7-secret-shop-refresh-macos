"""Vision engine: multi-scale template matching, 3-state screen detection, 1/1 vs 0/1 Buy verification, and debug preview."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np

# Normalized fallback bounding boxes (in content coordinates [0..1]) calibrated from macOS Epic Seven screenshots
FALLBACK_REFRESH_BOX = (0.0525, 0.8479, 0.2875, 0.9314)
FALLBACK_LOBBY_SHOP_BOX = (0.008, 0.422, 0.085, 0.514)
FALLBACK_WAKE_BOX = (0.38, 0.36, 0.62, 0.62)
# Modal Confirm button fallback boxes (calibrated from real macOS Epic Seven modal screenshots)
FALLBACK_CONFIRM_BUY_BOX = (0.485, 0.635, 0.665, 0.720)
FALLBACK_CONFIRM_REFRESH_BOX = (0.506, 0.602, 0.662, 0.684)

# Reference canonical width used when matching templates
REF_WIDTH = 1000


@dataclass
class ItemSpec:
    key: str
    name: str
    asset_file: str
    price: int
    qty_per_buy: int = 5
    template_bgr: Optional[np.ndarray] = None


@dataclass
class DetectedItem:
    key: str
    name: str
    price: int
    score: float
    icon_box: Tuple[int, int, int, int]       # (x1, y1, x2, y2) in content_bgr px
    buy_box: Tuple[int, int, int, int]        # (x1, y1, x2, y2) in content_bgr px
    is_buyable: bool                          # True = 1/1 bright green, False = 0/1 already bought
    green_ratio: float


@dataclass
class ScreenAnalysis:
    state: str  # "secret_shop" | "lobby" | "idle_or_unknown"
    header_score: float = 0.0
    refresh_label_score: float = 0.0
    lobby_score: float = 0.0
    refresh_box: Optional[Tuple[int, int, int, int]] = None
    lobby_shop_box: Optional[Tuple[int, int, int, int]] = None
    items: List[DetectedItem] = field(default_factory=list)


class VisionEngine:
    """Resolution-independent OpenCV detector for Epic Seven on macOS."""

    def __init__(self, base_dir: str) -> None:
        self.base_dir = base_dir
        self.assets_dir = os.path.join(base_dir, "assets")
        self.mac_assets_dir = os.path.join(base_dir, "mac_assets")

        self.item_specs: Dict[str, ItemSpec] = {
            "cov": ItemSpec("cov", "Covenant Bookmark", "cov.png", 184000, qty_per_buy=5),
            "mys": ItemSpec("mys", "Mystic Medal", "mys.png", 280000, qty_per_buy=50),
            "fb": ItemSpec("fb", "Friendship Bookmark", "fb.png", 18000, qty_per_buy=50),
        }
        # Canonical scale at ref_W=1000 is ~1.10 (65px asset -> ~71.5px icon in 1000px width)
        self._scales: Tuple[float, ...] = (0.94, 1.00, 1.06, 1.10, 1.15, 1.22, 1.28)
        self._scaled_templates: Dict[Tuple[str, float], np.ndarray] = {}
        self._preferred_scale_by_res: Dict[Tuple[int, int], float] = {}

        for spec in self.item_specs.values():
            path = os.path.join(self.assets_dir, spec.asset_file)
            img = cv2.imread(path, cv2.IMREAD_COLOR)
            if img is None:
                raise FileNotFoundError(f"Thiếu file ảnh mẫu: {path}")
            # Trim 3px outer border and 5px bottom digit edge ('50'/'5') for cleaner cross-resolution matching
            if img.shape[0] > 20 and img.shape[1] > 20:
                img = img[3:-5, 3:-3].copy()
            spec.template_bgr = img
            th0, tw0 = img.shape[:2]
            for s in self._scales:
                tw = max(8, int(round(tw0 * s)))
                th = max(8, int(round(th0 * s)))
                self._scaled_templates[(spec.key, s)] = cv2.resize(
                    img,
                    (tw, th),
                    interpolation=cv2.INTER_AREA if s < 1.0 else cv2.INTER_CUBIC,
                )

        self.tpl_header = self._load_optional(os.path.join(self.mac_assets_dir, "secret_shop_header.png"))
        self.tpl_refresh = self._load_optional(os.path.join(self.mac_assets_dir, "refresh_label.png"))
        self.tpl_lobby_ss = self._load_optional(os.path.join(self.mac_assets_dir, "lobby_secret_shop.png"))
        self.tpl_confirm_btn = self._load_optional(os.path.join(self.mac_assets_dir, "confirm_btn.png"))

        # Precompute white-text mask of lobby_secret_shop for background-independent Lobby matching
        self.tpl_lobby_mask = None
        if self.tpl_lobby_ss is not None:
            gray = cv2.cvtColor(self.tpl_lobby_ss, cv2.COLOR_BGR2GRAY)
            _, self.tpl_lobby_mask = cv2.threshold(gray, 185, 255, cv2.THRESH_BINARY)

    @staticmethod
    def _load_optional(path: str) -> Optional[np.ndarray]:
        if os.path.isfile(path):
            return cv2.imread(path, cv2.IMREAD_COLOR)
        return None

    @staticmethod
    def _to_ref(content_bgr: np.ndarray) -> Tuple[np.ndarray, float]:
        h, w = content_bgr.shape[:2]
        scale = REF_WIDTH / float(w)
        ref_h = max(1, int(round(h * scale)))
        interp = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_CUBIC
        ref_img = cv2.resize(content_bgr, (REF_WIDTH, ref_h), interpolation=interp)
        return ref_img, scale

    @staticmethod
    def _norm_box_to_px(
        norm_box: Tuple[float, float, float, float], w: int, h: int
    ) -> Tuple[int, int, int, int]:
        return (
            int(round(norm_box[0] * w)),
            int(round(norm_box[1] * h)),
            int(round(norm_box[2] * w)),
            int(round(norm_box[3] * h)),
        )

    def _find_hsv_contours(
        self,
        bgr: np.ndarray,
        roi_norm: Tuple[float, float, float, float],
        hsv_lo: Tuple[int, int, int],
        hsv_hi: Tuple[int, int, int],
        min_w_ratio: float,
        min_h_ratio: float,
    ) -> List[Tuple[int, int, int, int]]:
        """Find colored Epic Seven UI buttons inside a normalized ROI."""
        h, w = bgr.shape[:2]
        rx1, ry1, rx2, ry2 = self._norm_box_to_px(roi_norm, w, h)
        rx1, ry1 = max(0, rx1), max(0, ry1)
        rx2, ry2 = min(w, rx2), min(h, ry2)
        if rx2 <= rx1 or ry2 <= ry1:
            return []

        roi = bgr[ry1:ry2, rx1:rx2]
        hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
        mask = cv2.inRange(hsv, hsv_lo, hsv_hi)
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5))
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)

        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        boxes: List[Tuple[int, int, int, int]] = []
        min_w = w * min_w_ratio
        min_h = h * min_h_ratio
        for cnt in contours:
            bx, by, bw, bh = cv2.boundingRect(cnt)
            if bw >= min_w and bh >= min_h:
                boxes.append((rx1 + bx, ry1 + by, rx1 + bx + bw, ry1 + by + bh))
        boxes.sort(key=lambda b: (b[2] - b[0]) * (b[3] - b[1]), reverse=True)
        return boxes

    def _find_green_contours(
        self,
        bgr: np.ndarray,
        roi_norm: Tuple[float, float, float, float],
        min_w_ratio: float,
        min_h_ratio: float,
    ) -> List[Tuple[int, int, int, int]]:
        return self._find_hsv_contours(
            bgr,
            roi_norm=roi_norm,
            hsv_lo=(32, 35, 50),
            hsv_hi=(88, 255, 255),
            min_w_ratio=min_w_ratio,
            min_h_ratio=min_h_ratio,
        )

    def find_refresh_button(self, content_bgr: np.ndarray) -> Optional[Tuple[int, int, int, int]]:
        """Locate the green Refresh button at bottom-left of Secret Shop."""
        boxes = self._find_green_contours(
            content_bgr,
            roi_norm=(0.02, 0.78, 0.36, 0.98),
            min_w_ratio=0.14,
            min_h_ratio=0.045,
        )
        return boxes[0] if boxes else None

    def is_screen_dimmed(self, content_bgr: np.ndarray) -> bool:
        """
        Check if a confirmation modal overlay is dimming the Secret Shop header.
        Normal white '< Secret Shop' header has 98th percentile brightness ~220-250;
        behind a modal it drops below ~115.
        """
        h, w = content_bgr.shape[:2]
        hdr = content_bgr[int(h * 0.03) : int(h * 0.11), int(w * 0.015) : int(w * 0.18)]
        if hdr.size == 0:
            return False
        gray = cv2.cvtColor(hdr, cv2.COLOR_BGR2GRAY)
        p98 = float(np.percentile(gray, 98))
        return p98 < 135.0

    def find_confirm_button(
        self,
        content_bgr: np.ndarray,
        kind: str = "refresh",
    ) -> Optional[Tuple[int, int, int, int]]:
        """
        Dynamically locate the Confirm button inside the centered modal dialog:
        1) Exact template match against mac_assets/confirm_btn.png (Blue 'Confirm' button in Refresh modal).
        2) Green button contour (used in Buy modal with gold cost).
        3) Blue button contour fallback in modal region.
        """
        # 1. Template match for the blue 'Confirm' button (especially Refresh modal)
        if self.tpl_confirm_btn is not None:
            ref_img, scale = self._to_ref(content_bgr)
            rh, rw = ref_img.shape[:2]
            rx1, rx2 = int(rw * 0.44), int(rw * 0.74)
            ry1, ry2 = int(rh * 0.54), int(rh * 0.78)
            roi = ref_img[ry1:ry2, rx1:rx2]
            th, tw = self.tpl_confirm_btn.shape[:2]
            if roi.shape[0] >= th and roi.shape[1] >= tw:
                res = cv2.matchTemplate(roi, self.tpl_confirm_btn, cv2.TM_CCOEFF_NORMED)
                _, score, _, loc = cv2.minMaxLoc(res)
                if score >= 0.72:
                    bx1 = int(round((rx1 + loc[0]) / scale))
                    by1 = int(round((ry1 + loc[1]) / scale))
                    bx2 = int(round((rx1 + loc[0] + tw) / scale))
                    by2 = int(round((ry1 + loc[1] + th) / scale))
                    return (bx1, by1, bx2, by2)

        # 2. Green Confirm/Buy button contour (Buy confirmation popup)
        green_boxes = self._find_green_contours(
            content_bgr,
            roi_norm=(0.44, 0.54, 0.76, 0.80),
            min_w_ratio=0.09,
            min_h_ratio=0.04,
        )
        if green_boxes:
            return green_boxes[0]

        # 3. Blue Confirm button contour (Refresh confirmation popup fallback)
        if self.is_screen_dimmed(content_bgr):
            blue_boxes = self._find_hsv_contours(
                content_bgr,
                roi_norm=(0.48, 0.56, 0.72, 0.75),
                hsv_lo=(92, 38, 60),
                hsv_hi=(132, 255, 255),
                min_w_ratio=0.10,
                min_h_ratio=0.045,
            )
            if blue_boxes:
                return blue_boxes[0]

        return None

    def get_fallback_box(self, content_bgr: np.ndarray, kind: str) -> Tuple[int, int, int, int]:
        h, w = content_bgr.shape[:2]
        mapping = {
            "refresh": FALLBACK_REFRESH_BOX,
            "lobby_shop": FALLBACK_LOBBY_SHOP_BOX,
            "wake": FALLBACK_WAKE_BOX,
            "confirm_buy": FALLBACK_CONFIRM_BUY_BOX,
            "confirm_refresh": FALLBACK_CONFIRM_REFRESH_BOX,
        }
        return self._norm_box_to_px(mapping[kind], w, h)

    def detect_screen_state(self, content_bgr: np.ndarray) -> ScreenAnalysis:
        """Classify current screen: secret_shop, lobby, or idle_or_unknown."""
        h, w = content_bgr.shape[:2]
        ref_img, scale = self._to_ref(content_bgr)
        ref_h, ref_w = ref_img.shape[:2]

        header_score = 0.0
        if self.tpl_header is not None:
            roi = ref_img[0 : int(ref_h * 0.18), 0 : int(ref_w * 0.30)]
            if roi.shape[0] >= self.tpl_header.shape[0] and roi.shape[1] >= self.tpl_header.shape[1]:
                res = cv2.matchTemplate(roi, self.tpl_header, cv2.TM_CCOEFF_NORMED)
                _, header_score, _, _ = cv2.minMaxLoc(res)

        refresh_label_score = 0.0
        if self.tpl_refresh is not None:
            roi_y1 = int(ref_h * 0.76)
            roi = ref_img[roi_y1:ref_h, 0 : int(ref_w * 0.38)]
            if roi.shape[0] >= self.tpl_refresh.shape[0] and roi.shape[1] >= self.tpl_refresh.shape[1]:
                res = cv2.matchTemplate(roi, self.tpl_refresh, cv2.TM_CCOEFF_NORMED)
                _, refresh_label_score, _, _ = cv2.minMaxLoc(res)

        refresh_box = self.find_refresh_button(content_bgr)

        # Lobby Secret Shop icon check (left sidebar x in [0..0.18], y in [0.28..0.68])
        lobby_score = 0.0
        lobby_box: Optional[Tuple[int, int, int, int]] = None
        if self.tpl_lobby_ss is not None:
            ly1, ly2 = int(ref_h * 0.28), int(ref_h * 0.68)
            lx1, lx2 = 0, int(ref_w * 0.18)
            roi = ref_img[ly1:ly2, lx1:lx2]
            th, tw = self.tpl_lobby_ss.shape[:2]
            if roi.shape[0] >= th and roi.shape[1] >= tw:
                res_bgr = cv2.matchTemplate(roi, self.tpl_lobby_ss, cv2.TM_CCOEFF_NORMED)
                _, sc_bgr, _, loc_bgr = cv2.minMaxLoc(res_bgr)

                # Background-independent bright-text mask match
                sc_mask = 0.0
                loc_mask = loc_bgr
                if self.tpl_lobby_mask is not None:
                    roi_gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
                    _, roi_mask = cv2.threshold(roi_gray, 185, 255, cv2.THRESH_BINARY)
                    res_m = cv2.matchTemplate(roi_mask, self.tpl_lobby_mask, cv2.TM_CCOEFF_NORMED)
                    _, sc_mask, _, loc_mask = cv2.minMaxLoc(res_m)

                if sc_bgr >= sc_mask:
                    lobby_score = float(sc_bgr)
                    best_loc = loc_bgr
                else:
                    lobby_score = float(sc_mask)
                    best_loc = loc_mask

                if lobby_score >= 0.56:
                    bx1 = int(round((lx1 + best_loc[0]) / scale))
                    by1 = int(round((ly1 + best_loc[1]) / scale))
                    bx2 = int(round((lx1 + best_loc[0] + tw) / scale))
                    by2 = int(round((ly1 + best_loc[1] + th) / scale))
                    lobby_box = (bx1, by1, bx2, by2)

        # Decide state (if dimmed by a modal overlay, do not treat as unobstructed secret_shop)
        if not self.is_screen_dimmed(content_bgr) and (
            header_score >= 0.62 or (refresh_label_score >= 0.65 and refresh_box is not None)
        ):
            state = "secret_shop"
            if refresh_box is None:
                refresh_box = self.get_fallback_box(content_bgr, "refresh")
        elif lobby_score >= 0.58:
            state = "lobby"
        else:
            state = "idle_or_unknown"

        return ScreenAnalysis(
            state=state,
            header_score=float(header_score),
            refresh_label_score=float(refresh_label_score),
            lobby_score=float(lobby_score),
            refresh_box=refresh_box,
            lobby_shop_box=lobby_box,
        )

    def _inspect_row_buy_button(
        self,
        content_bgr: np.ndarray,
        icon_box: Tuple[int, int, int, int],
    ) -> Tuple[Tuple[int, int, int, int], bool, float]:
        """
        Given an item's icon_box (x1, y1, x2, y2), locate its Buy button on the right side
        and determine whether it is buyable (1/1 bright green) or already bought (0/1 dark gray).
        """
        h, w = content_bgr.shape[:2]
        _, iy1, _, iy2 = icon_box

        # Calibrated band for the row's Buy button:
        # In 2000x1210 content, row icon top -> Buy button sits ~0.05..0.13*H below icon top
        band_x1 = int(round(w * 0.815))
        band_x2 = int(round(w * 0.985))
        band_y1 = max(0, int(round(iy1 + h * 0.025)))
        band_y2 = min(h, int(round(iy1 + h * 0.155)))

        fallback_box = (
            int(round(w * 0.830)),
            max(0, int(round(iy1 + h * 0.055))),
            int(round(w * 0.972)),
            min(h, int(round(iy1 + h * 0.128))),
        )

        if band_y2 <= band_y1 + 8 or band_x2 <= band_x1 + 20:
            return fallback_box, False, 0.0

        roi_bgr = content_bgr[band_y1:band_y2, band_x1:band_x2]
        roi_hsv = cv2.cvtColor(roi_bgr, cv2.COLOR_BGR2HSV)
        # Generous green HSV range so macOS Display P3 / True Tone / Night Shift never rejects a real 1/1 Buy button
        green_mask = cv2.inRange(roi_hsv, (32, 35, 50), (88, 255, 255))
        green_ratio = float(green_mask.mean() / 255.0)

        if green_ratio >= 0.04:
            kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5))
            closed = cv2.morphologyEx(green_mask, cv2.MORPH_CLOSE, kernel)
            contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            best = None
            best_area = 0
            for cnt in contours:
                bx, by, bw, bh = cv2.boundingRect(cnt)
                if bw >= w * 0.075 and bh >= h * 0.028 and bw * bh > best_area:
                    sub = roi_bgr[by : by + bh, bx : bx + bw]
                    g_minus_r = float(sub[:, :, 1].mean() - sub[:, :, 2].mean())
                    if g_minus_r >= 5.5:
                        best_area = bw * bh
                        best = (band_x1 + bx, band_y1 + by, band_x1 + bx + bw, band_y1 + by + bh)
            if best is not None:
                return best, True, green_ratio
            # Fallback if green_ratio is clearly bright even without clean single contour
            if green_ratio >= 0.08:
                return fallback_box, True, green_ratio

        return fallback_box, False, green_ratio

    def find_items(
        self,
        content_bgr: np.ndarray,
        enabled_keys: List[str],
        threshold: float = 0.72,
    ) -> List[DetectedItem]:
        """
        Multi-scale detect ALL matching enabled items inside the shop item-icon column,
        with NMS (so 2 items of the same type are both found!) and 1/1 vs 0/1 Buy check.
        """
        h, w = content_bgr.shape[:2]
        ref_img, scale = self._to_ref(content_bgr)
        ref_h, ref_w = ref_img.shape[:2]

        # Restrict search to the item icon column (x in [0.39..0.56], y in [0.12..0.98])
        col_x1 = int(ref_w * 0.39)
        col_x2 = int(ref_w * 0.56)
        col_y1 = int(ref_h * 0.12)
        col_y2 = int(ref_h * 0.98)
        search_roi = ref_img[col_y1:col_y2, col_x1:col_x2]

        # Choose adaptive 3-scale neighborhood once this window resolution's scale is locked in
        res_key = (w, h)
        pref_scale = self._preferred_scale_by_res.get(res_key)
        if pref_scale is not None and pref_scale in self._scales:
            idx = self._scales.index(pref_scale)
            lo = max(0, idx - 1)
            hi = min(len(self._scales), idx + 2)
            scales = self._scales[lo:hi]
        else:
            scales = self._scales

        detected: List[DetectedItem] = []
        best_overall_score = 0.0
        best_overall_scale: Optional[float] = None

        for key in enabled_keys:
            spec = self.item_specs.get(key)
            if spec is None or spec.template_bgr is None:
                continue

            raw_candidates: List[Tuple[float, int, int, int, int, float]] = []

            for s in scales:
                tpl = self._scaled_templates.get((key, s))
                if tpl is None:
                    continue
                th, tw = tpl.shape[:2]
                if th >= search_roi.shape[0] or tw >= search_roi.shape[1]:
                    continue
                res = cv2.matchTemplate(search_roi, tpl, cv2.TM_CCOEFF_NORMED)
                ys, xs = np.where(res >= threshold)
                if ys.size == 0:
                    continue
                for py, px in zip(ys, xs):
                    sc = float(res[py, px])
                    raw_candidates.append(
                        (sc, col_x1 + int(px), col_y1 + int(py), tw, th, s)
                    )
                    if sc > best_overall_score:
                        best_overall_score = sc
                        best_overall_scale = s

            if not raw_candidates:
                continue

            # Non-Maximum Suppression by Y-distance (shop rows are ~18.5% of H apart)
            raw_candidates.sort(key=lambda item: item[0], reverse=True)
            kept: List[Tuple[float, int, int, int, int, float]] = []
            min_y_sep = ref_h * 0.10

            for cand in raw_candidates:
                cy = cand[2] + cand[4] * 0.5
                if any(abs(cy - (k[2] + k[4] * 0.5)) < min_y_sep for k in kept):
                    continue
                kept.append(cand)

            # Convert back to full content_bgr coordinates and inspect Buy button state
            for score, rx, ry, rtw, rth, _matched_s in kept:
                ix1 = int(round(rx / scale))
                iy1 = int(round(ry / scale))
                ix2 = int(round((rx + rtw) / scale))
                iy2 = int(round((ry + rth) / scale))
                icon_box = (ix1, iy1, ix2, iy2)
                buy_box, is_buyable, green_ratio = self._inspect_row_buy_button(content_bgr, icon_box)
                detected.append(
                    DetectedItem(
                        key=spec.key,
                        name=spec.name,
                        price=spec.price,
                        score=score,
                        icon_box=icon_box,
                        buy_box=buy_box,
                        is_buyable=is_buyable,
                        green_ratio=green_ratio,
                    )
                )

        if best_overall_scale is not None and best_overall_score >= 0.80:
            self._preferred_scale_by_res[res_key] = best_overall_scale

        # Sort top-to-bottom so purchasing follows natural reading order
        detected.sort(key=lambda item: item.icon_box[1])
        return detected

    def compute_shop_fingerprint(self, content_bgr: np.ndarray) -> np.ndarray:
        """Compact grayscale fingerprint of the shop items region to detect unchanged/stuck refreshes."""
        ref_img, _ = self._to_ref(content_bgr)
        rh, rw = ref_img.shape[:2]
        crop = ref_img[int(rh * 0.16) : int(rh * 0.92), int(rw * 0.38) : int(rw * 0.80)]
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        return cv2.resize(gray, (120, 180), interpolation=cv2.INTER_AREA)

    @staticmethod
    def shop_changed(fp_before: Optional[np.ndarray], fp_after: Optional[np.ndarray]) -> Tuple[bool, float]:
        if fp_before is None or fp_after is None or fp_before.shape != fp_after.shape:
            return True, 999.0
        diff = float(cv2.absdiff(fp_before, fp_after).mean())
        return diff >= 2.2, diff

    def render_debug_preview(
        self,
        content_bgr: np.ndarray,
        analysis: ScreenAnalysis,
        click_spread: float = 0.80,
    ) -> np.ndarray:
        """Draw detected state, boxes, 1/1 vs 0/1 status, and wide click zones for Dry-Run verification."""
        vis = content_bgr.copy()
        h, w = vis.shape[:2]

        def draw_safe_zone(box: Tuple[int, int, int, int], color: Tuple[int, int, int], label: str) -> None:
            x1, y1, x2, y2 = box
            cv2.rectangle(vis, (x1, y1), (x2, y2), color, 3)
            bw, bh = x2 - x1, y2 - y1
            sx1 = int(x1 + bw * 0.08)
            sx2 = int(x2 - bw * 0.08)
            sy1 = int(y1 + bh * 0.14)
            sy2 = int(y2 - bh * 0.14)
            cx, cy = (sx1 + sx2) * 0.5, (sy1 + sy2) * 0.5
            hw = (sx2 - sx1) * click_spread * 0.5
            hh = (sy2 - sy1) * click_spread * 0.5
            cv2.rectangle(
                vis,
                (int(cx - hw), int(cy - hh)),
                (int(cx + hw), int(cy + hh)),
                (0, 255, 255),
                2,
            )
            cv2.putText(
                vis,
                label,
                (x1, max(24, y1 - 10)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.75,
                color,
                2,
                cv2.LINE_AA,
            )

        # Banner at top
        state_text = (
            f"State: {analysis.state.upper()} | "
            f"hdr={analysis.header_score:.2f} ref={analysis.refresh_label_score:.2f} lob={analysis.lobby_score:.2f}"
        )
        cv2.rectangle(vis, (12, 12), (min(w - 12, 1020), 56), (20, 20, 20), -1)
        cv2.putText(vis, state_text, (24, 42), cv2.FONT_HERSHEY_SIMPLEX, 0.85, (80, 255, 160), 2, cv2.LINE_AA)

        if analysis.refresh_box is not None:
            draw_safe_zone(analysis.refresh_box, (0, 220, 0), f"Refresh (random zone {int(click_spread*100)}%)")

        if analysis.lobby_shop_box is not None:
            lx1, ly1, lx2, ly2 = analysis.lobby_shop_box
            lcx, lcy = (lx1 + lx2) // 2, (ly1 + ly2) // 2
            cv2.rectangle(vis, (lx1, ly1), (lx2, ly2), (255, 200, 0), 3)
            cv2.drawMarker(vis, (lcx, lcy), (0, 255, 255), cv2.MARKER_CROSS, 20, 2)
            cv2.putText(
                vis,
                "Lobby Secret Shop (exact center)",
                (lx1, max(24, ly1 - 10)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.75,
                (255, 200, 0),
                2,
                cv2.LINE_AA,
            )

        # Draw safe scroll zone when in secret shop
        if analysis.state == "secret_shop":
            sc_x1, sc_y1 = int(w * 0.50), int(h * 0.30)
            sc_x2, sc_y2 = int(w * 0.67), int(h * 0.79)
            cv2.rectangle(vis, (sc_x1, sc_y1), (sc_x2, sc_y2), (255, 180, 50), 2)
            cv2.putText(
                vis,
                "Safe Scroll Zone",
                (sc_x1 + 6, sc_y1 + 26),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.7,
                (255, 180, 50),
                2,
                cv2.LINE_AA,
            )

        for item in analysis.items:
            ix1, iy1, ix2, iy2 = item.icon_box
            color = (0, 255, 0) if item.is_buyable else (140, 140, 140)
            status = "1/1 BUY" if item.is_buyable else "0/1 BOUGHT (SKIP)"
            cv2.rectangle(vis, (ix1, iy1), (ix2, iy2), color, 3)
            cv2.putText(
                vis,
                f"{item.name} ({item.score:.2f})",
                (ix1, max(24, iy1 - 10)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.7,
                color,
                2,
                cv2.LINE_AA,
            )
            draw_safe_zone(item.buy_box, color, f"{status} g={item.green_ratio:.2f}")

        return vis
