# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['E7SecretShopRefreshMac.py'],
    pathex=[],
    binaries=[],
    datas=[
        ('assets/cov.png', 'assets'),
        ('assets/mys.png', 'assets'),
        ('assets/fb.png', 'assets'),
        ('mac_assets', 'mac_assets'),
    ],
    hiddenimports=['Quartz', 'AppKit', 'ApplicationServices'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', 'pynput'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='E7 Secret Shop Refresh',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['mac_assets/AppIcon.icns'],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='E7 Secret Shop Refresh',
)
app = BUNDLE(
    coll,
    name='E7 Secret Shop Refresh.app',
    icon='mac_assets/AppIcon.icns',
    bundle_identifier='io.github.nohacc.e7-secret-shop-refresh',
    info_plist={
        'CFBundleShortVersionString': '1.0.0',
        'CFBundleVersion': '1.0.0',
        'NSHighResolutionCapable': True,
        'NSScreenCaptureUsageDescription': 'E7 Secret Shop Refresh needs Screen Recording permission to read items in the Epic Seven window.',
    },
)
