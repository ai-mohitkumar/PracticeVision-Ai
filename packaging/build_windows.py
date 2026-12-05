"""Build script and release-integrity verifier for Windows PracticeVision AI bundles."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from generate_icon import create_app_icon

ROOT = Path(__file__).resolve().parent.parent

TARGETS: dict[str, Path] = {
    "desktop": ROOT / "packaging" / "PracticeVisionAI.spec",
    "web": ROOT / "packaging" / "PracticeVisionWeb.spec",
}

_FORBIDDEN_FILENAMES: frozenset[str] = frozenset(
    {
        ".env",
        ".env.production",
        "practicevision.db",
        "activation_session.dpapi",
        "auth_session.dpapi",
    }
)
_FORBIDDEN_SUFFIXES: tuple[str, ...] = (".db", ".sqlite", ".sqlite3", ".dpapi", ".log", ".key")
_TEXT_SCAN_SUFFIXES: frozenset[str] = frozenset(
    {".env", ".example", ".txt", ".json", ".js", ".html", ".css", ".yml", ".yaml", ".cfg", ".ini"}
)
_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"nvapi-[A-Za-z0-9_-]{16,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{25,}"),
    re.compile(r"sk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"hf_[A-Za-z0-9]{16,}"),
    re.compile(r"PV-[0-9A-F]{6}-[0-9A-F]{6}-[0-9A-F]{6}"),
)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def audit_bundle_for_secrets(dist_dir: Path) -> list[str]:
    """Scan built PyInstaller dist folders for disallowed artifacts or embedded secrets."""
    findings: list[str] = []
    bundle_dirs = [
        dist_dir / "PracticeVisionAI",
        dist_dir / "PracticeVisionWeb",
    ]
    for bundle in bundle_dirs:
        if not bundle.exists():
            continue
        for item in bundle.rglob("*"):
            if not item.is_file():
                continue
            rel = item.relative_to(dist_dir).as_posix()
            lower_name = item.name.lower()
            if lower_name in _FORBIDDEN_FILENAMES or any(
                lower_name.endswith(ext) for ext in _FORBIDDEN_SUFFIXES
            ):
                findings.append(f"Disallowed runtime artifact bundled: {rel}")
                continue
            if item.suffix.lower() in _TEXT_SCAN_SUFFIXES and item.stat().st_size <= 2_000_000:
                text = item.read_text(encoding="utf-8", errors="ignore")
                for pattern in _SECRET_PATTERNS:
                    if pattern.search(text):
                        findings.append(f"Potential secret literal matched in {rel}")
                        break
    return findings


def _resolve_source_commit(root: Path) -> str:
    """Return Git HEAD commit hash if inside a Git repository, else explicit untracked tag."""
    if not (root / ".git").exists():
        return "untracked-no-git-repo"
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "HEAD"],  # noqa: S607
            cwd=str(root),
            capture_output=True,
            text=True,
            check=True,
        )
        return proc.stdout.strip() or "untracked-no-git-repo"
    except Exception:
        return "untracked-no-git-repo"


def _resolve_pyinstaller_version() -> str:
    try:
        import PyInstaller

        return str(getattr(PyInstaller, "__version__", "unknown"))
    except Exception:
        return "unknown"


def write_release_manifest(dist_dir: Path, *, build_target: str = "all") -> Path:
    """Write SHA256SUMS.txt and reproducible release-manifest.json for Windows bundles."""
    from practicevision import __version__

    candidates = [
        dist_dir / "PracticeVisionAI" / "PracticeVisionAI.exe",
        dist_dir / "PracticeVisionWeb" / "PracticeVisionWeb.exe",
        dist_dir / "PracticeVisionAI-Standalone.exe",
        dist_dir / "PracticeVisionWeb-Standalone.exe",
    ]
    artifacts: list[dict[str, object]] = []
    checksum_lines: list[str] = []
    for exe in candidates:
        if exe.is_file():
            rel = exe.relative_to(dist_dir).as_posix()
            sha = _sha256_file(exe)
            artifacts.append(
                {
                    "relative_path": rel,
                    "size_bytes": exe.stat().st_size,
                    "sha256": sha,
                    "authenticode_signed": False,
                }
            )
            checksum_lines.append(f"{sha}  {rel}")

    checksum_path = dist_dir / "SHA256SUMS.txt"
    checksum_path.write_text("\n".join(checksum_lines) + ("\n" if checksum_lines else ""), "utf-8")

    lockfile = ROOT / "requirements-lock.txt"
    manifest_path = dist_dir / "release-manifest.json"
    manifest = {
        "app_name": "PracticeVision AI",
        "version": __version__,
        "source_commit": _resolve_source_commit(ROOT),
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "build_environment": {
            "os": platform.platform(),
            "python_version": platform.python_version(),
            "pyinstaller_version": _resolve_pyinstaller_version(),
            "lockfile_sha256": _sha256_file(lockfile) if lockfile.is_file() else None,
            "build_target": build_target,
        },
        "ocr_distribution_strategy": ("hybrid-external-tesseract-plus-authenticated-backend-ocr"),
        "authenticode_signed": False,
        "signing_note": (
            "Unsigned Windows PyInstaller distribution. SmartScreen warnings may appear on "
            "first run until signed with an OV/EV Authenticode certificate."
        ),
        "artifacts": artifacts,
    }
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest_path


def verify_release_artifacts(dist_dir: Path) -> bool:
    """Verify release manifest checksums and confirm zero secrets were packaged."""
    findings = audit_bundle_for_secrets(dist_dir)
    if findings:
        for item in findings:
            print(f"[SECURITY ERROR] {item}", file=sys.stderr)
        return False
    manifest_path = dist_dir / "release-manifest.json"
    if not manifest_path.is_file():
        print(f"Missing release manifest: {manifest_path}", file=sys.stderr)
        return False
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    for entry in data.get("artifacts", []):
        target = dist_dir / str(entry["relative_path"])
        if not target.is_file() or _sha256_file(target) != entry["sha256"]:
            print(f"Checksum mismatch for {entry.get('relative_path')}", file=sys.stderr)
            return False
    return True


def build_spec(spec_path: Path, *, onefile: bool = False) -> int:
    """Build a single PyInstaller spec relative to the project root."""
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        str(spec_path),
    ]
    env = os.environ.copy()
    env["PV_ONEFILE"] = "1" if onefile else "0"
    print("Running:", " ".join(cmd), f"(onefile={onefile})")
    return subprocess.call(cmd, cwd=str(ROOT), env=env)  # noqa: S603


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build Windows PyInstaller executables for PracticeVision AI.",
    )
    parser.add_argument(
        "--target",
        choices=("all", "desktop", "web"),
        default="all",
        help="Which executable bundle to build (default: all).",
    )
    parser.add_argument(
        "--onefile",
        action="store_true",
        help="Build single-file standalone executables instead of --onedir bundles.",
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Verify existing dist/ release manifest checksums and secret hygiene.",
    )
    args = parser.parse_args(argv)

    dist_dir = ROOT / "dist"
    if args.verify_only:
        return 0 if verify_release_artifacts(dist_dir) else 2

    icon_path = ROOT / "packaging" / "assets" / "practicevision.ico"
    create_app_icon(icon_path)

    selected = list(TARGETS.values()) if args.target == "all" else [TARGETS[args.target]]
    for spec in selected:
        rc = build_spec(spec, onefile=args.onefile)
        if rc != 0:
            return rc

    findings = audit_bundle_for_secrets(dist_dir)
    if findings:
        for item in findings:
            print(f"[SECURITY ERROR] {item}", file=sys.stderr)
        return 2

    manifest_path = write_release_manifest(dist_dir, build_target=args.target)
    print(f"Wrote release manifest and SHA256SUMS.txt in {manifest_path.parent}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
