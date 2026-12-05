"""Qt QSyntaxHighlighter for multi-language coding solutions in the editor & overlay."""

from __future__ import annotations

import re

from PySide6.QtGui import QColor, QFont, QSyntaxHighlighter, QTextCharFormat, QTextDocument

_KEYWORDS: tuple[str, ...] = (
    "and",
    "as",
    "async",
    "await",
    "break",
    "case",
    "catch",
    "class",
    "const",
    "continue",
    "def",
    "default",
    "do",
    "elif",
    "else",
    "enum",
    "except",
    "export",
    "false",
    "False",
    "finally",
    "for",
    "from",
    "fn",
    "func",
    "function",
    "if",
    "import",
    "in",
    "int",
    "interface",
    "let",
    "match",
    "none",
    "None",
    "null",
    "or",
    "pass",
    "private",
    "public",
    "raise",
    "return",
    "static",
    "struct",
    "switch",
    "true",
    "True",
    "try",
    "type",
    "var",
    "void",
    "while",
    "with",
    "yield",
)


class CodeSyntaxHighlighter(QSyntaxHighlighter):
    """Lightweight dark-friendly syntax highlighter without external runtime dependencies."""

    def __init__(self, document: QTextDocument) -> None:
        super().__init__(document)
        self._rules: list[tuple[re.Pattern[str], QTextCharFormat]] = []

        kw_fmt = QTextCharFormat()
        kw_fmt.setForeground(QColor("#ff7b72"))
        kw_fmt.setFontWeight(QFont.Weight.Bold)
        kw_pattern = r"\b(?:" + "|".join(_KEYWORDS) + r")\b"
        self._rules.append((re.compile(kw_pattern), kw_fmt))

        num_fmt = QTextCharFormat()
        num_fmt.setForeground(QColor("#79c0ff"))
        self._rules.append((re.compile(r"\b\d+(?:\.\d+)?\b"), num_fmt))

        str_fmt = QTextCharFormat()
        str_fmt.setForeground(QColor("#a5d6ff"))
        self._rules.append((re.compile(r'"[^"\\]*(?:\\.[^"\\]*)*"'), str_fmt))
        self._rules.append((re.compile(r"'[^'\\]*(?:\\.[^'\\]*)*'"), str_fmt))

        comment_fmt = QTextCharFormat()
        comment_fmt.setForeground(QColor("#8b949e"))
        comment_fmt.setFontItalic(True)
        self._rules.append((re.compile(r"#[^\n]*"), comment_fmt))
        self._rules.append((re.compile(r"//[^\n]*"), comment_fmt))

    def highlightBlock(self, text: str) -> None:  # noqa: N802
        for pattern, fmt in self._rules:
            for match in pattern.finditer(text):
                start, end = match.span()
                self.setFormat(start, end - start, fmt)
