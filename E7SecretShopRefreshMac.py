#!/usr/bin/env python3
"""Epic Seven Secret Shop Refresh — macOS Native Edition (PySide6 Glass/Dark UI)."""

from __future__ import annotations

import csv
import os
import subprocess
import sys
import threading
from typing import List, Optional

import ApplicationServices
import Quartz
from PySide6.QtCore import (
    Property,
    QEasingCurve,
    QLocale,
    QPropertyAnimation,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPainter, QPainterPath, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QButtonGroup,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from macos_e7.engine import RunConfig, SessionStats, ShopRefreshEngine
from macos_e7.humanizer import HumanizeConfig
from macos_e7.i18n import STRINGS, t
from macos_e7.settings import AppSettings, get_base_dir, get_data_dir, load_settings, save_settings
from macos_e7.window_manager import WindowInfo, check_macos_permissions, list_macos_windows

BASE_DIR = get_base_dir(__file__)
DATA_DIR = get_data_dir(__file__)
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)


# ---------------------------------------------------------------------------
# Custom macOS-styled Widgets
# ---------------------------------------------------------------------------

class ToggleSwitch(QAbstractButton):
    """Smooth macOS-style sliding toggle switch."""

    def __init__(self, checked: bool = False, accent: str = "#38BDF8", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(40, 22)
        self._accent = QColor(accent)
        self._offset = 1.0 if checked else 0.0
        self._anim = QPropertyAnimation(self, b"thumbOffset", self)
        self._anim.setDuration(150)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self.toggled.connect(self._animate)

    def _get_offset(self) -> float:
        return self._offset

    def _set_offset(self, val: float) -> None:
        self._offset = val
        self.update()

    thumbOffset = Property(float, _get_offset, _set_offset)

    def _animate(self, checked: bool) -> None:
        self._anim.stop()
        self._anim.setStartValue(self._offset)
        self._anim.setEndValue(1.0 if checked else 0.0)
        self._anim.start()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        r = h / 2.0

        off_c = QColor("#3A3F4B")
        on_c = self._accent if self.isEnabled() else QColor("#4A5568")
        t_val = self._offset
        track = QColor(
            int(off_c.red() + (on_c.red() - off_c.red()) * t_val),
            int(off_c.green() + (on_c.green() - off_c.green()) * t_val),
            int(off_c.blue() + (on_c.blue() - off_c.blue()) * t_val),
        )
        p.setPen(Qt.NoPen)
        p.setBrush(track)
        p.drawRoundedRect(0, 0, w, h, r, r)

        pad = 2.5
        d = h - 2 * pad
        x = pad + t_val * (w - h)
        p.setBrush(QColor("#FFFFFF" if self.isEnabled() else "#CBD5E1"))
        p.drawEllipse(int(round(x)), int(round(pad)), int(round(d)), int(round(d)))


def make_rounded_pixmap(path: str, size: int, radius: int = 8) -> QPixmap:
    """Load an image and render it crisp with rounded corners for HiDPI/Retina."""
    if not os.path.isfile(path):
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        return pm
    src = QPixmap(path)
    if src.isNull():
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        return pm
    dpr = 2
    px = size * dpr
    scaled = src.scaled(px, px, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    cx = max(0, (scaled.width() - px) // 2)
    cy = max(0, (scaled.height() - px) // 2)
    cropped = scaled.copy(cx, cy, px, px)

    out = QPixmap(px, px)
    out.fill(Qt.transparent)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setRenderHint(QPainter.SmoothPixmapTransform)
    clip = QPainterPath()
    clip.addRoundedRect(0, 0, px, px, radius * dpr, radius * dpr)
    painter.setClipPath(clip)
    painter.drawPixmap(0, 0, cropped)
    painter.end()
    out.setDevicePixelRatio(dpr)
    return out


class ItemSelectCard(QFrame):
    """Clickable dark card with game icon, top-left check badge, and colored active glow."""

    toggled = Signal(bool)

    def __init__(
        self,
        title: str,
        subtitle: str,
        icon_path: str,
        accent_hex: str,
        tint_rgba: str,
        checked: bool = False,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._checked = checked
        self._accent = accent_hex
        self._tint = tint_rgba
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(66)

        root = QHBoxLayout(self)
        root.setContentsMargins(10, 8, 12, 8)
        root.setSpacing(10)

        chk_col = QVBoxLayout()
        chk_col.setContentsMargins(0, 2, 0, 0)
        self.chk_badge = QLabel("✓" if checked else "")
        self.chk_badge.setAlignment(Qt.AlignCenter)
        self.chk_badge.setFixedSize(18, 18)
        chk_col.addWidget(self.chk_badge)
        chk_col.addStretch()
        root.addLayout(chk_col)

        self.icon_lbl = QLabel()
        self.icon_lbl.setFixedSize(44, 44)
        self.icon_lbl.setPixmap(make_rounded_pixmap(icon_path, 44, radius=8))
        self.icon_lbl.setStyleSheet("background: transparent; border: none;")
        root.addWidget(self.icon_lbl)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(2)
        self.title_lbl = QLabel(title)
        self.title_lbl.setStyleSheet("color: #F1F5F9; font-size: 13px; font-weight: 600; background: transparent; border: none;")
        self.sub_lbl = QLabel(subtitle)
        self.sub_lbl.setStyleSheet("color: #94A3B8; font-size: 11px; background: transparent; border: none;")
        text_col.addStretch()
        text_col.addWidget(self.title_lbl)
        text_col.addWidget(self.sub_lbl)
        text_col.addStretch()
        root.addLayout(text_col, 1)

        self._apply_style()

    def setLabels(self, title: str, subtitle: str) -> None:
        self.title_lbl.setText(title)
        self.sub_lbl.setText(subtitle)

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, val: bool) -> None:
        if self._checked != val:
            self._checked = val
            self._apply_style()
            self.toggled.emit(val)

    def mousePressEvent(self, event) -> None:
        if self.isEnabled() and event.button() == Qt.LeftButton:
            self.setChecked(not self._checked)
        super().mousePressEvent(event)

    def _apply_style(self) -> None:
        if self._checked:
            self.setStyleSheet(
                f"ItemSelectCard {{ background-color: {self._tint}; border: 1.5px solid {self._accent}; border-radius: 12px; }}"
            )
            self.chk_badge.setText("✓")
            self.chk_badge.setStyleSheet(
                "background-color: #2563EB; color: #FFFFFF; border-radius: 4px; font-size: 11px; font-weight: 700; border: none;"
            )
        else:
            self.setStyleSheet(
                "ItemSelectCard { background-color: #22252E; border: 1px solid #323643; border-radius: 12px; }"
                "ItemSelectCard:hover { border: 1px solid #474D5E; background-color: #262A34; }"
            )
            self.chk_badge.setText("")
            self.chk_badge.setStyleSheet(
                "background-color: #1A1D24; border: 1px solid #4B5263; border-radius: 4px;"
            )


class PreviewDialog(QDialog):
    """Clean dark preview dialog for Dry-Run visual verification."""

    def __init__(self, img_path: str, summary: str, lang: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(t(lang, "dlg_preview_title"))
        self.setStyleSheet("QDialog { background-color: #181A20; color: #E8ECF2; }")
        self.resize(960, 680)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        hdr = QLabel(summary)
        hdr.setWordWrap(True)
        hdr.setStyleSheet(
            "color: #38BDF8; font-size: 12px; font-weight: 600; padding: 6px 10px; background: #1F2430; border-radius: 8px;"
        )
        lay.addWidget(hdr)

        img_lbl = QLabel()
        img_lbl.setAlignment(Qt.AlignCenter)
        pm = QPixmap(img_path)
        if not pm.isNull():
            pm = pm.scaled(920, 560, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            img_lbl.setPixmap(pm)
        lay.addWidget(img_lbl, 1)

        foot = QLabel(t(lang, "dlg_preview_foot"))
        foot.setAlignment(Qt.AlignCenter)
        foot.setStyleSheet("color: #94A3B8; font-size: 11px;")
        lay.addWidget(foot)


# ---------------------------------------------------------------------------
# Global Stylesheet
# ---------------------------------------------------------------------------

GLOBAL_QSS = """
QMainWindow, QWidget#RootWidget {
    background-color: #1A1C22;
    color: #E8ECF2;
    font-family: ".AppleSystemUIFont", "SF Pro Text", "Helvetica Neue", sans-serif;
    font-size: 12px;
}
QLabel {
    color: #E2E8F0;
    background: transparent;
}
QLabel#SectionTitle {
    color: #8B93A5;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.6px;
}
QFrame#PanelCard {
    background-color: #22252E;
    border: 1px solid #303441;
    border-radius: 12px;
}
QFrame#StatCard {
    background-color: #20232B;
    border: 1px solid #2E323F;
    border-radius: 10px;
}
QScrollArea {
    background: transparent;
    border: none;
}
QComboBox {
    background-color: #272B35;
    color: #F1F5F9;
    border: 1px solid #383D4C;
    border-radius: 8px;
    padding: 5px 10px;
    min-height: 20px;
}
QComboBox:hover {
    border-color: #4D5468;
}
QComboBox::drop-down {
    border: none;
    width: 24px;
}
QComboBox QAbstractItemView {
    background-color: #22252E;
    color: #F1F5F9;
    selection-background-color: #2563EB;
    border: 1px solid #383D4C;
}
QLineEdit, QSpinBox, QDoubleSpinBox {
    background-color: #181B21;
    color: #F8FAFC;
    border: 1px solid #353A48;
    border-radius: 7px;
    padding: 4px 8px;
    min-height: 22px;
    font-weight: 600;
}
QSpinBox, QDoubleSpinBox {
    padding: 3px 26px 3px 8px;
}
QSpinBox::up-button, QDoubleSpinBox::up-button {
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 22px;
    background-color: #252934;
    border-left: 1px solid #353A48;
    border-bottom: 1px solid #2D3240;
    border-top-right-radius: 6px;
}
QSpinBox::down-button, QDoubleSpinBox::down-button {
    subcontrol-origin: border;
    subcontrol-position: bottom right;
    width: 22px;
    background-color: #252934;
    border-left: 1px solid #353A48;
    border-bottom-right-radius: 6px;
}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {
    background-color: #363D4E;
}
QSpinBox::up-button:pressed, QDoubleSpinBox::up-button:pressed,
QSpinBox::down-button:pressed, QDoubleSpinBox::down-button:pressed {
    background-color: #2563EB;
}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {
    width: 0px;
    height: 0px;
    border-left: 4px solid transparent;
    border-right: 4px solid transparent;
    border-bottom: 5px solid #E2E8F0;
}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {
    width: 0px;
    height: 0px;
    border-left: 4px solid transparent;
    border-right: 4px solid transparent;
    border-top: 5px solid #E2E8F0;
}
QSpinBox::up-arrow:disabled, QDoubleSpinBox::up-arrow:disabled {
    border-bottom-color: #475569;
}
QSpinBox::down-arrow:disabled, QDoubleSpinBox::down-arrow:disabled {
    border-top-color: #475569;
}
QScrollBar:vertical {
    background: transparent;
    width: 8px;
    margin: 2px 0;
}
QScrollBar::handle:vertical {
    background: #3A4050;
    border-radius: 4px;
    min-height: 28px;
}
QScrollBar::handle:vertical:hover {
    background: #525B70;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {
    border-color: #38BDF8;
}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {
    color: #64748B;
    background-color: #1B1E26;
}
QPushButton#SubtleBtn {
    background-color: #2A2E39;
    color: #E2E8F0;
    border: 1px solid #3A4050;
    border-radius: 8px;
    padding: 6px 12px;
    font-weight: 600;
}
QPushButton#SubtleBtn:hover {
    background-color: #333846;
    border-color: #4B5368;
}
QPushButton#SubtleBtn:pressed {
    background-color: #232730;
}
QPushButton#SubtleBtn:disabled {
    color: #64748B;
    background-color: #22252E;
}
QPushButton#DangerSubtleBtn {
    background-color: rgba(239, 68, 68, 0.12);
    color: #FCA5A5;
    border: 1px solid rgba(239, 68, 68, 0.35);
    border-radius: 8px;
    padding: 6px 12px;
    font-weight: 600;
}
QPushButton#DangerSubtleBtn:hover {
    background-color: rgba(239, 68, 68, 0.22);
}
QPushButton#PresetChip {
    background-color: #191C23;
    color: #CBD5E1;
    border: 1px solid #333846;
    border-radius: 6px;
    padding: 4px 8px;
    min-height: 20px;
    font-size: 11px;
    font-weight: 600;
}
QPushButton#PresetChip:hover {
    background-color: #293040;
    border-color: #38BDF8;
    color: #FFFFFF;
}
QPushButton#PresetChip:disabled {
    color: #475569;
    border-color: #282C38;
}
QPushButton#LangBtn {
    background-color: #252934;
    color: #CBD5E1;
    border: 1px solid #383D4C;
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: 700;
}
QPushButton#LangBtn:hover {
    border-color: #38BDF8;
    color: #FFFFFF;
}
QPushButton#TabBtn {
    background-color: transparent;
    color: #94A3B8;
    border: none;
    border-radius: 7px;
    padding: 5px 14px;
    font-weight: 600;
    font-size: 12px;
}
QPushButton#TabBtn:hover {
    color: #E2E8F0;
}
QPushButton#TabBtn:checked {
    background-color: #323746;
    color: #FFFFFF;
}
QPushButton#SegBtn {
    background-color: transparent;
    color: #94A3B8;
    border: none;
    border-radius: 6px;
    padding: 4px 10px;
    min-height: 20px;
    font-weight: 600;
    font-size: 11.5px;
}
QPushButton#SegBtn:hover {
    color: #E2E8F0;
}
QPushButton#SegBtn:checked {
    background-color: #363C4D;
    color: #FFFFFF;
}
QPushButton#StartBtn {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #2DD46B, stop:1 #1DB954);
    color: #FFFFFF;
    border: 1px solid #34D399;
    border-radius: 10px;
    padding: 11px 16px;
    font-size: 13.5px;
    font-weight: 700;
}
QPushButton#StartBtn:hover {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #34E074, stop:1 #22C55E);
}
QPushButton#StartBtn:disabled {
    background-color: #24352B;
    border-color: #2D4436;
    color: #64748B;
}
QPushButton#PauseBtn {
    background-color: #2A2E39;
    color: #FDE68A;
    border: 1px solid #4A4430;
    border-radius: 10px;
    padding: 11px 14px;
    font-size: 13.5px;
    font-weight: 700;
}
QPushButton#PauseBtn:enabled {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #F59E0B, stop:1 #D97706);
    border-color: #FBBF24;
    color: #1A1C22;
}
QPushButton#PauseBtn:enabled:hover {
    background-color: #F59E0B;
}
QPushButton#PauseBtn:disabled {
    background-color: #262932;
    border-color: #323643;
    color: #64748B;
}
QPushButton#StopBtn {
    background-color: #3B1E22;
    color: #FCA5A5;
    border: 1px solid #6B2D35;
    border-radius: 10px;
    padding: 11px 16px;
    font-size: 13.5px;
    font-weight: 700;
}
QPushButton#StopBtn:enabled {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #EF4444, stop:1 #DC2626);
    border-color: #F87171;
    color: #FFFFFF;
}
QPushButton#StopBtn:enabled:hover {
    background-color: #DC2626;
}
QPushButton#StopBtn:disabled {
    background-color: #321D21;
    border-color: #4A282E;
    color: #8E5B61;
}
QSlider::groove:horizontal {
    height: 5px;
    background: #333846;
    border-radius: 2px;
}
QSlider::sub-page:horizontal {
    background: #3B82F6;
    border-radius: 2px;
}
QSlider::handle:horizontal {
    background: #CBD5E1;
    border: 1px solid #94A3B8;
    width: 15px;
    height: 15px;
    margin: -5px 0;
    border-radius: 7px;
}
QSlider::handle:horizontal:hover {
    background: #FFFFFF;
}
QProgressBar {
    background-color: #16181F;
    border: none;
    border-radius: 3px;
    max-height: 6px;
    min-height: 6px;
}
QProgressBar::chunk {
    background-color: #38BDF8;
    border-radius: 3px;
}
QPlainTextEdit#LogConsole {
    background-color: #14161B;
    color: #CBD5E1;
    border: 1px solid #2C303D;
    border-radius: 10px;
    padding: 6px 8px;
    font-family: "Menlo", monospace;
    font-size: 11px;
}
QTableWidget {
    background-color: #16181E;
    alternate-background-color: #1C1F27;
    color: #E2E8F0;
    border: 1px solid #2E323F;
    border-radius: 10px;
    gridline-color: #262A35;
}
QHeaderView::section {
    background-color: #22252E;
    color: #94A3B8;
    border: none;
    border-bottom: 1px solid #303441;
    padding: 6px 8px;
    font-weight: 600;
    font-size: 11px;
}
"""


class E7MacWindow(QMainWindow):
    log_signal = Signal(str)
    stats_signal = Signal(object)
    finish_signal = Signal(str)
    dry_run_signal = Signal(bool, str, object)

    def __init__(self) -> None:
        super().__init__()
        self._settings: AppSettings = load_settings(DATA_DIR)
        self._lang: str = self._settings.language
        self._loading_ui: bool = True
        self._dry_running: bool = False

        self.resize(940, 780)
        self.setMinimumSize(880, 745)

        self.engine = ShopRefreshEngine(
            base_dir=BASE_DIR,
            history_dir=DATA_DIR,
            on_log=self.log_signal.emit,
            on_stats=self.stats_signal.emit,
            on_finish=self.finish_signal.emit,
        )
        self.windows: List[WindowInfo] = []
        self._last_stats = SessionStats()
        self._active_budget = self._settings.skystone_budget
        self._lockable_widgets: List[QWidget] = []

        self.log_signal.connect(self._append_log)
        self.stats_signal.connect(self._update_stats_ui)
        self.finish_signal.connect(self._on_finish)
        self.dry_run_signal.connect(self._on_dry_run_done)

        self._build_ui()
        self._apply_settings_to_ui()
        self._apply_translations()
        self._loading_ui = False

        self._refresh_windows()
        self._update_permission_status()
        self._update_budget_hint()
        self._load_csv_history()

        self._perm_timer = QTimer(self)
        self._perm_timer.timeout.connect(self._update_permission_status)
        self._perm_timer.start(4000)

        self._clock_timer = QTimer(self)
        self._clock_timer.timeout.connect(self._tick_clock)
        self._clock_timer.start(1000)

        QShortcut(QKeySequence(Qt.Key_Escape), self, activated=self._on_stop)

    def _tr(self, key: str, **kwargs) -> str:
        return t(self._lang, key, **kwargs)

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        central = QWidget()
        central.setObjectName("RootWidget")
        self.setCentralWidget(central)

        main_lay = QVBoxLayout(central)
        main_lay.setContentsMargins(20, 14, 20, 12)
        main_lay.setSpacing(8)

        # 1. Header bar
        header = QHBoxLayout()
        header.setSpacing(10)
        self.header_title_lbl = QLabel()
        self.header_title_lbl.setStyleSheet("font-size: 18px; font-weight: 700; color: #F8FAFC;")
        header.addWidget(self.header_title_lbl)
        header.addStretch()

        self.btn_lang = QPushButton("VI / EN")
        self.btn_lang.setObjectName("LangBtn")
        self.btn_lang.setCursor(Qt.PointingHandCursor)
        self.btn_lang.clicked.connect(self._toggle_language)
        header.addWidget(self.btn_lang)

        self.status_pill = QLabel()
        self._set_status_pill(self._tr("status_ready"), "#4ADE80", "rgba(34, 197, 94, 0.14)", "rgba(34, 197, 94, 0.35)")
        header.addWidget(self.status_pill)
        main_lay.addLayout(header)

        # 2. Window selector row
        win_row = QHBoxLayout()
        win_row.setSpacing(8)
        self.lbl_game_win = QLabel()
        self.lbl_game_win.setStyleSheet("color: #94A3B8; font-weight: 500;")
        win_row.addWidget(self.lbl_game_win)

        self.win_combo = QComboBox()
        self.win_combo.setEditable(True)
        self.win_combo.setMinimumWidth(240)
        self.win_combo.currentTextChanged.connect(self._persist_settings)
        win_row.addWidget(self.win_combo, 1)

        self.btn_reload = QPushButton()
        self.btn_reload.setObjectName("SubtleBtn")
        self.btn_reload.setCursor(Qt.PointingHandCursor)
        self.btn_reload.clicked.connect(self._refresh_windows)
        win_row.addWidget(self.btn_reload)

        self.btn_dry = QPushButton()
        self.btn_dry.setObjectName("SubtleBtn")
        self.btn_dry.setCursor(Qt.PointingHandCursor)
        self.btn_dry.clicked.connect(self._on_dry_run)
        win_row.addWidget(self.btn_dry)
        main_lay.addLayout(win_row)

        self._lockable_widgets.extend([self.win_combo, self.btn_reload, self.btn_dry])

        # 3. Permission status banner
        self.perm_banner = QFrame()
        self.perm_banner.setObjectName("PermBanner")
        perm_lay = QHBoxLayout(self.perm_banner)
        perm_lay.setContentsMargins(12, 7, 10, 7)
        perm_lay.setSpacing(8)

        self.perm_lbl = QLabel()
        self.perm_lbl.setStyleSheet("font-size: 11.5px; font-weight: 600;")
        perm_lay.addWidget(self.perm_lbl, 1)

        perm_btn_qss = (
            "QPushButton { background: rgba(255,255,255,0.08); color: #FDE68A; border: 1px solid rgba(251,191,36,0.35); "
            "border-radius: 6px; padding: 3px 9px; font-size: 11px; font-weight: 600; }"
            "QPushButton:hover { background: rgba(255,255,255,0.14); }"
        )
        self.btn_sr = QPushButton()
        self.btn_sr.setCursor(Qt.PointingHandCursor)
        self.btn_sr.setStyleSheet(perm_btn_qss)
        self.btn_sr.clicked.connect(self._open_screen_recording_settings)
        perm_lay.addWidget(self.btn_sr)

        self.btn_ax = QPushButton()
        self.btn_ax.setCursor(Qt.PointingHandCursor)
        self.btn_ax.setStyleSheet(perm_btn_qss)
        self.btn_ax.clicked.connect(self._open_accessibility_settings)
        perm_lay.addWidget(self.btn_ax)
        main_lay.addWidget(self.perm_banner)

        # 4. Segmented Tab Bar
        tab_wrap = QHBoxLayout()
        tab_wrap.addStretch()
        tab_box = QFrame()
        tab_box.setStyleSheet("QFrame { background-color: #22252E; border: 1px solid #303441; border-radius: 9px; }")
        tab_lay = QHBoxLayout(tab_box)
        tab_lay.setContentsMargins(3, 3, 3, 3)
        tab_lay.setSpacing(2)

        self.tab_group = QButtonGroup(self)
        self.tab_group.setExclusive(True)
        self.tab_btns: List[QPushButton] = []
        for idx in range(3):
            btn = QPushButton()
            btn.setObjectName("TabBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            if idx == 0:
                btn.setChecked(True)
            self.tab_group.addButton(btn, idx)
            self.tab_btns.append(btn)
            tab_lay.addWidget(btn)
        self.tab_group.idClicked.connect(self._on_tab_changed)
        tab_wrap.addWidget(tab_box)
        tab_wrap.addStretch()
        main_lay.addLayout(tab_wrap)

        # 5. Stacked pages
        self.pages = QStackedWidget()
        self.pages.addWidget(self._build_main_page())
        self.pages.addWidget(self._build_antiban_page())
        self.pages.addWidget(self._build_history_page())
        main_lay.addWidget(self.pages, 1)

    def _build_main_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 2, 0, 0)
        lay.setSpacing(8)

        # --- ITEMS ---
        self.sec_items_lbl = QLabel()
        self.sec_items_lbl.setObjectName("SectionTitle")
        lay.addWidget(self.sec_items_lbl)

        items_row = QHBoxLayout()
        items_row.setSpacing(10)
        assets_dir = os.path.join(BASE_DIR, "assets")

        self.card_cov = ItemSelectCard(
            "Covenant Bookmark",
            "x5 (184,000 Gold)",
            os.path.join(assets_dir, "cov.png"),
            accent_hex="#38BDF8",
            tint_rgba="rgba(56, 189, 248, 0.11)",
            checked=True,
        )
        self.card_mys = ItemSelectCard(
            "Mystic Medal",
            "x50 (280,000 Gold)",
            os.path.join(assets_dir, "mys.png"),
            accent_hex="#A855F7",
            tint_rgba="rgba(168, 85, 247, 0.11)",
            checked=True,
        )
        self.card_fb = ItemSelectCard(
            "Friendship Bookmark",
            "x50 (18,000 Gold)",
            os.path.join(assets_dir, "fb.png"),
            accent_hex="#22C55E",
            tint_rgba="rgba(34, 197, 94, 0.11)",
            checked=False,
        )
        for card in (self.card_cov, self.card_mys, self.card_fb):
            card.toggled.connect(self._persist_settings)
            items_row.addWidget(card, 1)
            self._lockable_widgets.append(card)
        lay.addLayout(items_row)

        # --- SESSION CONFIG ---
        self.sec_cfg_lbl = QLabel()
        self.sec_cfg_lbl.setObjectName("SectionTitle")
        lay.addWidget(self.sec_cfg_lbl)

        cfg_row = QHBoxLayout()
        cfg_row.setSpacing(12)

        # Left card: Skystone Budget (+ quick presets), Gold Cap, Max Duration
        left_card = QFrame()
        left_card.setObjectName("PanelCard")
        left_card.setFixedHeight(204)
        left_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        ll = QVBoxLayout(left_card)
        ll.setContentsMargins(16, 12, 16, 12)
        ll.setSpacing(10)

        # Budget row
        r_bud = QHBoxLayout()
        r_bud.setSpacing(8)
        bud_txt = QVBoxLayout()
        bud_txt.setContentsMargins(0, 0, 0, 0)
        bud_txt.setSpacing(2)
        self.lbl_budget = QLabel()
        self.lbl_budget.setFixedHeight(18)
        self.lbl_budget.setStyleSheet("font-weight: 600; color: #F1F5F9;")
        self.budget_hint_lbl = QLabel()
        self.budget_hint_lbl.setFixedHeight(16)
        self.budget_hint_lbl.setStyleSheet("color: #8B93A5; font-size: 11px;")
        bud_txt.addWidget(self.lbl_budget)
        bud_txt.addWidget(self.budget_hint_lbl)
        r_bud.addLayout(bud_txt, 1)

        self.budget_edit = QLineEdit("300")
        self.budget_edit.setFixedSize(84, 30)
        self.budget_edit.setAlignment(Qt.AlignRight)
        self.budget_edit.textChanged.connect(self._update_budget_hint)
        self.budget_edit.editingFinished.connect(self._on_budget_commit)
        r_bud.addWidget(self.budget_edit)
        ss_unit = QLabel("SS")
        ss_unit.setStyleSheet("color: #94A3B8; font-weight: 600; min-width: 48px;")
        r_bud.addWidget(ss_unit)
        ll.addLayout(r_bud)

        # Quick preset chips for Skystone budget
        preset_row = QHBoxLayout()
        preset_row.setSpacing(6)
        self._preset_btns: List[QPushButton] = []
        for label, val in [("150", 150), ("300", 300), ("900", 900), ("3,000", 3000), ("∞", 0)]:
            chip = QPushButton(label)
            chip.setObjectName("PresetChip")
            chip.setFixedHeight(26)
            chip.setCursor(Qt.PointingHandCursor)
            chip.clicked.connect(lambda _=False, v=val: self._apply_budget_preset(v))
            preset_row.addWidget(chip, 1)
            self._preset_btns.append(chip)
            self._lockable_widgets.append(chip)
        ll.addLayout(preset_row)

        # Gold limit row (clean single-line)
        r_gold = QHBoxLayout()
        r_gold.setSpacing(8)
        self.lbl_gold_limit = QLabel()
        self.lbl_gold_limit.setFixedHeight(24)
        self.lbl_gold_limit.setStyleSheet("font-weight: 600; color: #F1F5F9;")
        r_gold.addWidget(self.lbl_gold_limit, 1)

        self.gold_limit_spin = QDoubleSpinBox()
        self.gold_limit_spin.setLocale(QLocale.c())
        self.gold_limit_spin.setRange(0.0, 999.0)
        self.gold_limit_spin.setDecimals(1)
        self.gold_limit_spin.setSingleStep(1.0)
        self.gold_limit_spin.setFixedSize(96, 30)
        self.gold_limit_spin.setAlignment(Qt.AlignRight)
        self.gold_limit_spin.valueChanged.connect(self._persist_settings)
        r_gold.addWidget(self.gold_limit_spin)
        self.lbl_gold_unit = QLabel()
        self.lbl_gold_unit.setStyleSheet("color: #94A3B8; font-size: 11.5px; min-width: 48px;")
        r_gold.addWidget(self.lbl_gold_unit)
        ll.addLayout(r_gold)

        # Max duration row (clean single-line)
        r_dur = QHBoxLayout()
        r_dur.setSpacing(8)
        self.lbl_max_dur = QLabel()
        self.lbl_max_dur.setFixedHeight(24)
        self.lbl_max_dur.setStyleSheet("font-weight: 600; color: #F1F5F9;")
        r_dur.addWidget(self.lbl_max_dur, 1)

        self.max_min_edit = QLineEdit("30")
        self.max_min_edit.setFixedSize(84, 30)
        self.max_min_edit.setAlignment(Qt.AlignRight)
        self.max_min_edit.editingFinished.connect(self._persist_settings)
        r_dur.addWidget(self.max_min_edit)
        self.lbl_min_unit = QLabel()
        self.lbl_min_unit.setStyleSheet("color: #94A3B8; font-size: 11.5px; min-width: 48px;")
        r_dur.addWidget(self.lbl_min_unit)
        ll.addLayout(r_dur)
        ll.addStretch()

        self._lockable_widgets.extend([self.budget_edit, self.gold_limit_spin, self.max_min_edit])

        # Right card: Speed, Early-stop Targets (1 clean row), 3 Toggles
        right_card = QFrame()
        right_card.setObjectName("PanelCard")
        right_card.setFixedHeight(204)
        right_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        rl = QVBoxLayout(right_card)
        rl.setContentsMargins(16, 12, 16, 12)
        rl.setSpacing(10)

        # Speed segmented control
        r_spd = QHBoxLayout()
        r_spd.setSpacing(8)
        self.lbl_speed = QLabel()
        self.lbl_speed.setStyleSheet("font-weight: 600; color: #F1F5F9;")
        r_spd.addWidget(self.lbl_speed)
        r_spd.addStretch()

        seg_box = QFrame()
        seg_box.setFixedHeight(32)
        seg_box.setStyleSheet("QFrame { background-color: #171A21; border: 1px solid #323643; border-radius: 8px; }")
        seg_lay = QHBoxLayout(seg_box)
        seg_lay.setContentsMargins(3, 3, 3, 3)
        seg_lay.setSpacing(2)
        self.speed_group = QButtonGroup(self)
        self.speed_group.setExclusive(True)
        self._speed_keys = ["safe", "balanced", "fast"]
        for i in range(3):
            b = QPushButton()
            b.setObjectName("SegBtn")
            b.setFixedHeight(24)
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            if i == 1:
                b.setChecked(True)
            self.speed_group.addButton(b, i)
            seg_lay.addWidget(b)
            self._lockable_widgets.append(b)
        self.speed_group.idClicked.connect(self._on_speed_clicked)
        r_spd.addWidget(seg_box)
        rl.addLayout(r_spd)

        # Early stop item targets (single spacious horizontal row)
        r_tgt = QHBoxLayout()
        r_tgt.setSpacing(6)
        self.lbl_targets = QLabel()
        self.lbl_targets.setStyleSheet("font-weight: 600; color: #F1F5F9;")
        r_tgt.addWidget(self.lbl_targets)
        r_tgt.addStretch()

        lbl_tc = QLabel("Cov ≥")
        lbl_tc.setStyleSheet("color: #38BDF8; font-weight: 600; font-size: 11.5px;")
        r_tgt.addWidget(lbl_tc)
        self.target_cov_spin = QSpinBox()
        self.target_cov_spin.setRange(0, 5000)
        self.target_cov_spin.setSingleStep(5)
        self.target_cov_spin.setFixedSize(84, 30)
        self.target_cov_spin.setAlignment(Qt.AlignRight)
        self.target_cov_spin.valueChanged.connect(self._persist_settings)
        r_tgt.addWidget(self.target_cov_spin)

        r_tgt.addSpacing(6)

        lbl_tm = QLabel("Mys ≥")
        lbl_tm.setStyleSheet("color: #C084FC; font-weight: 600; font-size: 11.5px;")
        r_tgt.addWidget(lbl_tm)
        self.target_mys_spin = QSpinBox()
        self.target_mys_spin.setRange(0, 20000)
        self.target_mys_spin.setSingleStep(50)
        self.target_mys_spin.setFixedSize(88, 30)
        self.target_mys_spin.setAlignment(Qt.AlignRight)
        self.target_mys_spin.valueChanged.connect(self._persist_settings)
        r_tgt.addWidget(self.target_mys_spin)
        rl.addLayout(r_tgt)

        # Clean toggles with consistent vertical spacing
        r_caf = QHBoxLayout()
        self.lbl_keep_awake = QLabel()
        self.lbl_keep_awake.setStyleSheet("font-weight: 500; color: #E2E8F0;")
        r_caf.addWidget(self.lbl_keep_awake, 1)
        self.toggle_awake = ToggleSwitch(checked=True, accent="#3B82F6")
        self.toggle_awake.toggled.connect(self._persist_settings)
        r_caf.addWidget(self.toggle_awake)
        rl.addLayout(r_caf)

        r_brk = QHBoxLayout()
        self.lbl_human_breaks = QLabel()
        self.lbl_human_breaks.setStyleSheet("font-weight: 500; color: #E2E8F0;")
        r_brk.addWidget(self.lbl_human_breaks, 1)
        self.toggle_breaks = ToggleSwitch(checked=True, accent="#3B82F6")
        self.toggle_breaks.toggled.connect(self._persist_settings)
        r_brk.addWidget(self.toggle_breaks)
        rl.addLayout(r_brk)

        r_noti = QHBoxLayout()
        self.lbl_notify = QLabel()
        self.lbl_notify.setStyleSheet("font-weight: 500; color: #E2E8F0;")
        r_noti.addWidget(self.lbl_notify, 1)
        self.toggle_notify = ToggleSwitch(checked=True, accent="#3B82F6")
        self.toggle_notify.toggled.connect(self._persist_settings)
        r_noti.addWidget(self.toggle_notify)
        rl.addLayout(r_noti)
        rl.addStretch()

        self._lockable_widgets.extend([
            self.target_cov_spin,
            self.target_mys_spin,
            self.toggle_awake,
            self.toggle_breaks,
            self.toggle_notify,
        ])

        cfg_row.addWidget(left_card, 1)
        cfg_row.addWidget(right_card, 1)
        lay.addLayout(cfg_row)

        # --- LIVE STATS ---
        lay.addSpacing(4)
        self.sec_stat_lbl = QLabel()
        self.sec_stat_lbl.setObjectName("SectionTitle")
        lay.addWidget(self.sec_stat_lbl)

        srow1 = QHBoxLayout()
        srow1.setSpacing(8)
        self.lbl_stat_ref, self.val_refreshes = self._add_stat_card(srow1, "", "0")
        self.lbl_stat_ss, self.val_ss, self.ss_stat_bar = self._add_ss_stat_card(srow1)
        self.lbl_stat_gold, self.val_gold = self._add_stat_card(srow1, "", "0 Gold")
        self.lbl_stat_elapsed, self.val_elapsed = self._add_stat_card(srow1, "", "00:00:00")
        lay.addLayout(srow1)

        srow2 = QHBoxLayout()
        srow2.setSpacing(8)
        self.lbl_stat_cov, self.val_cov, self.tb_cov = self._add_item_stat_card(
            srow2, "", os.path.join(assets_dir, "cov.png"), "#38BDF8"
        )
        self.lbl_stat_mys, self.val_mys, self.tb_mys = self._add_item_stat_card(
            srow2, "", os.path.join(assets_dir, "mys.png"), "#C084FC"
        )
        self.lbl_stat_fb, self.val_fb, self.tb_fb = self._add_item_stat_card(
            srow2, "", os.path.join(assets_dir, "fb.png"), "#4ADE80"
        )
        lay.addLayout(srow2)

        # --- ACTION BUTTONS (Start | Pause/Resume | Stop) ---
        act_row = QHBoxLayout()
        act_row.setSpacing(10)
        self.btn_start = QPushButton()
        self.btn_start.setObjectName("StartBtn")
        self.btn_start.setCursor(Qt.PointingHandCursor)
        self.btn_start.clicked.connect(self._on_start)
        act_row.addWidget(self.btn_start, 2)

        self.btn_pause = QPushButton()
        self.btn_pause.setObjectName("PauseBtn")
        self.btn_pause.setCursor(Qt.PointingHandCursor)
        self.btn_pause.setEnabled(False)
        self.btn_pause.clicked.connect(self._on_pause_resume)
        act_row.addWidget(self.btn_pause, 1)

        self.btn_stop = QPushButton()
        self.btn_stop.setObjectName("StopBtn")
        self.btn_stop.setCursor(Qt.PointingHandCursor)
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self._on_stop)
        act_row.addWidget(self.btn_stop, 1)
        lay.addLayout(act_row)

        self.emerg_lbl = QLabel()
        self.emerg_lbl.setAlignment(Qt.AlignCenter)
        self.emerg_lbl.setStyleSheet("color: #94A3B8; font-size: 11px;")
        lay.addWidget(self.emerg_lbl)

        # --- MINI LIVE LOG ---
        self.log_console = QPlainTextEdit()
        self.log_console.setObjectName("LogConsole")
        self.log_console.setReadOnly(True)
        self.log_console.setMinimumHeight(72)
        self.log_console.setMaximumHeight(130)
        lay.addWidget(self.log_console, 1)

        return page

    def _build_antiban_page(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        inner.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(0, 4, 6, 4)
        lay.setSpacing(10)

        # Card 1: Vision & Click Spread (moved from main page for cleaner UX)
        card_v = QFrame()
        card_v.setObjectName("PanelCard")
        vl = QVBoxLayout(card_v)
        vl.setContentsMargins(16, 12, 16, 12)
        vl.setSpacing(8)

        self.adv_vision_hdr = QLabel()
        self.adv_vision_hdr.setStyleSheet("font-size: 13.5px; font-weight: 700; color: #38BDF8;")
        vl.addWidget(self.adv_vision_hdr)

        self.adv_vision_desc = QLabel()
        self.adv_vision_desc.setWordWrap(True)
        self.adv_vision_desc.setStyleSheet("color: #94A3B8; font-size: 11.5px;")
        vl.addWidget(self.adv_vision_desc)

        # Click spread slider
        r_spr = QHBoxLayout()
        r_spr.setSpacing(10)
        spr_txt = QVBoxLayout()
        spr_txt.setSpacing(2)
        self.lbl_spread = QLabel()
        self.lbl_spread.setStyleSheet("font-weight: 600; color: #F1F5F9;")
        self.spread_desc_lbl = QLabel()
        self.spread_desc_lbl.setStyleSheet("color: #8B93A5; font-size: 10.5px;")
        spr_txt.addWidget(self.lbl_spread)
        spr_txt.addWidget(self.spread_desc_lbl)
        r_spr.addLayout(spr_txt)

        self.spread_slider = QSlider(Qt.Horizontal)
        self.spread_slider.setRange(40, 90)
        self.spread_slider.setValue(80)
        self.spread_slider.valueChanged.connect(self._on_spread_change)
        r_spr.addWidget(self.spread_slider, 1)

        self.spread_val_lbl = QLabel("80%")
        self.spread_val_lbl.setAlignment(Qt.AlignCenter)
        self.spread_val_lbl.setFixedWidth(48)
        self.spread_val_lbl.setStyleSheet(
            "background-color: #181B21; border: 1px solid #353A48; border-radius: 6px; padding: 3px 4px; font-weight: 700; color: #F8FAFC;"
        )
        r_spr.addWidget(self.spread_val_lbl)
        vl.addLayout(r_spr)

        # Match threshold
        r_thr = QHBoxLayout()
        self.lbl_threshold = QLabel()
        r_thr.addWidget(self.lbl_threshold, 1)
        self.thresh_spin = QDoubleSpinBox()
        self.thresh_spin.setLocale(QLocale.c())
        self.thresh_spin.setRange(0.55, 0.92)
        self.thresh_spin.setSingleStep(0.01)
        self.thresh_spin.setDecimals(2)
        self.thresh_spin.setValue(0.72)
        self.thresh_spin.setFixedSize(96, 30)
        self.thresh_spin.valueChanged.connect(self._persist_settings)
        r_thr.addWidget(self.thresh_spin)
        vl.addLayout(r_thr)

        # Min repeat click separation
        r_sep = QHBoxLayout()
        self.lbl_min_sep = QLabel()
        r_sep.addWidget(self.lbl_min_sep, 1)
        self.sp_min_sep = QSpinBox()
        self.sp_min_sep.setRange(5, 45)
        self.sp_min_sep.setValue(22)
        self.sp_min_sep.setSuffix("%")
        self.sp_min_sep.setFixedSize(96, 30)
        self.sp_min_sep.valueChanged.connect(self._persist_settings)
        r_sep.addWidget(self.sp_min_sep)
        vl.addLayout(r_sep)

        lay.addWidget(card_v)

        # Card 2: Human Breaks
        card_b = QFrame()
        card_b.setObjectName("PanelCard")
        bl = QVBoxLayout(card_b)
        bl.setContentsMargins(16, 12, 16, 12)
        bl.setSpacing(8)

        self.adv_breaks_hdr = QLabel()
        self.adv_breaks_hdr.setStyleSheet("font-size: 13.5px; font-weight: 700; color: #38BDF8;")
        bl.addWidget(self.adv_breaks_hdr)

        self.adv_breaks_desc = QLabel()
        self.adv_breaks_desc.setWordWrap(True)
        self.adv_breaks_desc.setStyleSheet("color: #94A3B8; font-size: 11.5px;")
        bl.addWidget(self.adv_breaks_desc)

        self.lbl_short_int, self.sp_short_min = self._add_pair_spin(bl, "", 15, 28, 5, 100)
        self.lbl_short_dur, self.sp_short_sec = self._add_pair_dspin(bl, "", 2.5, 6.0, 0.5, 30.0)
        self.lbl_long_int, self.sp_long_min = self._add_pair_spin(bl, "", 55, 90, 20, 300)
        self.lbl_long_dur, self.sp_long_sec = self._add_pair_dspin(bl, "", 10.0, 20.0, 2.0, 90.0)

        lay.addWidget(card_b)

        # Card 3: Other Options & Reset
        card_m = QFrame()
        card_m.setObjectName("PanelCard")
        ml = QVBoxLayout(card_m)
        ml.setContentsMargins(16, 12, 16, 12)
        ml.setSpacing(8)

        self.adv_misc_hdr = QLabel()
        self.adv_misc_hdr.setStyleSheet("font-size: 13.5px; font-weight: 700; color: #38BDF8;")
        ml.addWidget(self.adv_misc_hdr)

        r_snd = QHBoxLayout()
        self.lbl_play_sound = QLabel()
        r_snd.addWidget(self.lbl_play_sound, 1)
        self.toggle_sound = ToggleSwitch(checked=True, accent="#3B82F6")
        self.toggle_sound.toggled.connect(self._persist_settings)
        r_snd.addWidget(self.toggle_sound)
        ml.addLayout(r_snd)

        r_dbg = QHBoxLayout()
        self.lbl_debug_log = QLabel()
        r_dbg.addWidget(self.lbl_debug_log, 1)
        self.toggle_debug = ToggleSwitch(checked=False, accent="#3B82F6")
        self.toggle_debug.toggled.connect(self._persist_settings)
        r_dbg.addWidget(self.toggle_debug)
        ml.addLayout(r_dbg)

        self.btn_reset_def = QPushButton()
        self.btn_reset_def.setObjectName("SubtleBtn")
        self.btn_reset_def.setCursor(Qt.PointingHandCursor)
        self.btn_reset_def.setFixedWidth(230)
        self.btn_reset_def.clicked.connect(self._reset_antiban_defaults)
        ml.addWidget(self.btn_reset_def)

        lay.addWidget(card_m)
        lay.addStretch()

        self._lockable_widgets.extend([
            self.spread_slider,
            self.thresh_spin,
            self.sp_min_sep,
            self.sp_short_min[0],
            self.sp_short_min[1],
            self.sp_short_sec[0],
            self.sp_short_sec[1],
            self.sp_long_min[0],
            self.sp_long_min[1],
            self.sp_long_sec[0],
            self.sp_long_sec[1],
            self.toggle_sound,
            self.toggle_debug,
            self.btn_reset_def,
        ])

        scroll.setWidget(inner)
        return scroll

    def _build_history_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 6, 0, 0)
        lay.setSpacing(10)

        top = QHBoxLayout()
        self.hist_title_lbl = QLabel()
        self.hist_title_lbl.setStyleSheet("font-size: 13.5px; font-weight: 700; color: #38BDF8;")
        top.addWidget(self.hist_title_lbl)
        top.addStretch()

        self.btn_hist_ref = QPushButton()
        self.btn_hist_ref.setObjectName("SubtleBtn")
        self.btn_hist_ref.setCursor(Qt.PointingHandCursor)
        self.btn_hist_ref.clicked.connect(self._load_csv_history)
        top.addWidget(self.btn_hist_ref)

        self.btn_hist_csv = QPushButton()
        self.btn_hist_csv.setObjectName("SubtleBtn")
        self.btn_hist_csv.setCursor(Qt.PointingHandCursor)
        self.btn_hist_csv.clicked.connect(self._open_csv_file)
        top.addWidget(self.btn_hist_csv)

        self.btn_hist_open = QPushButton()
        self.btn_hist_open.setObjectName("SubtleBtn")
        self.btn_hist_open.setCursor(Qt.PointingHandCursor)
        self.btn_hist_open.clicked.connect(self._open_history_folder)
        top.addWidget(self.btn_hist_open)

        self.btn_hist_clear = QPushButton()
        self.btn_hist_clear.setObjectName("DangerSubtleBtn")
        self.btn_hist_clear.setCursor(Qt.PointingHandCursor)
        self.btn_hist_clear.clicked.connect(self._clear_csv_history)
        top.addWidget(self.btn_hist_clear)
        lay.addLayout(top)

        # All-Time Summary Bar
        sum_row = QHBoxLayout()
        sum_row.setSpacing(8)
        self.sum_lbl_sess, self.sum_val_sess = self._add_stat_card(sum_row, "", "0")
        self.sum_lbl_ss, self.sum_val_ss = self._add_stat_card(sum_row, "", "0 SS")
        self.sum_lbl_gold, self.sum_val_gold = self._add_stat_card(sum_row, "", "0")
        self.sum_lbl_cov, self.sum_val_cov = self._add_stat_card(sum_row, "", "0")
        self.sum_lbl_mys, self.sum_val_mys = self._add_stat_card(sum_row, "", "0")
        lay.addLayout(sum_row)

        self.hist_table = QTableWidget(0, 8)
        self.hist_table.setAlternatingRowColors(True)
        self.hist_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.hist_table.verticalHeader().setVisible(False)
        self.hist_table.setEditTriggers(QTableWidget.NoEditTriggers)
        lay.addWidget(self.hist_table, 1)

        self.lbl_full_log = QLabel()
        self.lbl_full_log.setObjectName("SectionTitle")
        lay.addWidget(self.lbl_full_log)

        self.full_log_console = QPlainTextEdit()
        self.full_log_console.setObjectName("LogConsole")
        self.full_log_console.setReadOnly(True)
        self.full_log_console.setMinimumHeight(150)
        lay.addWidget(self.full_log_console, 1)

        return page

    # ------------------------------------------------------------------
    # Card Builders
    # ------------------------------------------------------------------
    def _add_stat_card(self, parent_layout: QHBoxLayout, title: str, init_val: str) -> tuple[QLabel, QLabel]:
        card = QFrame()
        card.setObjectName("StatCard")
        card.setFixedHeight(56)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        cl = QVBoxLayout(card)
        cl.setContentsMargins(14, 8, 14, 8)
        cl.setSpacing(3)
        t_lbl = QLabel(title)
        t_lbl.setStyleSheet("color: #8B93A5; font-size: 11px; font-weight: 500;")
        v_lbl = QLabel(init_val)
        v_lbl.setStyleSheet("color: #F8FAFC; font-size: 16px; font-weight: 700;")
        cl.addWidget(t_lbl)
        cl.addWidget(v_lbl)
        parent_layout.addWidget(card, 1)
        return t_lbl, v_lbl

    def _add_ss_stat_card(self, parent_layout: QHBoxLayout) -> tuple[QLabel, QLabel, QProgressBar]:
        card = QFrame()
        card.setObjectName("StatCard")
        card.setFixedHeight(56)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        cl = QVBoxLayout(card)
        cl.setContentsMargins(14, 8, 14, 8)
        cl.setSpacing(6)
        top = QHBoxLayout()
        t_lbl = QLabel()
        t_lbl.setStyleSheet("color: #8B93A5; font-size: 11px; font-weight: 500;")
        v_lbl = QLabel("0 / 300")
        v_lbl.setStyleSheet("color: #F8FAFC; font-size: 12px; font-weight: 700;")
        top.addWidget(t_lbl)
        top.addStretch()
        top.addWidget(v_lbl)
        cl.addLayout(top)
        bar = QProgressBar()
        bar.setRange(0, 300)
        bar.setValue(0)
        bar.setTextVisible(False)
        cl.addWidget(bar)
        parent_layout.addWidget(card, 1)
        return t_lbl, v_lbl, bar

    def _add_item_stat_card(
        self, parent_layout: QHBoxLayout, title: str, icon_path: str, accent: str
    ) -> tuple[QLabel, QLabel, QLabel]:
        card = QFrame()
        card.setObjectName("StatCard")
        card.setFixedHeight(58)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        cl = QVBoxLayout(card)
        cl.setContentsMargins(14, 8, 14, 8)
        cl.setSpacing(3)

        top = QHBoxLayout()
        top.setSpacing(6)
        ic = QLabel()
        ic.setFixedSize(16, 16)
        ic.setPixmap(make_rounded_pixmap(icon_path, 16, radius=4))
        top.addWidget(ic)
        t_lbl = QLabel(title)
        t_lbl.setStyleSheet("color: #94A3B8; font-size: 11.5px; font-weight: 600;")
        top.addWidget(t_lbl)
        top.addStretch()
        tb = QLabel("TB: -")
        tb.setStyleSheet(f"color: {accent}; font-size: 11px; font-weight: 600;")
        top.addWidget(tb)
        cl.addLayout(top)

        v_lbl = QLabel("0")
        v_lbl.setStyleSheet("color: #F8FAFC; font-size: 18px; font-weight: 700;")
        cl.addWidget(v_lbl)
        parent_layout.addWidget(card, 1)
        return t_lbl, v_lbl, tb

    def _add_pair_spin(
        self, lay: QVBoxLayout, label: str, lo_val: int, hi_val: int, lo_lim: int, hi_lim: int
    ) -> tuple[QLabel, tuple[QSpinBox, QSpinBox]]:
        r = QHBoxLayout()
        lbl = QLabel(label)
        r.addWidget(lbl, 1)
        s1 = QSpinBox()
        s1.setRange(lo_lim, hi_lim)
        s1.setValue(lo_val)
        s1.setFixedSize(92, 30)
        s1.valueChanged.connect(self._persist_settings)
        s2 = QSpinBox()
        s2.setRange(lo_lim, hi_lim)
        s2.setValue(hi_val)
        s2.setFixedSize(92, 30)
        s2.valueChanged.connect(self._persist_settings)
        r.addWidget(s1)
        r.addWidget(QLabel("–"))
        r.addWidget(s2)
        lay.addLayout(r)
        return lbl, (s1, s2)

    def _add_pair_dspin(
        self, lay: QVBoxLayout, label: str, lo_val: float, hi_val: float, lo_lim: float, hi_lim: float
    ) -> tuple[QLabel, tuple[QDoubleSpinBox, QDoubleSpinBox]]:
        r = QHBoxLayout()
        lbl = QLabel(label)
        r.addWidget(lbl, 1)
        s1 = QDoubleSpinBox()
        s1.setLocale(QLocale.c())
        s1.setRange(lo_lim, hi_lim)
        s1.setDecimals(1)
        s1.setSingleStep(0.5)
        s1.setValue(lo_val)
        s1.setFixedSize(92, 30)
        s1.valueChanged.connect(self._persist_settings)
        s2 = QDoubleSpinBox()
        s2.setLocale(QLocale.c())
        s2.setRange(lo_lim, hi_lim)
        s2.setDecimals(1)
        s2.setSingleStep(0.5)
        s2.setValue(hi_val)
        s2.setFixedSize(92, 30)
        s2.valueChanged.connect(self._persist_settings)
        r.addWidget(s1)
        r.addWidget(QLabel("–"))
        r.addWidget(s2)
        lay.addLayout(r)
        return lbl, (s1, s2)

    # ------------------------------------------------------------------
    # Settings Persistence & i18n
    # ------------------------------------------------------------------
    def _apply_settings_to_ui(self) -> None:
        s = self._settings
        self.card_cov.setChecked(s.buy_cov)
        self.card_mys.setChecked(s.buy_mys)
        self.card_fb.setChecked(s.buy_fb)
        self.budget_edit.setText(str(s.skystone_budget))
        self.gold_limit_spin.setValue(s.max_gold_millions)
        self.max_min_edit.setText(str(s.max_duration_min))
        self.target_cov_spin.setValue(s.target_cov)
        self.target_mys_spin.setValue(s.target_mys)
        self.toggle_awake.setChecked(s.keep_screen_awake)
        self.toggle_breaks.setChecked(s.enable_human_breaks)
        self.toggle_notify.setChecked(s.notify_on_finish)
        self.toggle_sound.setChecked(s.play_sound)
        self.toggle_debug.setChecked(s.debug_log)

        spd_idx = self._speed_keys.index(s.speed_preset) if s.speed_preset in self._speed_keys else 1
        self.speed_group.button(spd_idx).setChecked(True)

        self.spread_slider.setValue(s.click_spread)
        self.thresh_spin.setValue(s.match_threshold)
        self.sp_min_sep.setValue(s.min_repeat_sep)
        self.sp_short_min[0].setValue(s.short_break_min)
        self.sp_short_min[1].setValue(s.short_break_max)
        self.sp_short_sec[0].setValue(s.short_break_sec_min)
        self.sp_short_sec[1].setValue(s.short_break_sec_max)
        self.sp_long_min[0].setValue(s.long_break_min)
        self.sp_long_min[1].setValue(s.long_break_max)
        self.sp_long_sec[0].setValue(s.long_break_sec_min)
        self.sp_long_sec[1].setValue(s.long_break_sec_max)

    def _collect_settings_from_ui(self) -> AppSettings:
        try:
            budget = max(0, int(self.budget_edit.text().strip() or "0"))
        except ValueError:
            budget = self._settings.skystone_budget
        try:
            dur = max(0, int(self.max_min_edit.text().strip() or "0"))
        except ValueError:
            dur = self._settings.max_duration_min
        spd_idx = max(0, self.speed_group.checkedId())
        return AppSettings(
            language=self._lang,
            window_query=self.win_combo.currentText().strip() or "Epic Seven",
            buy_cov=self.card_cov.isChecked(),
            buy_mys=self.card_mys.isChecked(),
            buy_fb=self.card_fb.isChecked(),
            skystone_budget=budget,
            max_gold_millions=round(float(self.gold_limit_spin.value()), 2),
            max_duration_min=dur,
            target_cov=int(self.target_cov_spin.value()),
            target_mys=int(self.target_mys_spin.value()),
            keep_screen_awake=self.toggle_awake.isChecked(),
            notify_on_finish=self.toggle_notify.isChecked(),
            play_sound=self.toggle_sound.isChecked(),
            debug_log=self.toggle_debug.isChecked(),
            speed_preset=self._speed_keys[spd_idx],
            enable_human_breaks=self.toggle_breaks.isChecked(),
            click_spread=int(self.spread_slider.value()),
            match_threshold=round(float(self.thresh_spin.value()), 2),
            short_break_min=int(self.sp_short_min[0].value()),
            short_break_max=int(self.sp_short_min[1].value()),
            short_break_sec_min=round(float(self.sp_short_sec[0].value()), 1),
            short_break_sec_max=round(float(self.sp_short_sec[1].value()), 1),
            long_break_min=int(self.sp_long_min[0].value()),
            long_break_max=int(self.sp_long_min[1].value()),
            long_break_sec_min=round(float(self.sp_long_sec[0].value()), 1),
            long_break_sec_max=round(float(self.sp_long_sec[1].value()), 1),
            min_repeat_sep=int(self.sp_min_sep.value()),
        )

    def _persist_settings(self, *_args) -> None:
        if self._loading_ui:
            return
        self._settings = self._collect_settings_from_ui()
        save_settings(DATA_DIR, self._settings)

    def _toggle_language(self) -> None:
        self._lang = "en" if self._lang == "vi" else "vi"
        self._apply_translations()
        self._update_permission_status()
        self._update_budget_hint()
        self._update_stats_ui(self._last_stats)
        self._load_csv_history()
        self._persist_settings()

    def _apply_translations(self) -> None:
        self.setWindowTitle(self._tr("win_title"))
        self.header_title_lbl.setText(self._tr("header_title"))
        self.btn_lang.setText("🌐 VI" if self._lang == "vi" else "🌐 EN")

        self.lbl_game_win.setText(self._tr("game_window"))
        self.btn_reload.setText(self._tr("btn_reload_win"))
        self.btn_dry.setText(self._tr("btn_dry_run"))
        self.btn_sr.setText(self._tr("btn_open_sr"))
        self.btn_ax.setText(self._tr("btn_open_ax"))

        tab_keys = ["tab_main", "tab_settings", "tab_history"]
        for btn, k in zip(self.tab_btns, tab_keys):
            btn.setText(self._tr(k))

        self.sec_items_lbl.setText(self._tr("sec_items"))
        self.card_cov.setLabels(self._tr("item_cov_title"), self._tr("item_cov_sub"))
        self.card_mys.setLabels(self._tr("item_mys_title"), self._tr("item_mys_sub"))
        self.card_fb.setLabels(self._tr("item_fb_title"), self._tr("item_fb_sub"))

        self.sec_cfg_lbl.setText(self._tr("sec_config"))
        self.lbl_budget.setText(self._tr("lbl_budget"))
        self.lbl_gold_limit.setText(self._tr("lbl_gold_limit"))
        self.lbl_gold_limit.setToolTip(self._tr("hint_gold_limit"))
        self.lbl_gold_unit.setText(self._tr("unit_gold_m"))
        self.lbl_max_dur.setText(self._tr("lbl_max_dur"))
        self.lbl_max_dur.setToolTip(self._tr("hint_max_dur"))
        self.lbl_min_unit.setText(self._tr("unit_min"))

        self.lbl_speed.setText(self._tr("lbl_speed"))
        self._update_speed_labels(max(0, self.speed_group.checkedId()))
        self.lbl_targets.setText(self._tr("lbl_targets"))
        self.lbl_targets.setToolTip(self._tr("tooltip_targets"))
        self.target_cov_spin.setToolTip(self._tr("tooltip_targets"))
        self.target_mys_spin.setToolTip(self._tr("tooltip_targets"))
        self.lbl_keep_awake.setText(self._tr("lbl_keep_awake"))
        self.lbl_human_breaks.setText(self._tr("lbl_human_breaks"))
        self.lbl_notify.setText(self._tr("lbl_notify"))

        self.sec_stat_lbl.setText(self._tr("sec_stats"))
        self.lbl_stat_ref.setText(self._tr("stat_refresh"))
        self.lbl_stat_ss.setText(self._tr("stat_ss"))
        self.lbl_stat_gold.setText(self._tr("stat_gold"))
        self.lbl_stat_elapsed.setText(self._tr("stat_elapsed"))
        self.lbl_stat_cov.setText(self._tr("stat_cov"))
        self.lbl_stat_mys.setText(self._tr("stat_mys"))
        self.lbl_stat_fb.setText(self._tr("stat_fb"))

        self.btn_start.setText(self._tr("btn_start"))
        self.btn_pause.setText(self._tr("btn_resume") if self.engine.is_paused else self._tr("btn_pause"))
        self.btn_stop.setText(self._tr("btn_stop"))
        self.emerg_lbl.setText(self._tr("emerg_hint"))

        # Advanced tab
        self.adv_vision_hdr.setText(self._tr("adv_vision_hdr"))
        self.adv_vision_desc.setText(self._tr("adv_vision_desc"))
        self.lbl_spread.setText(self._tr("lbl_spread"))
        self._on_spread_change(self.spread_slider.value())
        self.lbl_threshold.setText(self._tr("lbl_threshold"))
        self.lbl_min_sep.setText(self._tr("lbl_min_sep"))
        self.adv_breaks_hdr.setText(self._tr("adv_breaks_hdr"))
        self.adv_breaks_desc.setText(self._tr("adv_breaks_desc"))
        self.lbl_short_int.setText(self._tr("lbl_short_int"))
        self.lbl_short_dur.setText(self._tr("lbl_short_dur"))
        self.lbl_long_int.setText(self._tr("lbl_long_int"))
        self.lbl_long_dur.setText(self._tr("lbl_long_dur"))
        self.adv_misc_hdr.setText(self._tr("adv_misc_hdr"))
        self.lbl_play_sound.setText(self._tr("lbl_play_sound"))
        self.lbl_debug_log.setText(self._tr("lbl_debug_log"))
        self.btn_reset_def.setText(self._tr("btn_reset_defaults"))

        # History tab
        self.hist_title_lbl.setText(self._tr("hist_title"))
        self.btn_hist_ref.setText(self._tr("btn_hist_reload"))
        self.btn_hist_csv.setText(self._tr("btn_hist_csv"))
        self.btn_hist_open.setText(self._tr("btn_hist_folder"))
        self.btn_hist_clear.setText(self._tr("btn_hist_clear"))
        self.sum_lbl_sess.setText(self._tr("sum_sessions"))
        self.sum_lbl_ss.setText(self._tr("sum_ss"))
        self.sum_lbl_gold.setText(self._tr("sum_gold"))
        self.sum_lbl_cov.setText(self._tr("sum_cov"))
        self.sum_lbl_mys.setText(self._tr("sum_mys"))
        self.lbl_full_log.setText(self._tr("lbl_full_log"))
        headers = STRINGS[self._lang]["tbl_headers"]
        self.hist_table.setHorizontalHeaderLabels(headers)

        if not self.engine.is_running and not self._dry_running:
            self._set_status_pill(self._tr("status_ready"), "#4ADE80", "rgba(34, 197, 94, 0.14)", "rgba(34, 197, 94, 0.35)")

    # ------------------------------------------------------------------
    # Handlers & Logic
    # ------------------------------------------------------------------
    def _set_controls_locked(self, locked: bool) -> None:
        for w in self._lockable_widgets:
            w.setEnabled(not locked)

    def _on_tab_changed(self, idx: int) -> None:
        self.pages.setCurrentIndex(idx)
        if idx == 2:
            self._load_csv_history()

    def _on_speed_clicked(self, active_id: int) -> None:
        self._update_speed_labels(active_id)
        self._persist_settings()

    def _update_speed_labels(self, active_id: int) -> None:
        names = [self._tr("speed_safe"), self._tr("speed_balanced"), self._tr("speed_fast")]
        for i, name in enumerate(names):
            btn = self.speed_group.button(i)
            btn.setText(f"● {name}" if i == active_id else name)

    def _apply_budget_preset(self, value: int) -> None:
        self.budget_edit.setText(str(value))
        self._update_budget_hint()
        self._persist_settings()

    def _on_spread_change(self, val: int) -> None:
        self.spread_val_lbl.setText(f"{val}%")
        if val < 55:
            desc = self._tr("spread_narrow")
        elif val < 72:
            desc = self._tr("spread_mid")
        else:
            desc = self._tr("spread_wide")
        self.spread_desc_lbl.setText(desc)
        self._persist_settings()

    def _reset_antiban_defaults(self) -> None:
        self._loading_ui = True
        try:
            self.sp_short_min[0].setValue(15)
            self.sp_short_min[1].setValue(28)
            self.sp_short_sec[0].setValue(2.5)
            self.sp_short_sec[1].setValue(6.0)
            self.sp_long_min[0].setValue(55)
            self.sp_long_min[1].setValue(90)
            self.sp_long_sec[0].setValue(10.0)
            self.sp_long_sec[1].setValue(20.0)
            self.sp_min_sep.setValue(22)
            self.spread_slider.setValue(80)
            self.thresh_spin.setValue(0.72)
            self.toggle_breaks.setChecked(True)
            self.toggle_sound.setChecked(True)
            self.toggle_debug.setChecked(False)
            self.speed_group.button(1).setChecked(True)
            self._update_speed_labels(1)
            self._on_spread_change(80)
        finally:
            self._loading_ui = False
        self._persist_settings()
        self._append_log(self._tr("log_reset_defaults"))

    def _update_permission_status(self) -> None:
        sr_ok, ax_ok = check_macos_permissions()

        if sr_ok and ax_ok:
            self.perm_banner.setStyleSheet(
                "QFrame#PermBanner { background-color: rgba(34, 197, 94, 0.10); "
                "border: 1px solid rgba(34, 197, 94, 0.30); border-radius: 9px; }"
            )
            self.perm_lbl.setText(self._tr("perm_ok"))
            self.perm_lbl.setStyleSheet("color: #4ADE80; font-size: 11.5px; font-weight: 600;")
            self.btn_sr.hide()
            self.btn_ax.hide()
        else:
            missing = []
            if not sr_ok:
                missing.append("Screen Recording")
            if not ax_ok:
                missing.append("Accessibility")
            self.perm_banner.setStyleSheet(
                "QFrame#PermBanner { background-color: rgba(245, 158, 11, 0.13); "
                "border: 1px solid rgba(245, 158, 11, 0.38); border-radius: 9px; }"
            )
            self.perm_lbl.setText(self._tr("perm_missing", missing=" & ".join(missing)))
            self.perm_lbl.setStyleSheet("color: #FBBF24; font-size: 11.5px; font-weight: 600;")
            self.btn_sr.setVisible(not sr_ok)
            self.btn_ax.setVisible(not ax_ok)

    def _ensure_permissions_or_warn(self, require_ax: bool = True) -> bool:
        sr_ok, ax_ok = check_macos_permissions()
        missing = []
        if not sr_ok:
            missing.append("Screen Recording")
        if require_ax and not ax_ok:
            missing.append("Accessibility")
        if missing:
            self._update_permission_status()
            QMessageBox.warning(
                self,
                self._tr("dlg_perm_title"),
                self._tr("dlg_perm_body", missing=" & ".join(missing)),
            )
            return False
        return True

    def _open_screen_recording_settings(self) -> None:
        try:
            Quartz.CGRequestScreenCaptureAccess()
            Quartz.CGWindowListCreateImage(
                Quartz.CGRectMake(0, 0, 1, 1),
                Quartz.kCGWindowListOptionOnScreenOnly,
                Quartz.kCGNullWindowID,
                Quartz.kCGWindowImageDefault,
            )
        except Exception:
            pass
        subprocess.run(
            ["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"],
            check=False,
        )

    def _open_accessibility_settings(self) -> None:
        try:
            opts = {ApplicationServices.kAXTrustedCheckOptionPrompt: True}
            ApplicationServices.AXIsProcessTrustedWithOptions(opts)
        except Exception:
            pass
        subprocess.run(
            ["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"],
            check=False,
        )

    def _refresh_windows(self) -> None:
        self.windows = list_macos_windows()
        labels = [w.display_label for w in self.windows]
        cur = self.win_combo.currentText().strip() or self._settings.window_query
        self.win_combo.blockSignals(True)
        self.win_combo.clear()
        self.win_combo.addItems(labels)
        selected = None
        for lbl in labels:
            if "epic seven" in lbl.lower():
                selected = lbl
                break
        if selected:
            self.win_combo.setCurrentText(selected)
            self._append_log(self._tr("log_win_detected", win=selected))
        elif cur and cur in labels:
            self.win_combo.setCurrentText(cur)
        elif labels:
            self.win_combo.setCurrentText(labels[0])
        elif cur:
            self.win_combo.setCurrentText(cur)
        self.win_combo.blockSignals(False)

    def _update_budget_hint(self) -> None:
        raw_str = self.budget_edit.text().strip()
        if raw_str == "":
            self.budget_hint_lbl.setText(self._tr("hint_budget_inf"))
            self.budget_hint_lbl.setStyleSheet("color: #8B93A5; font-size: 10.5px;")
            return
        try:
            raw = int(raw_str)
        except ValueError:
            self.budget_hint_lbl.setText(self._tr("hint_budget_err_int"))
            self.budget_hint_lbl.setStyleSheet("color: #F87171; font-size: 10.5px;")
            return

        if raw < 0:
            self.budget_hint_lbl.setText(self._tr("hint_budget_err_neg"))
            self.budget_hint_lbl.setStyleSheet("color: #F87171; font-size: 10.5px;")
        elif raw == 0:
            self.budget_hint_lbl.setText(self._tr("hint_budget_inf"))
            self.budget_hint_lbl.setStyleSheet("color: #8B93A5; font-size: 10.5px;")
            if not self.engine.is_running:
                self._active_budget = 0
                self.ss_stat_bar.setRange(0, 1)
                self.ss_stat_bar.setValue(0)
                self.val_ss.setText("0 / ∞")
        elif raw < 3:
            self.budget_hint_lbl.setText(self._tr("hint_budget_min"))
            self.budget_hint_lbl.setStyleSheet("color: #FBBF24; font-size: 10.5px;")
        elif raw % 3 != 0:
            fl = (raw // 3) * 3
            self.budget_hint_lbl.setText(self._tr("hint_budget_round", fl=fl, cnt=fl // 3))
            self.budget_hint_lbl.setStyleSheet("color: #FBBF24; font-size: 10.5px;")
            if not self.engine.is_running:
                self._active_budget = fl
                self.ss_stat_bar.setRange(0, max(1, fl))
                self.ss_stat_bar.setValue(0)
                self.val_ss.setText(f"0 / {fl:,}")
        else:
            self.budget_hint_lbl.setText(self._tr("hint_budget_ok", cnt=raw // 3))
            self.budget_hint_lbl.setStyleSheet("color: #8B93A5; font-size: 10.5px;")
            if not self.engine.is_running:
                self._active_budget = raw
                self.ss_stat_bar.setRange(0, max(1, raw))
                self.ss_stat_bar.setValue(0)
                self.val_ss.setText(f"0 / {raw:,}")

    def _on_budget_commit(self) -> None:
        try:
            self._normalize_budget_field(log_change=False)
        except ValueError:
            pass
        self._persist_settings()

    def _normalize_budget_field(self, log_change: bool = False) -> int:
        raw_str = self.budget_edit.text().strip() or "0"
        try:
            raw = int(raw_str)
        except ValueError:
            raise ValueError(self._tr("err_budget_int"))
        if raw < 0:
            raise ValueError(self._tr("err_budget_int"))
        if raw == 0:
            self.budget_edit.setText("0")
            return 0
        if raw < 3:
            raise ValueError(self._tr("err_budget_min"))
        floored = (raw // 3) * 3
        if floored != raw:
            self.budget_edit.setText(str(floored))
            if log_change:
                self._append_log(self._tr("log_budget_round", raw=raw, floored=floored, cnt=floored // 3))
        return floored

    def _build_config(self) -> RunConfig:
        enabled = []
        if self.card_cov.isChecked():
            enabled.append("cov")
        if self.card_mys.isChecked():
            enabled.append("mys")
        if self.card_fb.isChecked():
            enabled.append("fb")
        if not enabled:
            raise ValueError(self._tr("err_no_items"))

        budget = self._normalize_budget_field(log_change=True)
        try:
            max_min = max(0, int(self.max_min_edit.text().strip() or "0"))
        except ValueError:
            raise ValueError(self._tr("err_dur_int"))

        max_gold = int(round(float(self.gold_limit_spin.value()) * 1_000_000))
        spd_idx = max(0, self.speed_group.checkedId())
        s_lo, s_hi = sorted([self.sp_short_min[0].value(), self.sp_short_min[1].value()])
        ss_lo, ss_hi = sorted([self.sp_short_sec[0].value(), self.sp_short_sec[1].value()])
        l_lo, l_hi = sorted([self.sp_long_min[0].value(), self.sp_long_min[1].value()])
        ls_lo, ls_hi = sorted([self.sp_long_sec[0].value(), self.sp_long_sec[1].value()])

        hum_cfg = HumanizeConfig(
            click_spread=self.spread_slider.value() / 100.0,
            min_repeat_sep_ratio=self.sp_min_sep.value() / 100.0,
            speed_preset=self._speed_keys[spd_idx],
            enable_human_breaks=self.toggle_breaks.isChecked(),
            short_break_range=(s_lo, s_hi),
            short_break_sec=(ss_lo, ss_hi),
            long_break_range=(l_lo, l_hi),
            long_break_sec=(ls_lo, ls_hi),
        )
        return RunConfig(
            window_query=self.win_combo.currentText().strip() or "Epic Seven",
            enabled_items=enabled,
            skystone_budget=budget,
            max_gold_budget=max_gold,
            max_duration_min=max_min,
            target_cov=int(self.target_cov_spin.value()),
            target_mys=int(self.target_mys_spin.value()),
            match_threshold=float(self.thresh_spin.value()),
            keep_screen_awake=self.toggle_awake.isChecked(),
            notify_on_finish=self.toggle_notify.isChecked(),
            play_sound=self.toggle_sound.isChecked(),
            debug_log=self.toggle_debug.isChecked(),
            language=self._lang,
            humanize=hum_cfg,
        )

    def _on_dry_run(self) -> None:
        if self.engine.is_running or self._dry_running:
            return
        if not self._ensure_permissions_or_warn(require_ax=False):
            return
        try:
            cfg = self._build_config()
        except ValueError as err:
            QMessageBox.warning(self, self._tr("dlg_invalid_cfg"), str(err))
            return

        self._dry_running = True
        self.btn_dry.setEnabled(False)
        self.btn_start.setEnabled(False)
        self._set_status_pill(self._tr("status_dry_run"), "#38BDF8", "rgba(56, 189, 248, 0.14)", "rgba(56, 189, 248, 0.35)")
        self._append_log(self._tr("log_dry_start"))

        def _worker() -> None:
            ok, summary, img_path = self.engine.run_dry_preview(cfg)
            self.dry_run_signal.emit(ok, summary, img_path)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_dry_run_done(self, ok: bool, summary: str, img_path: object) -> None:
        self._dry_running = False
        self.btn_dry.setEnabled(True)
        self.btn_start.setEnabled(True)
        self._set_status_pill(self._tr("status_ready"), "#4ADE80", "rgba(34, 197, 94, 0.14)", "rgba(34, 197, 94, 0.35)")
        self._append_log(("✅ " if ok else "❌ ") + summary)
        if not ok:
            QMessageBox.critical(self, self._tr("dlg_dry_fail"), summary)
            return
        if isinstance(img_path, str) and os.path.isfile(img_path):
            dlg = PreviewDialog(img_path, summary, self._lang, self)
            dlg.exec()

    def _on_start(self) -> None:
        if self.engine.is_running or self._dry_running:
            return
        if not self._ensure_permissions_or_warn(require_ax=True):
            return
        try:
            cfg = self._build_config()
        except ValueError as err:
            QMessageBox.warning(self, self._tr("dlg_invalid_cfg"), str(err))
            return

        self._persist_settings()
        self._active_budget = cfg.skystone_budget
        self._set_controls_locked(True)
        self.btn_start.setEnabled(False)
        self.btn_pause.setEnabled(True)
        self.btn_pause.setText(self._tr("btn_pause"))
        self.btn_stop.setEnabled(True)
        self._set_status_pill(self._tr("status_running"), "#FBBF24", "rgba(245, 158, 11, 0.14)", "rgba(245, 158, 11, 0.40)")
        gold_txt = f"{cfg.max_gold_budget:,}" if cfg.max_gold_budget > 0 else self._tr("unlimited")
        self._append_log(
            self._tr(
                "log_start",
                speed=cfg.humanize.speed_preset,
                budget=f"{cfg.skystone_budget:,}" if cfg.skystone_budget > 0 else self._tr("unlimited"),
                gold=gold_txt,
            )
        )
        self.engine.start(cfg)

    def _on_pause_resume(self) -> None:
        if not self.engine.is_running:
            return
        now_paused = self.engine.toggle_pause()
        if now_paused:
            self.btn_pause.setText(self._tr("btn_resume"))
            self._set_status_pill(self._tr("status_paused"), "#38BDF8", "rgba(56, 189, 248, 0.14)", "rgba(56, 189, 248, 0.38)")
            self._append_log(self._tr("log_paused"))
        else:
            self.btn_pause.setText(self._tr("btn_pause"))
            self._set_status_pill(self._tr("status_running"), "#FBBF24", "rgba(245, 158, 11, 0.14)", "rgba(245, 158, 11, 0.40)")
            self._append_log(self._tr("log_resumed"))

    def _on_stop(self) -> None:
        if self.engine.is_running:
            self._append_log(self._tr("log_stop_sent"))
            self.engine.stop()

    def _set_status_pill(self, text: str, fg: str, bg: str, border: str) -> None:
        self.status_pill.setText(text)
        self.status_pill.setStyleSheet(
            f"background-color: {bg}; color: {fg}; border: 1px solid {border}; "
            "border-radius: 12px; padding: 4px 12px; font-size: 11px; font-weight: 700;"
        )

    def _append_log(self, line: str) -> None:
        self.log_console.appendPlainText(line)
        self.full_log_console.appendPlainText(line)

    def _tick_clock(self) -> None:
        if self.engine.is_running:
            secs = self._last_stats.elapsed_seconds
            h, rem = divmod(secs, 3600)
            m, s = divmod(rem, 60)
            self.val_elapsed.setText(f"{h:02d}:{m:02d}:{s:02d}")

    def _update_stats_ui(self, stats: SessionStats) -> None:
        self._last_stats = stats
        self.val_refreshes.setText(f"{stats.refresh_count:,}")
        self.val_gold.setText(f"{stats.gold_spent:,} Gold")

        bud = self._active_budget
        if bud > 0:
            self.val_ss.setText(f"{stats.skystone_spent:,} / {bud:,}")
            self.ss_stat_bar.setRange(0, bud)
            self.ss_stat_bar.setValue(min(bud, stats.skystone_spent))
        else:
            self.val_ss.setText(f"{stats.skystone_spent:,} / ∞")
            self.ss_stat_bar.setRange(0, 1)
            self.ss_stat_bar.setValue(0)

        # Quantities: Covenant x5, Mystic x50, Friendship Bookmark x50
        cov_qty = stats.item_counts.get("cov", 0) * 5
        cov_avg = stats.avg_ss_per("cov")
        self.val_cov.setText(f"{cov_qty:,}")
        self.tb_cov.setText(self._tr("avg_cov", avg=cov_avg) if cov_avg else self._tr("avg_none"))

        mys_qty = stats.item_counts.get("mys", 0) * 50
        mys_avg = stats.avg_ss_per("mys")
        self.val_mys.setText(f"{mys_qty:,}")
        self.tb_mys.setText(self._tr("avg_mys", avg=mys_avg) if mys_avg else self._tr("avg_none"))

        fb_qty = stats.item_counts.get("fb", 0) * 50
        fb_avg = stats.avg_ss_per("fb")
        self.val_fb.setText(f"{fb_qty:,}")
        self.tb_fb.setText(self._tr("avg_fb", avg=fb_avg) if fb_avg else self._tr("avg_none"))

        h, rem = divmod(stats.elapsed_seconds, 3600)
        m, s = divmod(rem, 60)
        self.val_elapsed.setText(f"{h:02d}:{m:02d}:{s:02d}")

        if self.engine.is_running:
            if self.engine.is_paused:
                self._set_status_pill(self._tr("status_paused"), "#38BDF8", "rgba(56, 189, 248, 0.14)", "rgba(56, 189, 248, 0.38)")
            else:
                self._set_status_pill(
                    f"●  {stats.status}",
                    "#FBBF24",
                    "rgba(245, 158, 11, 0.14)",
                    "rgba(245, 158, 11, 0.40)",
                )

    def _on_finish(self, reason: str) -> None:
        self._set_controls_locked(False)
        self.btn_start.setEnabled(True)
        self.btn_pause.setEnabled(False)
        self.btn_pause.setText(self._tr("btn_pause"))
        self.btn_stop.setEnabled(False)
        self._set_status_pill(self._tr("status_ready"), "#4ADE80", "rgba(34, 197, 94, 0.14)", "rgba(34, 197, 94, 0.35)")
        self._append_log(self._tr("log_finished", reason=reason))
        self._load_csv_history()

    def _load_csv_history(self) -> None:
        csv_path = os.path.join(DATA_DIR, "refresh_history_mac.csv")
        self.hist_table.setRowCount(0)
        total_sessions = 0
        total_ss = 0
        total_gold = 0
        total_cov_buys = 0
        total_mys_buys = 0

        if os.path.isfile(csv_path):
            try:
                with open(csv_path, "r", encoding="utf-8") as f:
                    rows = list(csv.reader(f))
                if len(rows) > 1:
                    all_data = [r for r in rows[1:] if len(r) >= 8]
                    total_sessions = len(all_data)
                    for row in all_data:
                        try:
                            total_ss += int(row[3])
                            total_gold += int(row[4])
                            total_cov_buys += int(row[5])
                            total_mys_buys += int(row[6])
                        except ValueError:
                            pass

                    recent = list(reversed(all_data))[:150]
                    self.hist_table.setRowCount(len(recent))
                    for r_idx, row in enumerate(recent):
                        vals = [
                            row[0],
                            row[1],
                            row[2],
                            f"{int(row[3]):,}",
                            f"{int(row[4]):,}",
                            f"{int(row[5]) * 5:,}",
                            f"{int(row[6]) * 50:,}",
                            f"{int(row[7]) * 50:,}",
                        ]
                        for c_idx, txt in enumerate(vals):
                            item = QTableWidgetItem(txt)
                            item.setTextAlignment(Qt.AlignCenter if c_idx >= 1 else (Qt.AlignVCenter | Qt.AlignLeft))
                            self.hist_table.setItem(r_idx, c_idx, item)
            except Exception:
                pass

        # Update All-Time Summary cards
        self.sum_val_sess.setText(f"{total_sessions:,}")
        self.sum_val_ss.setText(f"{total_ss:,} SS")
        gold_m = total_gold / 1_000_000.0
        self.sum_val_gold.setText(f"{gold_m:.1f}M" if total_gold >= 1_000_000 else f"{total_gold:,}")

        cov_qty = total_cov_buys * 5
        if total_cov_buys > 0:
            self.sum_val_cov.setText(f"{cov_qty:,} ({total_ss / total_cov_buys:.0f}/5)")
        else:
            self.sum_val_cov.setText("0")

        mys_qty = total_mys_buys * 50
        if total_mys_buys > 0:
            self.sum_val_mys.setText(f"{mys_qty:,} ({total_ss / total_mys_buys:.0f}/50)")
        else:
            self.sum_val_mys.setText("0")

    def _open_csv_file(self) -> None:
        csv_path = os.path.join(DATA_DIR, "refresh_history_mac.csv")
        if os.path.isfile(csv_path):
            subprocess.run(["open", csv_path], check=False)
        else:
            self._open_history_folder()

    def _open_history_folder(self) -> None:
        os.makedirs(DATA_DIR, exist_ok=True)
        subprocess.run(["open", DATA_DIR], check=False)

    def _clear_csv_history(self) -> None:
        csv_path = os.path.join(DATA_DIR, "refresh_history_mac.csv")
        if not os.path.isfile(csv_path):
            return
        reply = QMessageBox.question(
            self,
            self._tr("dlg_clear_title"),
            self._tr("dlg_clear_body"),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply == QMessageBox.Yes:
            try:
                os.remove(csv_path)
            except Exception:
                pass
            self._load_csv_history()
            self._append_log(self._tr("log_hist_cleared"))

    def closeEvent(self, event) -> None:
        self._persist_settings()
        if self.engine.is_running:
            self.engine.stop()
        super().closeEvent(event)


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("E7 Secret Shop Refresh")
    app.setStyleSheet(GLOBAL_QSS)
    icon_path = os.path.join(BASE_DIR, "mac_assets", "app_icon.png")
    if os.path.isfile(icon_path):
        app.setWindowIcon(QIcon(icon_path))

    win = E7MacWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
