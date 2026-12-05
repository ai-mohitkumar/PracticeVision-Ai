# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for PracticeVision AI Windows desktop executable."""

import os
from pathlib import Path

ONEFILE = os.environ.get("PV_ONEFILE", "0") == "1"
ROOT = Path(SPECPATH).resolve().parent
ICON_PATH = ROOT / "packaging" / "assets" / "practicevision.ico"
VERSION_FILE = ROOT / "packaging" / "version_info.txt"

datas = [
    (str(ROOT / ".env.example"), "."),
    (str(ICON_PATH), "assets"),
]

hiddenimports = [
    "practicevision.adapters.hitbullseye_practice",
    "practicevision.adapters.amcat_practice",
    "practicevision.adapters.cocubes_practice",
    "practicevision.adapters.generic_practice",
    "pydantic_settings",
]

a = Analysis(
    [str(ROOT / "practicevision" / "desktop" / "app.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["torch", "transformers", "paddlepaddle", "paddleocr", "pytest"],
    noarchive=False,
)

pyz = PYZ(a.pure)

if ONEFILE:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name="PracticeVisionAI-Standalone",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        upx_exclude=[],
        runtime_tmpdir=None,
        console=False,
        icon=str(ICON_PATH) if ICON_PATH.exists() else None,
        version=str(VERSION_FILE) if VERSION_FILE.exists() else None,
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name="PracticeVisionAI",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=False,
        icon=str(ICON_PATH) if ICON_PATH.exists() else None,
        version=str(VERSION_FILE) if VERSION_FILE.exists() else None,
    )

    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        name="PracticeVisionAI",
    )
