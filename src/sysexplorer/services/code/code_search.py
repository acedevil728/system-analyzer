"""코드 텍스트 검색, 참조(usage) 찾기, 로그 문장 → 출력 위치 찾기.

- ripgrep(rg)이 있으면 UTF-8 / EUC-KR(CP949) 두 번 검색해 병합, 없으면 Python 스캔.
- Python 스캔은 디코딩 결과를 (경로, mtime) 기준으로 메모리 캐시한다.
"""
from __future__ import annotations

import fnmatch
import json
import re
import shutil
import subprocess
from collections import OrderedDict
from pathlib import Path

from sysexplorer.domain.models import CodeHit
from sysexplorer.services.code.text_io import SKIP_DIRS, SOURCE_EXTS, iter_source_files, read_text

READABLE_EXTS = SOURCE_EXTS | {".md", ".txt", ".json", ".csproj", ".sln", ".gradle", ".resx", ".settings"}

LOGGER_CALL_RE = re.compile(
    r"(?i)\b(?:_?log(?:ger)?|LOG(?:GER)?)\s*\.\s*(?:trace|debug|info|warn(?:ing)?|error|fatal|write\w*|log)\b"
    r"|\bConsole\.Write|\bSystem\.(?:out|err)\.print|\bthrow\s+new\b|\bTrace\.\w+|\bDebug\.\w+|\bconsole\.(?:log|error|warn)"
    r"|\bMessageBox\.Show|\balert\s*\("
)

_LOG_PREFIX_PATTERNS = [  # 앞에서부터 반복 제거
    re.compile(r"^\s*\[?\d{4}[-/.]\d{2}[-/.]\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?\]?"),
    re.compile(r"^\s*\[?(?:TRACE|DEBUG|INFO|WARN|WARNING|ERROR|FATAL|SEVERE)\]?\b"),
    re.compile(r"^\s*\[[^\]]{0,80}\]"),
    re.compile(r"^\s*\(?[\w$.-]+\)?\s+[-:|]\s+"),  # logger/클래스 이름 접두어 ("c.c.o.OrderDao - ")
    re.compile(r"^\s*\d+\s+"),  # pid
]
_VARIABLE_PATTERNS = [
    re.compile(r"\d{4}[-/.]\d{2}[-/.]\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?(?:[.,]\d+)?)?"),
    re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"),
    re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b"),
    re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"),
    re.compile(r"'[^']*'|\"[^\"]*\""),
    re.compile(r"\b[\w-]*\d[\w-]*\b"),  # 숫자를 포함한 토큰 (ID, 금액, 코드)
]


