#!/usr/bin/env python3
"""Deterministic repository guardrail checks.

Checks:
1. Fail if any ``install/upgrade/*.sql`` file contains top-level ``BEGIN``,
   ``COMMIT``, or ``ROLLBACK`` statements (ignoring comments, quoted literals,
   and dollar-quoted PL/pgSQL blocks such as ``DO $$ BEGIN ... END $$;``).
2. Flag non-bootstrap logic inside inline ``<script>`` tags in Jinja2
   templates (warns by default; fails with ``--strict-scripts``).
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
UPGRADE_SQL_DIR = REPO_ROOT / "install" / "upgrade"
TEMPLATES_DIR = REPO_ROOT / "histarchexplorer" / "templates"

FORBIDDEN_SQL_TX_RE = re.compile(r"\b(BEGIN|COMMIT|ROLLBACK)\b", re.IGNORECASE)
DOLLAR_TAG_RE = re.compile(r"\$[A-Za-z_][A-Za-z0-9_]*\$|\$\$")

SCRIPT_TAG_RE = re.compile(
    r"<script\b(?P<attrs>[^>]*)>(?P<body>.*?)</script\s*>",
    re.IGNORECASE | re.DOTALL,
)
SCRIPT_SRC_ATTR_RE = re.compile(r"\bsrc\s*=", re.IGNORECASE)
SCRIPT_TYPE_DATA_RE = re.compile(
    r"""\btype\s*=\s*["']?\s*application/(?:ld\+)?json\b""",
    re.IGNORECASE,
)

JINJA_COMMENT_RE = re.compile(r"\{#.*?#\}", re.DOTALL)
JS_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
JS_LINE_COMMENT_RE = re.compile(r"//[^\n]*")
JS_STRING_RE = re.compile(
    r"""'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*"|`(?:\\.|[^`\\])*`""",
    re.DOTALL,
)

INLINE_SCRIPT_MAX_LINES = 20
INLINE_SCRIPT_LOGIC_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("function declaration/expression", re.compile(r"\bfunction\b")),
    ("arrow function", re.compile(r"=>")),
    (
        "control flow",
        re.compile(r"\b(?:if|for|while|switch|try|catch)\s*\("),
    ),
    ("event listener", re.compile(r"\.addEventListener\s*\(")),
    ("network call", re.compile(r"\b(?:fetch\s*\(|XMLHttpRequest\b)")),
    (
        "DOM manipulation",
        re.compile(
            r"\bdocument\.(?:querySelector(?:All)?|getElementById|"
            r"getElementsBy\w+|createElement|body\b)"
        ),
    ),
)


@dataclass(frozen=True)
class Finding:
    path: Path
    line: int
    message: str


def strip_sql_non_code(sql: str) -> str:
    """Replace SQL comments, quoted strings/identifiers, and dollar-quoted
    bodies with spaces while preserving newlines for accurate line numbers.
    """
    out: list[str] = []
    i = 0
    n = len(sql)

    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""

        if ch == "-" and nxt == "-":
            end = sql.find("\n", i)
            if end == -1:
                out.append(" " * (n - i))
                break
            out.append(" " * (end - i) + "\n")
            i = end + 1
            continue

        if ch == "/" and nxt == "*":
            depth = 1
            out.append("  ")
            i += 2
            while i < n and depth > 0:
                if sql[i] == "/" and i + 1 < n and sql[i + 1] == "*":
                    depth += 1
                    out.append("  ")
                    i += 2
                elif sql[i] == "*" and i + 1 < n and sql[i + 1] == "/":
                    depth -= 1
                    out.append("  ")
                    i += 2
                else:
                    out.append("\n" if sql[i] == "\n" else " ")
                    i += 1
            continue

        if ch in ("'", '"'):
            quote = ch
            out.append(" ")
            i += 1
            while i < n:
                if sql[i] == quote:
                    out.append(" ")
                    if i + 1 < n and sql[i + 1] == quote:
                        out.append(" ")
                        i += 2
                        continue
                    i += 1
                    break
                out.append("\n" if sql[i] == "\n" else " ")
                i += 1
            continue

        if ch == "$":
            tag_match = DOLLAR_TAG_RE.match(sql, i)
            if tag_match:
                tag = tag_match.group(0)
                close_idx = sql.find(tag, tag_match.end())
                if close_idx != -1:
                    span_end = close_idx + len(tag)
                    segment = sql[i:span_end]
                    out.append(
                        "".join("\n" if c == "\n" else " " for c in segment)
                    )
                    i = span_end
                    continue

        out.append(ch)
        i += 1

    return "".join(out)


