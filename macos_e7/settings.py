"""Persistent JSON settings and portable macOS data directory helpers."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass
from typing import Any, Dict


def get_base_dir(entry_file: str) -> str:
    """Return resource base directory (PyInstaller _MEIPASS or source directory)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return str(sys._MEIPASS)
    return os.path.dirname(os.path.abspath(entry_file))


def get_data_dir(entry_file: str) -> str:
    """
    Return writable directory for settings, logs, and CSV history.
    - Frozen .app bundle -> ~/Library/Application Support/E7SecretShopRefresh
    - Running from source -> <repo>/ShopRefreshHistory
    """
    if getattr(sys, "frozen", False):
        data_dir = os.path.expanduser("~/Library/Application Support/E7SecretShopRefresh")
    else:
        data_dir = os.path.join(os.path.dirname(os.path.abspath(entry_file)), "ShopRefreshHistory")
    os.makedirs(data_dir, exist_ok=True)
    return data_dir


@dataclass
class AppSettings:
    language: str = "vi"  # "vi" | "en"
    window_query: str = "Epic Seven"
    buy_cov: bool = True
    buy_mys: bool = True
    buy_fb: bool = False
    skystone_budget: int = 300
    max_gold_millions: float = 0.0  # 0 = unlimited
    max_duration_min: int = 30      # 0 = unlimited
    target_cov: int = 0             # 0 = unlimited (bookmark count, e.g. 50)
    target_mys: int = 0             # 0 = unlimited (medal count, e.g. 250)
    keep_screen_awake: bool = True
    notify_on_finish: bool = True
    play_sound: bool = True
    debug_log: bool = False
    speed_preset: str = "balanced"  # "safe" | "balanced" | "fast"
    enable_human_breaks: bool = True
    click_spread: int = 80          # 40..90 (%)
    match_threshold: float = 0.72   # 0.55..0.92
    short_break_min: int = 15
    short_break_max: int = 28
    short_break_sec_min: float = 2.5
    short_break_sec_max: float = 6.0
    long_break_min: int = 55
    long_break_max: int = 90
    long_break_sec_min: float = 10.0
    long_break_sec_max: float = 20.0
    min_repeat_sep: int = 22        # 5..45 (%)


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def load_settings(data_dir: str) -> AppSettings:
    """Load persisted settings from JSON, falling back cleanly to defaults."""
    path = os.path.join(data_dir, "settings.json")
    cfg = AppSettings()
    if not os.path.isfile(path):
        return cfg

    try:
        with open(path, "r", encoding="utf-8") as f:
            raw: Dict[str, Any] = json.load(f)
        if not isinstance(raw, dict):
            return cfg
    except Exception:
        return cfg

    defaults = asdict(cfg)
    for key, default_val in defaults.items():
        if key not in raw:
            continue
        val = raw[key]
        try:
            if isinstance(default_val, bool):
                setattr(cfg, key, bool(val))
            elif isinstance(default_val, int):
                setattr(cfg, key, int(val))
            elif isinstance(default_val, float):
                setattr(cfg, key, float(val))
            elif isinstance(default_val, str):
                setattr(cfg, key, str(val))
        except Exception:
            pass

    # Sanitize bounds
    if cfg.language not in ("vi", "en"):
        cfg.language = "vi"
    if cfg.speed_preset not in ("safe", "balanced", "fast"):
        cfg.speed_preset = "balanced"
    cfg.skystone_budget = max(0, cfg.skystone_budget)
    cfg.max_gold_millions = max(0.0, round(cfg.max_gold_millions, 2))
    cfg.max_duration_min = max(0, cfg.max_duration_min)
    cfg.target_cov = max(0, cfg.target_cov)
    cfg.target_mys = max(0, cfg.target_mys)
    cfg.click_spread = int(_clamp(cfg.click_spread, 40, 90))
    cfg.match_threshold = round(_clamp(cfg.match_threshold, 0.55, 0.92), 2)
    cfg.short_break_min = int(_clamp(cfg.short_break_min, 5, 100))
    cfg.short_break_max = int(_clamp(cfg.short_break_max, 5, 100))
    cfg.short_break_sec_min = round(_clamp(cfg.short_break_sec_min, 0.5, 30.0), 1)
    cfg.short_break_sec_max = round(_clamp(cfg.short_break_sec_max, 0.5, 30.0), 1)
    cfg.long_break_min = int(_clamp(cfg.long_break_min, 20, 300))
    cfg.long_break_max = int(_clamp(cfg.long_break_max, 20, 300))
    cfg.long_break_sec_min = round(_clamp(cfg.long_break_sec_min, 2.0, 90.0), 1)
    cfg.long_break_sec_max = round(_clamp(cfg.long_break_sec_max, 2.0, 90.0), 1)
    cfg.min_repeat_sep = int(_clamp(cfg.min_repeat_sep, 5, 45))
    return cfg


def save_settings(data_dir: str, settings: AppSettings) -> None:
    """Persist settings to JSON atomically."""
    try:
        os.makedirs(data_dir, exist_ok=True)
        path = os.path.join(data_dir, "settings.json")
        tmp_path = path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(asdict(settings), f, indent=2, ensure_ascii=False)
        os.replace(tmp_path, path)
    except Exception:
        pass
