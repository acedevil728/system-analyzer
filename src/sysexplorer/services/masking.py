"""마스킹 규칙: Markdown 표(config/MASKING_RULES.md)로 관리, 파일 변경 시 자동 재로드."""
from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)


@dataclass
class MaskRule:
    name: str
    pattern: re.Pattern
    replacement: str


def _cells(line: str) -> list[str]:
    body = line.strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|") and not body.endswith("\\|"):
        body = body[:-1]
    cells = re.split(r"(?<!\\)\|", body)
    return [c.strip().replace("\\|", "|") for c in cells]


def _unwrap(cell: str) -> str:
    cell = cell.strip()
    if len(cell) >= 2 and cell.startswith("`") and cell.endswith("`"):
        return cell[1:-1]
    return cell


def parse_rules(markdown: str) -> tuple[list[MaskRule], list[str]]:
    rules: list[MaskRule] = []
    warnings: list[str] = []
    header: list[str] | None = None
    for line in markdown.splitlines():
        if not line.strip().startswith("|"):
            header = None if line.strip() else header
            continue
        cells = _cells(line)
        if header is None:
            if any("정규식" in c or c.lower() in ("regex", "pattern") for c in cells):
                header = [c.lower() for c in cells]
            continue
        if all(re.fullmatch(r":?-+:?", c) for c in cells if c):
            continue
        row = dict(zip(header, cells))
        name = row.get("이름") or row.get("name") or "?"
        pattern = _unwrap(row.get("정규식") or row.get("regex") or row.get("pattern") or "")
        repl = _unwrap(row.get("치환") or row.get("replacement") or "***")
        use = (row.get("사용") or row.get("사용 여부") or row.get("enabled") or "").strip().upper()
        if use not in ("Y", "YES", "TRUE", "O"):
            continue
        try:
            rules.append(MaskRule(name, re.compile(pattern), repl))
        except re.error as e:
            warnings.append(f"마스킹 규칙 '{name}' 정규식 오류로 건너뜀: {e}")
    return rules, warnings


class Masker:
    def __init__(self, rules_file: Path | None):
        self.path = Path(rules_file) if rules_file else None
        self._mtime: float | None = None
        self._rules: list[MaskRule] = []
        self.warnings: list[str] = []
        self._lock = threading.Lock()

    @property
    def rules(self) -> list[MaskRule]:
        self._reload_if_changed()
        return self._rules

    def _reload_if_changed(self) -> None:
        if not self.path or not self.path.exists():
            self._rules = []
            return
        mtime = self.path.stat().st_mtime
        if mtime == self._mtime:
            return
        with self._lock:
            self._rules, self.warnings = parse_rules(self.path.read_text(encoding="utf-8"))
            self._mtime = mtime
            for w in self.warnings:
                log.warning(w)

    def __call__(self, text: str) -> str:
        return self.apply(text)

    def apply(self, text: str) -> str:
        if not text:
            return text
        for r in self.rules:
            text = r.pattern.sub(r.replacement, text)
        return text