class CodeSearcher:
    def __init__(self, repo_paths: dict[str, Path], use_rg: bool | None = None, cache_chars: int = 200_000_000):
        self.repo_paths = {k: Path(v) for k, v in repo_paths.items()}
        self.rg = shutil.which("rg") if use_rg is not False else None
        self._cache: OrderedDict[tuple[str, float], list[str]] = OrderedDict()
        self._cache_chars = 0
        self._cache_limit = cache_chars

    # ------------------------------------------------------------------ 기본 검색
    def search(self, pattern: str, repos: list[str] | None = None, path_glob: str | None = None,
               regex: bool = False, max_results: int = 30, case_sensitive: bool = False) -> tuple[list[CodeHit], int]:
        """반환: (결과, 전체 매치 수 - max_results 를 넘으면 잘림 판단용)"""
        flags = 0 if case_sensitive else re.IGNORECASE
        try:
            rx = re.compile(pattern if regex else re.escape(pattern), flags)
        except re.error as e:
            raise ValueError(f"정규식 오류: {e}") from e
        targets = self._targets(repos)
        if self.rg:
            hits = self._rg_search(rx.pattern, targets, path_glob, case_sensitive)
        else:
            hits = self._py_search(rx, targets, path_glob)
        return hits[:max_results], len(hits)

    def _targets(self, repos: list[str] | None) -> dict[str, Path]:
        if not repos:
            return dict(self.repo_paths)
        unknown = [r for r in repos if r not in self.repo_paths]
        if unknown:
            raise ValueError(f"알 수 없는 repo: {', '.join(unknown)}. 사용 가능: {', '.join(self.repo_paths)}")
        return {r: self.repo_paths[r] for r in repos}

    def _py_search(self, rx: re.Pattern, targets: dict[str, Path], path_glob: str | None, limit: int = 2000) -> list[CodeHit]:
        hits: list[CodeHit] = []
        for repo, root in targets.items():
            if not root.exists():
                continue
            for rel, abs_path in iter_source_files(root):
                if path_glob and not _glob_match(rel, path_glob):
                    continue
                for no, line in enumerate(self._lines(abs_path), 1):
                    if rx.search(line):
                        hits.append(CodeHit(repo, rel, no, line.strip()[:300]))
                        if len(hits) >= limit:
                            return hits
        return hits

    def _rg_search(self, pattern: str, targets: dict[str, Path], path_glob: str | None, case_sensitive: bool) -> list[CodeHit]:
        seen: dict[tuple[str, str, int], CodeHit] = {}
        for enc in ("utf-8", "euc-kr"):
            for repo, root in targets.items():
                if not root.exists():
                    continue
                cmd = [self.rg, "--json", "-E", enc, "--max-columns", "400", "--max-count", "200"]
                if not case_sensitive:
                    cmd.append("-i")
                for d in SKIP_DIRS:
                    cmd += ["-g", f"!{d}/"]
                if path_glob:
                    cmd += ["-g", path_glob if "/" in path_glob or path_glob.startswith("*") else f"**/{path_glob}"]
                cmd += ["-e", pattern, str(root)]
                try:
                    proc = subprocess.run(cmd, capture_output=True, timeout=60)
                except (OSError, subprocess.TimeoutExpired):
                    proc = None
                if proc is None or proc.returncode == 2:  # rg 정규식 미지원(lookaround 등)·실행 오류 → Python 스캔
                    return self._py_search(re.compile(pattern, 0 if case_sensitive else re.I), targets, path_glob)
                out = proc.stdout.decode("utf-8", "replace")
                for raw in out.splitlines():
                    try:
                        ev = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    if ev.get("type") != "match":
                        continue
                    data = ev["data"]
                    rel = Path(data["path"]["text"]).resolve().relative_to(root.resolve()).as_posix()
                    key = (repo, rel, data["line_number"])
                    if key not in seen:
                        text = data["lines"].get("text", "")
                        seen[key] = CodeHit(repo, rel, data["line_number"], text.strip()[:300])
        return sorted(seen.values(), key=lambda h: (h.repo, h.path, h.line))

    def _lines(self, path: Path) -> list[str]:
        try:
            key = (str(path), path.stat().st_mtime)
        except OSError:
            return []
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        lines = read_text(path).split("\n")
        size = sum(len(l) for l in lines)
        self._cache[key] = lines
        self._cache_chars += size
        while self._cache_chars > self._cache_limit and self._cache:
            _, old = self._cache.popitem(last=False)
            self._cache_chars -= sum(len(l) for l in old)
        return lines

    # ------------------------------------------------------------------ 파일 읽기
    def read_file(self, repo: str, path: str, start: int = 1, end: int | None = None, max_lines: int = 400) -> tuple[list[str], int]:
        """반환: (start~end 줄 목록, 전체 줄 수). path traversal 방지."""
        root = self._targets([repo])[repo].resolve()
        target = (root / path).resolve()
        if root != target and root not in target.parents:
            raise ValueError("repo 밖의 경로는 읽을 수 없습니다.")
        rel_parts = target.relative_to(root).parts
        if any(p in SKIP_DIRS or p.startswith(".") for p in rel_parts[:-1]) or rel_parts[-1].startswith(".git"):
            raise ValueError("숨김/빌드/.git 경로는 읽을 수 없습니다.")
        if target.suffix.lower() not in READABLE_EXTS:
            raise ValueError(f"읽을 수 없는 파일 형식: {target.suffix or '(확장자 없음)'}")
        if not target.is_file():
            raise FileNotFoundError(f"파일 없음: {repo}:{path}")
        lines = self._lines(target)
        start = max(1, start)
        end = min(len(lines), end or start + max_lines - 1, start + max_lines - 1)
        return lines[start - 1: end], len(lines)

    # ------------------------------------------------------------------ 참조 찾기
    def find_usages(self, name: str, repos: list[str] | None = None, max_results: int = 30,
                    exclude: set[tuple[str, str, int]] | None = None) -> tuple[list[CodeHit], int]:
        """메서드/클래스/API 경로가 쓰인 곳. exclude: 정의 위치 (repo, path, line)."""
        if "/" in name:
            pattern = route_pattern(name)
        else:
            pattern = rf"(?<![\w$]){re.escape(name)}(?![\w$])"
        hits, total = self.search(pattern, repos, regex=True, max_results=max_results * 3, case_sensitive="/" not in name)
        exclude = exclude or set()
        hits = [h for h in hits if (h.repo, h.path, h.line) not in exclude and not _is_definition_line(h.text, name)]
        return hits[:max_results], max(0, total - (len(exclude)))

    # ------------------------------------------------------------------ 로그 출처
    def find_log_origin(self, log_text: str, repos: list[str] | None = None, max_results: int = 10) -> tuple[list[dict], list[str]]:
        frags = log_fragments(log_text)
        if not frags:
            return [], []
        scored: dict[tuple[str, str, int], dict] = {}
        for frag in frags[:6]:
            hits, _ = self.search(frag, repos, max_results=200)
            for h in hits:
                key = (h.repo, h.path, h.line)
                item = scored.setdefault(key, {"hit": h, "matched": [], "score": 0.0})
                item["matched"].append(frag)
                item["score"] += len(frag)
        for item in scored.values():
            if LOGGER_CALL_RE.search(item["hit"].text):
                item["score"] *= 1.5
            else:  # 다음 줄에 이어지는 로거 호출 (문자열이 여러 줄로 나뉜 경우)
                item["score"] *= 0.8
        ranked = sorted(scored.values(), key=lambda x: (-x["score"], x["hit"].repo, x["hit"].path, x["hit"].line))
        return ranked[:max_results], frags


