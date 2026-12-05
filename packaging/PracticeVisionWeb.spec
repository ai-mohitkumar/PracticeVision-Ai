# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for PracticeVision AI Web Dashboard + Local API executable."""

import os
from pathlib import Path

ONEFILE = os.environ.get("PV_ONEFILE", "0") == "1"
ROOT = Path(SPECPATH).resolve().parent
ICON_PATH = ROOT / "packaging" / "assets" / "practicevision.ico"
VERSION_FILE = ROOT / "packaging" / "version_info.txt"
WEB_ASSETS = ROOT / "practicevision" / "backend" / "web"

datas = [
    (str(ROOT / ".env.example"), "."),
    (str(ICON_PATH), "assets"),
    (str(WEB_ASSETS), "practicevision/backend/web"),
]

hiddenimports = [
    "practicevision.adapters.hitbullseye_practice",
    "practicevision.adapters.amcat_practice",
    "practicevision.adapters.cocubes_practice",
    "practicevision.adapters.generic_practice",
    "practicevision.ai.nvidia_provider",
    "practicevision.ai.openai_provider",
    "practicevision.ai.gemini_provider",
    "practicevision.ai.huggingface_provider",
    "pydantic_settings",
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "sqlalchemy.dialects.sqlite",
    "multipart",
    "python_multipart",
    "bcrypt",
    "jwt",
]

a = Analysis(
    [str(ROOT / "practicevision" / "web_launcher.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["PySide6", "shiboken6", "torch", "transformers", "paddlepaddle", "paddleocr", "pytest"],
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
        name="PracticeVisionWeb-Standalone",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        upx_exclude=[],
        runtime_tmpdir=None,
        console=True,
        icon=str(ICON_PATH) if ICON_PATH.exists() else None,
        version=str(VERSION_FILE) if VERSION_FILE.exists() else None,
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name="PracticeVisionWeb",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=True,
        icon=str(ICON_PATH) if ICON_PATH.exists() else None,
        version=str(VERSION_FILE) if VERSION_FILE.exists() else None,
    )

    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        name="PracticeVisionWeb",
    )