def check_sql_files(paths: Iterable[Path]) -> list[Finding]:
    """Return findings for forbidden transaction keywords in SQL files."""
    findings: list[Finding] = []
    for path in sorted(paths):
        raw = path.read_text(encoding="utf-8")
        cleaned = strip_sql_non_code(raw)
        for match in FORBIDDEN_SQL_TX_RE.finditer(cleaned):
            line = cleaned.count("\n", 0, match.start()) + 1
            keyword = match.group(1).upper()
            findings.append(
                Finding(
                    path=path,
                    line=line,
                    message=(
                        f"forbidden transaction keyword '{keyword}' "
                        "(upgrade runner manages transactions)"
                    ),
                )
            )
    return findings


def strip_inline_js_noise(body: str) -> str:
    """Remove Jinja comments, JS comments, and JS string literals."""
    text = JINJA_COMMENT_RE.sub(
        lambda m: "\n" * m.group(0).count("\n"),
        body,
    )
    text = JS_BLOCK_COMMENT_RE.sub(
        lambda m: "\n" * m.group(0).count("\n"),
        text,
    )
    text = JS_LINE_COMMENT_RE.sub("", text)
    text = JS_STRING_RE.sub("''", text)
    return text


def check_template_scripts(paths: Iterable[Path]) -> list[Finding]:
    """Return findings for non-bootstrap logic in inline <script> tags."""
    findings: list[Finding] = []
    for path in sorted(paths):
        raw = path.read_text(encoding="utf-8")
        for match in SCRIPT_TAG_RE.finditer(raw):
            attrs = match.group("attrs")
            if SCRIPT_SRC_ATTR_RE.search(attrs):
                continue
            if SCRIPT_TYPE_DATA_RE.search(attrs):
                continue

            body = match.group("body")
            line = raw.count("\n", 0, match.start()) + 1
            cleaned = strip_inline_js_noise(body)
            non_empty_lines = sum(
                1 for entry in cleaned.splitlines() if entry.strip()
            )

            reasons: list[str] = []
            if non_empty_lines > INLINE_SCRIPT_MAX_LINES:
                reasons.append(f"{non_empty_lines} non-empty lines")
            for label, pattern in INLINE_SCRIPT_LOGIC_PATTERNS:
                if pattern.search(cleaned):
                    reasons.append(label)

            if reasons:
                detail = ", ".join(reasons)
                findings.append(
                    Finding(
                        path=path,
                        line=line,
                        message=(
                            f"non-bootstrap inline <script> ({detail}); "
                            "move logic to an external .js file"
                        ),
                    )
                )
    return findings


def format_path(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run deterministic repository guardrail checks."
    )
    parser.add_argument(
        "--strict-scripts",
        action="store_true",
        help="Exit non-zero on non-bootstrap inline <script> findings.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    sql_files = (
        list(UPGRADE_SQL_DIR.glob("*.sql")) if UPGRADE_SQL_DIR.is_dir() else []
    )
    template_files = (
        list(TEMPLATES_DIR.rglob("*.html")) if TEMPLATES_DIR.is_dir() else []
    )

    sql_findings = check_sql_files(sql_files)
    script_findings = check_template_scripts(template_files)

    for finding in sql_findings:
        print(
            f"[ERROR] {format_path(finding.path)}:{finding.line}: "
            f"{finding.message}"
        )

    script_level = "ERROR" if args.strict_scripts else "WARN"
    for finding in script_findings:
        print(
            f"[{script_level}] {format_path(finding.path)}:{finding.line}: "
            f"{finding.message}"
        )

    failed = bool(sql_findings) or (
        args.strict_scripts and bool(script_findings)
    )
    summary = (
        f"Guardrails checked {len(sql_files)} upgrade SQL file(s) and "
        f"{len(template_files)} template(s): "
        f"{len(sql_findings)} SQL error(s), "
        f"{len(script_findings)} inline <script> "
        f"{'error' if args.strict_scripts else 'warning'}(s)."
    )
    print(summary)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
