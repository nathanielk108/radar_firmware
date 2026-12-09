# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path

project=Path(SPECPATH)

from PyInstaller.utils.hooks import collect_submodules

hiddenimports = ['pyvisa.ctwrapper', 'serial.tools.list_ports_windows']
hiddenimports += collect_submodules('pyvisa.resources')


a = Analysis(
    [str(project/'field_cart.py')],
    pathex=[],
    binaries=[],
    datas=[(str(project/'Outdoor operator card.html'), '.')],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['scipy', 'matplotlib', 'pytest', 'IPython', 'pandas', 'PyQt6', 'PySide6'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='FieldCart',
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
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='bin',
)