def log_fragments(log_text: str, min_len: int = 4) -> list[str]:
    """로그 원문에서 가변부(시각·ID·숫자·따옴표 값 등)를 제거한 고정 문구 조각 (긴 순).

    긴 조각이 코드와 정확히 일치하지 않을 수 있으므로 문장부호 단위로 나눈 하위 조각도 함께 반환한다.
    """
    text = log_text.strip().split("\n")[0]
    changed = True
    while changed:  # 접두어(시각·레벨·[thread]·logger) 반복 제거
        changed = False
        for rx in _LOG_PREFIX_PATTERNS:
            new = rx.sub("", text, count=1)
            if new != text:
                text, changed = new, True
    for rx in _VARIABLE_PATTERNS:
        text = rx.sub("\x00", text)
    out: list[str] = []

    def keep(piece: str, need: int) -> None:
        piece = piece.strip(" \t,;|")
        if len(piece) >= need and re.search(r"[A-Za-z가-힣]", piece) and piece not in out:
            out.append(piece)

    pieces = text.split("\x00")
    for piece in pieces:
        keep(piece, min_len)
    for piece in pieces:
        for sub in re.split(r"[.,:;!?]\s+|\s+-\s+|\s*[=:]\s*$", piece):
            keep(sub, max(min_len, 6))
    return sorted(out, key=len, reverse=True)


def route_pattern(route: str) -> str:
    """'/api/v2/orders/{orderNo}/history' → 코드 내 다양한 표기와 매치되는 정규식."""
    segs = [s for s in route.strip().strip("/").split("/") if s]
    parts = []
    for s in segs:
        if re.fullmatch(r"\{[^}]*\}|:\w+", s):
            parts.append(r"(?:\$?\{[^}]*\}|[^/'\"`?\s]+)")
        else:
            parts.append(re.escape(s))
    return r"/?" + "/".join(parts) + r"(?![\w-])"


def _is_definition_line(text: str, name: str) -> bool:
    t = text.strip()
    if "/" in name:
        return bool(re.match(r"@(Get|Post|Put|Delete|Patch|Request)Mapping|\[(Route|Http\w+)", t))
    return bool(re.search(
        rf"^(?:(?:public|private|protected|internal|static|virtual|override|async|final|abstract|partial|sealed)\s+)+[\w<>\[\],.?\s]*\b{re.escape(name)}\s*\(",
        t,
    ) or re.search(rf"\b(class|interface|enum|record)\s+{re.escape(name)}\b", t))


def _glob_match(rel: str, pattern: str) -> bool:
    name = rel.rsplit("/", 1)[-1]
    return fnmatch.fnmatch(rel, pattern) or fnmatch.fnmatch(name, pattern) or fnmatch.fnmatch(rel, f"*/{pattern}")
