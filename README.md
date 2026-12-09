# Epic Seven Secret Shop Refresh — macOS Native Edition

A native macOS desktop app (PySide6 + OpenCV + Quartz/AppKit) for automating **Garo's Secret Shop** refreshes in **Epic Seven** on macOS (Apple Silicon iPadOS app, PlayCover, emulators, or screen mirroring).

Built with Retina-safe capture, adaptive multi-scale template matching, anti-ban humanization, Safety Guards, Pause/Resume, budget & item target caps, live statistics, and bilingual **English / Vietnamese** UI.

---

## Key Features

- **Native macOS Dark UI (PySide6)** with instant **VI / EN** language switching and persistent settings (`settings.json`).
- **Smart 3-State Startup**:
  - Starts directly if already in Secret Shop.
  - Automatically clicks into Secret Shop from the Lobby.
  - Wakes hidden/idle Lobby UI before navigating to Secret Shop.
- **Accurate Retina-Safe Vision**:
  - Automatic macOS titlebar detection & HiDPI/Retina coordinate mapping.
  - Adaptive cached multi-scale OpenCV template matching (locks onto your window's exact scale to reduce CPU/battery usage).
  - Verifies **1/1 buyable (green)** vs **0/1 already bought (gray)** buttons so items are never double-clicked.
  - **Dry-Run Preview** captures a single frame and visualizes detected items and random click zones without clicking anything.
- **Anti-Ban Humanization**:
  - Curved cubic Bézier mouse movement with human easing & subtle hand tremor.
  - Wide safe randomized click zones inside buttons with minimum repeat-click separation.
  - Native macOS `kCGEventLeftMouseDragged` scrolling inside the safe text column (away from Buy buttons).
  - Configurable periodic short & long **Human Breaks** + `Safe` / `Balanced` / `Fast` speed presets.
- **Session Control & Safety Guards**:
  - **Skystone budget** (with quick presets `150`, `300`, `900`, `3,000`, `∞` and auto-rounding to multiples of 3).
  - **Max Gold cap**, **Max Session Duration**, and **Early Stop Item Targets** (Covenant / Mystic).
  - **Pause / Resume** without losing session stats or remaining budget, plus automatic game window re-focus.
  - **Emergency Stops**: global `ESC` key (thread-safe Quartz polling), Stop button, or PyAutoGUI fail-safe (flick cursor to top-left corner).
  - Stops automatically if the shop stops updating (out of Skystones), Buy confirmation disappears (out of Gold), or the game window closes/is obstructed.
  - Optional `caffeinate` display keep-awake and native **macOS Notification Center** alerts on finish/error.
- **History & All-Time Analytics**:
  - Automatically saves every session to CSV (`refresh_history_mac.csv`) and displays all-time totals and average Skystone cost per purchase.

---

## Requirements

- **macOS 13+** (Apple Silicon or Intel)
- **Python 3.10+** (when running from source)
- **Epic Seven** visible on screen (not minimized)
- Two macOS permissions granted in **System Settings → Privacy & Security**:
  1. **Screen Recording** — to read the Epic Seven window.
  2. **Accessibility** — to send humanized mouse clicks and scroll drags.

> [!NOTE]
> The app includes built-in permission indicators and one-click buttons to open the exact macOS Privacy panes. After toggling permissions on macOS, restart the app once if prompted.

---

## Quick Start

### Option 1: Run from Source (Recommended)

```bash
git clone https://github.com/Nohacc/e7-secret-shop-refresh-macos.git
cd e7-secret-shop-refresh-macos
chmod +x run_mac.command
./run_mac.command
```

Or manually in a virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-macos.txt
python E7SecretShopRefreshMac.py
```

### Option 2: Build a Standalone macOS `.app`

```bash
chmod +x scripts/create_local_cert.sh scripts/build_macos.sh

# (Optional, recommended once) Create a local self-signed certificate so macOS
# remembers Screen Recording & Accessibility permissions across future rebuilds:
./scripts/create_local_cert.sh

# Build (add --install to copy directly into /Applications):
./scripts/build_macos.sh --install
```

The standalone bundle is created at `dist/E7 Secret Shop Refresh.app` (and installed to `/Applications` when using `--install`).

> When running as a packaged `.app`, settings, logs, and CSV history are stored at:
> `~/Library/Application Support/E7SecretShopRefresh/`
>
> **Tip for developers / frequent updates:** Running via `./run_mac.command` (Option 1) attaches macOS permissions to Terminal, or creating the local certificate once (`./scripts/create_local_cert.sh`) keeps permissions intact every time you rebuild `.app`.

---

## Hướng dẫn nhanh (Tiếng Việt)

1. Mở **Epic Seven** trên macOS (ở Lobby hoặc mở sẵn **Secret Shop**).
2. Chạy `./run_mac.command` (hoặc mở `E7 Secret Shop Refresh.app` sau khi build).
3. Cấp đủ 2 quyền **Screen Recording** và **Accessibility** (app có nút mở thẳng đúng mục trong *System Settings*).
4. Bấm **Test nhận diện (Dry-Run)** để xác nhận khung xanh/vàng khớp chuẩn với các nút trong game (chế độ này không click chuột).
5. Chọn vật phẩm cần mua (`Covenant Bookmark x5`, `Mystic Medal x50`, `Friendship Bookmark x50`), đặt ngân sách Skystone / giới hạn Gold / mục tiêu vé, rồi bấm **Bắt đầu Auto Refresh**.
6. Dùng nút **Tạm dừng / Tiếp tục** khi cần dùng máy tạm, hoặc nhấn **ESC** / hất chuột vào góc trên-trái màn hình để dừng khẩn cấp.

---

## Feedback & Contributions

This project was built with **Antigravity**. If you have any suggestions, feature requests, or bug reports, please open an [Issue](https://github.com/Nohacc/e7-secret-shop-refresh-macos/issues) or submit a Pull Request — I will review and fix them!

*Dự án này do **Antigravity** thực hiện. Nếu bạn có đề xuất tính năng hoặc phát hiện lỗi, hãy góp ý và báo lỗi qua mục [Issues](https://github.com/Nohacc/e7-secret-shop-refresh-macos/issues) hoặc Pull Request, mình sẽ xem xét và sửa lại!*

---

## Disclaimer

This project is intended for educational and personal convenience purposes. Automation tools may violate the Terms of Service of Epic Seven — use at your own discretion.

## Credits & License

- Inspired by and originally derived from [Solunium/Epic-Seven-E7-Secret-Shop-Refresh](https://github.com/Solunium/Epic-Seven-E7-Secret-Shop-Refresh) (based on `sya1999`'s Windows tool).
- Built with **Antigravity** for macOS (native PySide6 UI, Quartz/AppKit window management, anti-ban humanization, and safety guards).
- Licensed under the **GNU General Public License v3.0** — see [LICENSE](LICENSE).
