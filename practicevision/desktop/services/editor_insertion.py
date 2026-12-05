"""Explicit, user-approved code insertion into local source files (never auto-executes)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from practicevision.core.exceptions import PracticeVisionError

ALLOWED_EDITOR_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".py",
        ".js",
        ".ts",
        ".tsx",
        ".jsx",
        ".java",
        ".cpp",
        ".cc",
        ".c",
        ".h",
        ".hpp",
        ".cs",
        ".go",
        ".rs",
        ".txt",
        ".md",
    }
)


@dataclass(frozen=True, slots=True)
class InsertionPlan:
    """Preview of an explicit code-insertion operation awaiting user confirmation."""

    target_path: Path
    mode: Literal["append", "replace", "prepend"]
    code_text: str
    line_count: int
    byte_count: int


@dataclass(frozen=True, slots=True)
class InsertionResult:
    """Outcome of a user-confirmed local code insertion."""

    written: bool
    target_path: Path
    mode: str
    bytes_written: int
    message: str


class EditorInsertionService:
    """Safely prepares and executes user-approved code insertion into local editor files."""

    @staticmethod
    def validate_target_path(target_path: Path | str) -> Path:
        path = Path(target_path).expanduser().resolve()
        suffix = path.suffix.lower()
        if suffix not in ALLOWED_EDITOR_EXTENSIONS:
            raise PracticeVisionError(
                f"Unsupported editor target extension '{suffix or '(none)'}'. "
                f"Allowed: {sorted(ALLOWED_EDITOR_EXTENSIONS)}",
                code="INVALID_EDITOR_TARGET",
            )
        if not path.parent.exists():
            raise PracticeVisionError(
                f"Target folder does not exist: {path.parent}",
                code="INVALID_EDITOR_TARGET",
            )
        return path

    def prepare_plan(
        self,
        *,
        target_path: Path | str,
        code_text: str,
        mode: Literal["append", "replace", "prepend"] = "append",
    ) -> InsertionPlan:
        cleaned_code = code_text.strip("\r\n")
        if not cleaned_code.strip():
            raise PracticeVisionError(
                "Generated code is empty; nothing to insert.",
                code="EMPTY_CODE",
            )
        resolved = self.validate_target_path(target_path)
        encoded = cleaned_code.encode("utf-8")
        return InsertionPlan(
            target_path=resolved,
            mode=mode,
            code_text=cleaned_code,
            line_count=len(cleaned_code.splitlines()),
            byte_count=len(encoded),
        )

    def execute_insertion(
        self,
        plan: InsertionPlan,
        *,
        user_confirmed: bool,
    ) -> InsertionResult:
        """Write code to the designated file only when explicitly confirmed by the user."""
        if not user_confirmed:
            return InsertionResult(
                written=False,
                target_path=plan.target_path,
                mode=plan.mode,
                bytes_written=0,
                message="Code insertion cancelled by user.",
            )

        existing = plan.target_path.read_text(encoding="utf-8") if plan.target_path.exists() else ""
        if plan.mode == "replace":
            updated = plan.code_text + "\n"
        elif plan.mode == "prepend":
            updated = plan.code_text + "\n\n" + existing if existing else plan.code_text + "\n"
        else:
            updated = (
                existing.rstrip("\n") + "\n\n" + plan.code_text + "\n"
                if existing.strip()
                else plan.code_text + "\n"
            )

        plan.target_path.write_text(updated, encoding="utf-8")
        return InsertionResult(
            written=True,
            target_path=plan.target_path,
            mode=plan.mode,
            bytes_written=len(updated.encode("utf-8")),
            message=f"Inserted {plan.line_count} line(s) into {plan.target_path.name}.",
        )
