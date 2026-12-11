"""코드 내 SQL 문자열 정적 추출 (C# / Java).

동작 개요
1. 소스를 토큰화 (문자열 리터럴: 일반/verbatim/보간/raw/text block, 주석 제거).
2. 문장(statement) 단위로 순회하며 `if/else/for/while/switch` 블록의 조건을 스택으로 추적.
3. 같은 변수에 대한 SQL 대입(`sql = "SELECT..."`), 누적(`sql += ...`, `sql = sql + ...`),
   빌더(`sb.append(...)`, `sb.Append(...)`)를 한 쿼리의 조각(fragment) 목록으로 모은다.
   - base: 최초 대입, always: 무조건 누적, conditional: 조건부 누적(조건 원문 기록),
     unsafe: 리터럴이 아닌 값(변수·보간)을 연결 → 실행 시 선택 불가.
4. 변수에 담기지 않고 바로 쓰인 SQL 리터럴도 단일 base 조각 쿼리로 추출.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from sysexplorer.domain.models import SqlFragment, SqlQuery, Symbol

# 완결된 SQL 형태
SQL_STRICT_RE = re.compile(
    r"^\s*\(?\s*(?:select\b[\s\S]+?\bfrom\b|insert\s+(?:all\s+)?into\b|update\s+[\w.$#]+(?:\s+\w+)?\s+set\b"
    r"|delete\s+(?:from\s+)?[\w.$#]+|merge\s+into\b|with\s+\w+\s+as\s*\()",
    re.I,
)
# 빌더 시작 조각 ("SELECT A.COL1, A.COL2 " 처럼 FROM 이 다음 조각에 오는 경우)
SQL_HEAD_RE = re.compile(
    r"^\s*(?:select\s+(?:distinct\s+)?(?:\*|[\w$#]+\.[\w$#*]+|[\w$#.]+(?:\s+(?:as\s+)?\w+)?\s*,)"
    r"|SELECT\s+[A-Z_][A-Z0-9_$#]*\s*$|(?:insert|update|delete|merge)\s+(?:into\s+|from\s+)?[\w.$#]+\s*$)",
    re.I,
)
BLOCK_KEYWORDS = {"if", "for", "foreach", "while", "switch", "using", "lock", "synchronized", "catch"}
BARE_BLOCK_KEYWORDS = {"else", "try", "finally", "do", "unsafe", "checked", "unchecked", "static"}
LOOP_KEYWORDS = {"for", "foreach", "while", "do"}
APPEND_METHODS = {"append", "Append", "AppendLine", "concat", "Concat"}
BUILDER_TYPES = {"StringBuilder", "StringBuffer"}
RESET_METHODS = {"Clear", "clear", "setLength"}
MUTATE_METHODS = {"AppendFormat", "AppendJoin", "Insert", "insert", "Replace", "replace", "Remove", "delete",
                  "deleteCharAt", "reverse", "setCharAt", "Trim", "TrimEnd", "trim", "format", "Format"}
Cond = tuple  # (label, group)


# ============================================================================ lexer

@dataclass
class Tok:
    kind: str  # str | id | p
    value: str
    line: int
    start: int
    end: int
    interp_holes: list[str] = field(default_factory=list)


def tokenize(src: str, lang: str) -> list[Tok]:
    toks: list[Tok] = []
    i, n, line = 0, len(src), 1

    def add(kind, value, s, e, l, holes=None):
        toks.append(Tok(kind, value, l, s, e, holes or []))

    while i < n:
        c = src[i]
        if c == "\n":
            line += 1
            i += 1
            continue
        if c in " \t\r\f":
            i += 1
            continue
        if src.startswith("//", i):
            j = src.find("\n", i)
            i = n if j < 0 else j
            continue
        if src.startswith("/*", i):
            j = src.find("*/", i + 2)
            j = n if j < 0 else j + 2
            line += src.count("\n", i, j)
            i = j
            continue
        # ---- string literals
        start_line = line
        prefix_m = re.match(r'(\$@|@\$|\$+|@)?"', src[i:i + 4]) if lang == "cs" else (re.match(r'"', src[i:i + 1]))
        if prefix_m:
            prefix = prefix_m.group(1) if lang == "cs" else None
            q = i + len(prefix_m.group(0)) - 1  # index of first quote
            interp = bool(prefix and "$" in prefix)
            verbatim = bool(prefix and "@" in prefix)
            if src.startswith('"""', q):  # raw string (C# 11) / Java text block
                k = q
                while k < n and src[k] == '"':
                    k += 1
                qlen = k - q
                close = src.find('"' * qlen, k)
                close = n if close < 0 else close
                body = src[k:close]
                if lang == "java" or "\n" in body:
                    body = _dedent_block(body)
                end = min(n, close + qlen)
                line += src.count("\n", i, end)
                holes = re.findall(r"\{([^{}]+)\}", body) if interp else []
                add("str", body, i, end, start_line, holes)
                i = end
                continue
            k = q + 1
            buf = []
            while k < n:
                ch = src[k]
                if verbatim:
                    if ch == '"':
                        if k + 1 < n and src[k + 1] == '"':
                            buf.append('"')
                            k += 2
                            continue
                        break
                    buf.append(ch)
                    k += 1
                else:
                    if ch == "\\" and k + 1 < n:
                        buf.append(src[k:k + 2] if src[k + 1] not in "nrt\"'\\" else {"n": "\n", "r": "", "t": "\t"}.get(src[k + 1], src[k + 1]))
                        k += 2
                        continue
                    if ch == '"' or ch == "\n":
                        break
                    buf.append(ch)
                    k += 1
            body = "".join(buf)
            end = min(n, k + 1)
            line += src.count("\n", i, end)
            holes = []
            if interp:
                tmp = body.replace("{{", "\x00").replace("}}", "\x01")
                holes = re.findall(r"\{([^{}]+)\}", tmp)
                body = tmp.replace("\x00", "{").replace("\x01", "}") if not holes else tmp
            add("str", body, i, end, start_line, holes)
            i = end
            continue
        if c == "'":  # char literal (또는 JS 문자열이지만 SQL 대상 아님)
            k = i + 1
            while k < n and src[k] != "'" and src[k] != "\n":
                k += 2 if src[k] == "\\" else 1
            i = min(n, k + 1)
            continue
        if c.isalpha() or c == "_":
            m = re.match(r"[A-Za-z_]\w*", src[i:])
            add("id", m.group(0), i, i + m.end(), line)
            i += m.end()
            continue
        if c.isdigit():
            m = re.match(r"[\w\.]+", src[i:])
            add("id", m.group(0), i, i + m.end(), line)
            i += m.end()
            continue
        two = src[i:i + 2]
        if two in ("+=", "=>", "==", "!=", "<=", ">=", "&&", "||", "->", "::", "++", "--"):
            add("p", two, i, i + 2, line)
            i += 2
            continue
        add("p", c, i, i + 1, line)
        i += 1
    return toks


def _dedent_block(body: str) -> str:
    if body.startswith("\n"):
        body = body[1:]
    lines = body.split("\n")
    indents = [len(l) - len(l.lstrip()) for l in lines if l.strip()]
    cut = min(indents) if indents else 0
    return "\n".join(l[cut:] for l in lines)


# ============================================================================ parser

@dataclass
class _Part:
    literal: str | None  # None 이면 코드 조각
    code: str = ""
    holes: list[str] = field(default_factory=list)


@dataclass
class _Building:
    var: str
    line: int
    cond_depth: int
    fragments: list[SqlFragment]
    uncertain: bool = False


class SqlExtractor:
    def extract(self, repo: str, rel_path: str, text: str, symbols: list[Symbol] | None = None) -> list[SqlQuery]:
        ext = PurePosixPath(rel_path).suffix.lower()
        lang = {".cs": "cs", ".java": "java"}.get(ext)
        if not lang:
            return []
        if not re.search(r"(?i)\b(select|insert|update|delete|merge)\b", text):
            return []
        self._src = text
        self._toks = tokenize(text, lang)
        self._repo, self._path = repo, rel_path
        self._methods = sorted([s for s in (symbols or []) if s.kind == "method"], key=lambda s: s.line)
        self._open: dict[str, _Building] = {}
        self._dormant: dict[str, list[_Building]] = {}  # 분기 블록을 벗어난 빌더 (분기 밖 이어붙이기 대기)
        self._results: list[SqlQuery] = []
        self._chain_seq = 0
        self._parse_block(0, [], top=True)
        self._close_all()
        self._results.sort(key=lambda q: q.line)
        return self._results

    # ------------------------------------------------------------------ block walker
    def _parse_block(self, i: int, conds: list, top: bool = False) -> int:
        """conds: [(label, group)] — group 은 if/else 체인 id (반복문 등은 None)."""
        toks = self._toks
        n = len(toks)
        pending: Cond | None = None      # 다음 '{' 블록에 적용할 조건
        chain_labels: list[str] = []     # 현재 레벨 if/else-if 체인의 조건들
        chain_id: str | None = None
        after_else = False
        while i < n:
            t = toks[i]
            if t.kind == "p" and t.value == "}":
                return i + 1
            if t.kind == "p" and t.value == "{":
                inner = conds + ([pending] if pending else [])
                i = self._parse_block(i + 1, inner)
                self._close_vars_deeper_than(len(conds))
                pending = None
                continue
            if t.kind == "id" and t.value in BLOCK_KEYWORDS and i + 1 < n and toks[i + 1].value == "(":
                close = self._match(i + 1, "(", ")")
                cond_text = " ".join(self._src[toks[i + 1].end: toks[close].start].split())
                if t.value == "if":
                    if after_else and chain_id:
                        label = f"not({' || '.join(chain_labels)}) && {cond_text}"
                        chain_labels.append(cond_text)
                    else:
                        self._chain_seq += 1
                        chain_id, chain_labels = f"if{self._chain_seq}", [cond_text]
                        label = cond_text
                    cond: Cond = (label, chain_id)
                else:
                    chain_id, chain_labels = None, []
                    label = f"{t.value}({cond_text})"
                    cond = ("loop:" + label if t.value in LOOP_KEYWORDS else label, None)
                after_else = False
                i = close + 1
                if i < n and toks[i].value == "{":
                    pending = cond
                    continue
                if i < n and toks[i].value == ";":  # while(...); 등
                    i += 1
                    pending = None
                    continue
                i = self._statement(i, conds + [cond])  # 단일 문장 본문
                self._close_vars_deeper_than(len(conds))
                pending = None
                continue
            if t.kind == "id" and t.value in BARE_BLOCK_KEYWORDS:
                cond = None
                if t.value == "else":
                    if chain_id:
                        cond = (f"not({' || '.join(chain_labels)})", chain_id)
                    else:
                        cond = ("else", None)
                elif t.value == "do":
                    cond = ("loop:do", None)
                i += 1
                if t.value == "else" and i < n and toks[i].kind == "id" and toks[i].value == "if":
                    after_else = True
                    continue
                if t.value != "else":
                    chain_id, chain_labels = None, []
                if i < n and toks[i].value == "{":
                    pending = cond
                    if t.value == "else":
                        chain_id, chain_labels = None, []
                    continue
                if cond:
                    i = self._statement(i, conds + [cond])
                    self._close_vars_deeper_than(len(conds))
                    pending = None
                    if t.value == "else":
                        chain_id, chain_labels = None, []
                continue
            # 일반 문장: else 가 바로 이어지지 않으면 if 체인 종료
            i = self._statement(i, conds)
            pending = None
            if not (i < n and toks[i].kind == "id" and toks[i].value == "else"):
                chain_id, chain_labels = None, []
        return i

    def _match(self, i: int, open_ch: str, close_ch: str) -> int:
        depth = 0
        toks = self._toks
        while i < len(toks):
            v = toks[i].value if toks[i].kind == "p" else None
            if v == open_ch:
                depth += 1
            elif v == close_ch:
                depth -= 1
                if depth == 0:
                    return i
            i += 1
        return len(toks) - 1

    def _statement(self, i: int, conds: list[str]) -> int:
        """문장 하나를 읽고 처리. 선언 블록 헤더(`class X {`, `void m() {`)면 블록으로 진입."""
        toks = self._toks
        n = len(toks)
        start = i
        paren = 0
        brace = 0
        has_assign_or_new = False
        while i < n:
            t = toks[i]
            if t.kind == "p":
                if t.value in "([":
                    paren += 1
                elif t.value in ")]":
                    paren -= 1
                elif t.value in ("=", "+=", "=>") or (t.kind == "p" and t.value == "->"):
                    has_assign_or_new = True
                elif t.value == "{" and paren <= 0:
                    if brace == 0 and not has_assign_or_new:
                        # 선언 블록 헤더 → 블록 진입 (메서드 경계에서 변수 정리)
                        self._handle_tokens(toks[start:i], conds)
                        self._close_all()
                        j = self._parse_block(i + 1, conds)
                        self._close_all()
                        return j
                    brace += 1
                elif t.value == "}" and paren <= 0:
                    if brace == 0:
                        self._handle_tokens(toks[start:i], conds)
                        return i  # 상위 블록이 '}' 처리
                    brace -= 1
                elif t.value == ";" and paren <= 0 and brace == 0:
                    self._handle_tokens(toks[start:i], conds)
                    return i + 1
                elif t.value == ":" and paren <= 0 and brace == 0 and start < i and toks[start].value in ("case", "default"):
                    return i + 1
            elif t.kind == "id" and t.value == "new":
                has_assign_or_new = True
            i += 1
        self._handle_tokens(toks[start:i], conds)
        return i

    # ------------------------------------------------------------------ statement 분석
    def _handle_tokens(self, st: list[Tok], conds: list) -> None:
        if not st:
            return
        if st[0].kind == "id" and st[0].value == "if":
            return
        depth = len(conds)
        # (0) 빌더 초기화/변형: sb.Clear(), sb.Length = 0, sb.setLength(0), sb.AppendFormat(...), sb.Insert(...)
        if len(st) >= 3 and st[0].kind == "id" and st[1].value == "." and self._tracked(st[0].value):
            var, member = st[0].value, st[2].value
            if member in RESET_METHODS or (member == "Length" and len(st) > 3 and st[3].value == "="):
                self._reset(var, st[0].line, depth)
                return
            if member in MUTATE_METHODS:
                self._mutation(var, st, depth, conds)
                return
        # (1) var += expr
        for k, t in enumerate(st):
            if t.kind == "p" and t.value == "+=" and k >= 1 and st[k - 1].kind == "id":
                var = st[k - 1].value
                self._append(var, self._parts(st[k + 1:]), st[k].line, depth, conds)
                return
        # (2) [type] var = expr
        eq = next((k for k, t in enumerate(st) if t.kind == "p" and t.value == "="), None)
        if eq is not None and eq >= 1 and st[eq - 1].kind == "id":
            var = st[eq - 1].value
            rhs = st[eq + 1:]
            parts = self._parts(rhs)
            if parts and parts[0].literal is None and parts[0].code.strip() == var:
                self._append(var, parts[1:], st[eq].line, depth, conds)  # sql = sql + "..."
                return
            if self._tracked(var) and any(t.kind == "id" and t.value == var for t in rhs):
                self._mutation(var, st, depth, conds)  # sql = sql.Replace(..) / String.format(sql, ..)
                return
            builder_inner = self._builder_ctor(rhs)
            if builder_inner is not None:
                parts = self._parts(builder_inner) if builder_inner else []
            if parts and self._is_sql(parts):
                old = self._open.pop(var, None)
                if old:
                    self._finish(old)
                self._finish_dormant(var, depth)
                base = self._make_fragment("f0", "base", parts, st[eq].line, None)
                self._open[var] = _Building(var, st[0].line, depth, [base])
                return
            if builder_inner is not None:  # new StringBuilder() → 이후 append 로 SQL 시작 가능
                old = self._open.pop(var, None)
                if old:
                    self._finish(old)
                self._open[var] = _Building(var, st[0].line, depth, [])
                return
            if var in self._open:  # 다른 값으로 재대입 → 종료
                self._finish(self._open.pop(var))
            self._finish_dormant(var, depth)
            self._standalone(rhs)
            return
        # (3) var.append(...).append(...)
        if len(st) >= 3 and st[0].kind == "id" and st[1].value == "." and st[2].value in APPEND_METHODS:
            var = st[0].value
            k = 1
            while k + 2 < len(st) and st[k].value == "." and st[k + 1].value in APPEND_METHODS and st[k + 2].value == "(":
                close = self._match_in(st, k + 2)
                args = st[k + 3:close]
                self._append(var, self._parts(_first_arg(args)), st[k + 1].line, depth, conds)
                k = close + 1
            if k + 1 < len(st) and st[k].value == "." and st[k + 1].value in MUTATE_METHODS and self._tracked(var):
                self._mutation(var, st[k + 1:], depth, conds)  # 체인 중간의 AppendFormat 등
            return
        # (4) 기타: SQL 리터럴 직접 사용
        self._standalone(st)

    def _match_in(self, st: list[Tok], i: int) -> int:
        depth = 0
        for k in range(i, len(st)):
            if st[k].kind == "p" and st[k].value == "(":
                depth += 1
            elif st[k].kind == "p" and st[k].value == ")":
                depth -= 1
                if depth == 0:
                    return k
        return len(st)

    def _builder_ctor(self, rhs: list[Tok]) -> list[Tok] | None:
        if len(rhs) >= 3 and rhs[0].value == "new" and rhs[1].value in BUILDER_TYPES and rhs[2].value == "(":
            close = self._match_in(rhs, 2)
            inner = rhs[3:close]
            if inner and inner[0].kind == "id" and inner[0].value.isdigit():
                return []
            return inner
        return None

    def _standalone(self, st: list[Tok]) -> None:
        """문장 안에서 '+' 로 이어진 리터럴 묶음 중 SQL 인 것을 단일 쿼리로."""
        groups: list[list[Tok]] = []
        cur: list[Tok] = []
        for k, t in enumerate(st):
            if t.kind == "str":
                if cur and k > 0 and st[k - 1].value == "+":
                    cur.append(t)
                else:
                    if cur:
                        groups.append(cur)
                    cur = [t]
        if cur:
            groups.append(cur)
        for g in groups:
            parts = [_Part(t.value if not t.interp_holes else None, code=t.value, holes=t.interp_holes) for t in g]
            if self._is_sql(parts, strict=True):
                frag = self._make_fragment("f0", "base", parts, g[0].line, None)
                self._results.append(self._build_query(g[0].line, [frag], uncertain=False))

    # ------------------------------------------------------------------ 조각 처리
    def _parts(self, toks: list[Tok]) -> list[_Part]:
        """'+' 로 분리된 표현식 조각. 리터럴 1개로만 이루어진 조각은 literal, 그 외는 code."""
        parts: list[_Part] = []
        cur: list[Tok] = []
        depth = 0
        for t in toks:
            if t.kind == "p" and t.value in "([":
                depth += 1
            elif t.kind == "p" and t.value in ")]":
                depth -= 1
            if t.kind == "p" and t.value == "+" and depth == 0:
                parts.append(self._part_of(cur))
                cur = []
            else:
                cur.append(t)
        if cur:
            parts.append(self._part_of(cur))
        return [p for p in parts if p.literal is not None or p.code.strip()]

    def _part_of(self, toks: list[Tok]) -> _Part:
        core = [t for t in toks if not (t.kind == "p" and t.value in "()")]
        if len(core) == 1 and core[0].kind == "str":
            t = core[0]
            if t.interp_holes:
                return _Part(None, code=t.value, holes=t.interp_holes)
            return _Part(t.value)
        if not toks:
            return _Part(None, code="")
        return _Part(None, code=self._src[toks[0].start: toks[-1].end])

    def _is_sql(self, parts: list[_Part], strict: bool = False) -> bool:
        text = " ".join((p.literal if p.literal is not None else (p.code if p.holes else " ")) for p in parts)
        if SQL_STRICT_RE.match(text):
            return True
        return not strict and bool(SQL_HEAD_RE.match(text))

    def _make_fragment(self, fid: str, kind: str, parts: list[_Part], line: int, cond: str | None) -> SqlFragment:
        unsafe = any(p.literal is None for p in parts)
        shown = []
        for p in parts:
            if p.literal is not None:
                shown.append(p.literal)
            elif p.holes:
                shown.append(re.sub(r"\{([^{}]+)\}", lambda m: f"<expr:{m.group(1).strip()}>", p.code))
            else:
                shown.append(f"<expr:{p.code.strip()}>")
        return SqlFragment(id=fid, kind="unsafe" if unsafe else kind, text="".join(shown), line=line, condition=cond)

    def _tracked(self, var: str) -> bool:
        return var in self._open or bool(self._dormant.get(var))

    def _targets(self, var: str) -> list[_Building]:
        b = self._open.get(var)
        if b is not None and b.fragments:
            return [b]
        return self._dormant.get(var, [])

    def _add_fragment(self, b: _Building, kind: str, parts: list[_Part], line: int, conds: list) -> None:
        extra = conds[b.cond_depth:]
        cond = " && ".join(c[0] for c in extra) if extra else None
        group = extra[0][1] if extra else None
        if any(c[0].startswith("loop:") for c in extra):
            b.uncertain = True
        frag = self._make_fragment(f"f{len(b.fragments)}", "conditional" if extra else kind, parts, line, cond)
        frag.group = group if frag.kind == "conditional" else None
        b.fragments.append(frag)

    def _append(self, var: str, parts: list[_Part], line: int, depth: int, conds: list) -> None:
        if not parts:
            return
        b = self._open.get(var)
        if (b is None or not b.fragments) and self._dormant.get(var):
            for d in self._dormant[var]:  # 분기에서 대입된 SQL 에 분기 밖에서 이어 붙임
                d.uncertain = True
                self._add_fragment(d, "always", parts, line, conds)
            return
        if b is None or not b.fragments:
            if self._is_sql(parts):
                b = b or _Building(var, line, depth, [])
                b.line = line if not b.fragments else b.line
                b.fragments.append(self._make_fragment("f0", "base", parts, line, None))
                self._open[var] = b
            return
        self._add_fragment(b, "always", parts, line, conds)

    def _mutation(self, var: str, st: list[Tok], depth: int, conds: list) -> None:
        """해석할 수 없는 변형(AppendFormat, Replace, String.format(sql..)) → unsafe 조각."""
        code = " ".join(self._src[st[0].start: st[-1].end].split())
        for b in self._targets(var):
            self._add_fragment(b, "always", [_Part(None, code=code)], st[0].line, conds)

    def _reset(self, var: str, line: int, depth: int) -> None:
        b = self._open.pop(var, None)
        if b:
            self._finish(b)
        self._finish_dormant(var, -1)
        self._open[var] = _Building(var, line, depth, [])

    def _close_vars_deeper_than(self, depth: int) -> None:
        for var, b in list(self._open.items()):
            if b.cond_depth > depth:
                self._open.pop(var)
                if b.fragments:
                    b.cond_depth = depth
                    self._dormant.setdefault(var, []).append(b)
        for blist in self._dormant.values():
            for b in blist:
                b.cond_depth = min(b.cond_depth, depth)

    def _finish_dormant(self, var: str, depth: int) -> None:
        """depth 이하 레벨에서 var 가 재대입되면 대기 중인 분기 빌더 종료. depth=-1 이면 무조건."""
        keep = []
        for b in self._dormant.pop(var, []):
            if depth < 0 or b.cond_depth >= depth:
                self._finish(b)
            else:
                keep.append(b)
        if keep:
            self._dormant[var] = keep

    def _close_all(self) -> None:
        for var in list(self._open):
            self._finish(self._open.pop(var))
        for var in list(self._dormant):
            for b in self._dormant.pop(var):
                self._finish(b)

    def _finish(self, b: _Building) -> None:
        if not b.fragments:
            return
        self._results.append(self._build_query(b.fragments[0].line, b.fragments, b.uncertain))

    # ------------------------------------------------------------------ 결과 구성
    def _build_query(self, line: int, frags: list[SqlFragment], uncertain: bool) -> SqlQuery:
        full = " ".join(f.text for f in frags)
        stmt = statement_kind(full)
        base_unsafe = any(f.kind == "unsafe" and f.condition is None for f in frags)
        fixed_text = " ".join(f.text for f in frags if f.kind in ("base", "always"))
        reason = None
        if stmt != "select":
            reason = f"{stmt.upper()} 문 (DB API는 SELECT만 허용, 테이블 연관 파악용)"
        elif base_unsafe:
            reason = "무조건 실행되는 부분에 리터럴이 아닌 값이 연결/변형됨 (unsafe)"
        elif re.search(r"(?i)\bFOR\s+UPDATE\b", full):
            reason = "SELECT ... FOR UPDATE (운영 행 잠금 위험)"
        elif re.search(r"(?i)\.\s*NEXTVAL\b", full):
            reason = "시퀀스 NEXTVAL 사용 (시퀀스 소비)"
        elif re.search(r"\{\d+\}|%[sd](?![A-Za-z0-9_])|\{\}", fixed_text):
            reason = "string.Format/String.format 자리표시자({0}, %s) 포함 - 값이 코드에서 치환되어 그대로 실행 불가"
        executable = reason is None
        method = self._method_at(line)
        h = sql_hash(full)
        return SqlQuery(
            query_id=f"{self._repo}:{self._path}:{line}#{h}",
            repo=self._repo, path=self._path, line=line, method=method,
            fragments=frags, binds=extract_binds(full), statement=stmt, tables=extract_tables(full),
            dynamic=len(frags) > 1 or any(f.kind == "unsafe" for f in frags),
            dynamic_uncertain=uncertain, executable=executable, not_executable_reason=reason,
        )

    def _method_at(self, line: int) -> str | None:
        best = None
        for m in self._methods:
            if m.line <= line <= m.end_line and (best is None or m.line >= best.line):
                best = m
        if not best:
            return None
        return f"{best.container}.{best.name}" if best.container else best.name


def _first_arg(args: list[Tok]) -> list[Tok]:
    depth = 0
    for k, t in enumerate(args):
        if t.kind == "p" and t.value in "([":
            depth += 1
        elif t.kind == "p" and t.value in ")]":
            depth -= 1
        elif t.kind == "p" and t.value == "," and depth == 0:
            return args[:k]
    return args


# ============================================================================ SQL 유틸 (Spring 이식 대상)

_QUOTED = re.compile(r"'(?:''|[^'])*'")
_TABLE_STOP = r"(?:WHERE|GROUP|ORDER|CONNECT|START|HAVING|UNION|MINUS|INTERSECT|LEFT|RIGHT|INNER|FULL|CROSS|JOIN|OUTER|ON|SET|VALUES|FETCH|FOR|PIVOT|MODEL)\b"
_IDENT = r"[A-Za-z_][\w$#]*(?:\.[A-Za-z_][\w$#]*)?"
_SQL_KEYWORDS = {"SELECT", "DUAL", "TABLE", "LATERAL", "THE", "WHERE", "AS"}


def normalize_sql(sql: str) -> str:
    return re.sub(r"\s+", " ", sql).strip().upper()


def sql_hash(sql: str) -> str:
    return hashlib.sha1(normalize_sql(sql).encode("utf-8")).hexdigest()[:8]


def statement_kind(sql: str) -> str:
    m = re.match(r"^\s*\(?\s*(\w+)", sql)
    if not m:
        return "other"
    kw = m.group(1).upper()
    if kw == "WITH":
        stripped = _QUOTED.sub("''", sql).upper()
        for k in ("INSERT", "UPDATE", "DELETE", "MERGE"):
            if re.search(rf"\)\s*{k}\b", stripped):
                return k.lower()
        return "select"
    return kw.lower() if kw in ("SELECT", "INSERT", "UPDATE", "DELETE", "MERGE") else "other"


def extract_binds(sql: str) -> list[str]:
    s = _QUOTED.sub("''", sql)
    s = re.sub(r"<expr:[^>]*>", " ", s)
    names: list[str] = []
    for m in re.finditer(r"(?<![:\w]):([A-Za-z_]\w*)", s):
        if m.group(1) not in names:
            names.append(m.group(1))
    for m in re.finditer(r"(?<![\w@])@([A-Za-z_]\w*)", s):
        if m.group(1) not in names:
            names.append(m.group(1))
    q = len(re.findall(r"\?", s))
    names += [f"?{k}" for k in range(1, q + 1)]
    return names


def extract_tables(sql: str) -> list[tuple[str, str]]:
    s = _QUOTED.sub("''", sql)
    s = re.sub(r"<expr:[^>]*>", " ", s)
    s = re.sub(r"--[^\n]*", " ", s)
    s = re.sub(r"/\*.*?\*/", " ", s, flags=re.S)
    upper = s.upper()
    stmt = statement_kind(s)
    cte = set(re.findall(r"(?:WITH|,)\s*(\w+)\s+AS\s*\(", upper))
    found: list[tuple[str, str]] = []

    def add(name: str, op: str):
        name = name.upper()
        if name in _SQL_KEYWORDS or name in cte or name.startswith(":") or not re.match(r"^[A-Z_]", name):
            return
        if (name, op) not in found:
            found.append((name, op))

    for m in re.finditer(r"\bINSERT\s+(?:ALL\s+)?INTO\s+(" + _IDENT + ")", upper):
        add(m.group(1), "insert")
    for m in re.finditer(r"\bMERGE\s+INTO\s+(" + _IDENT + ")", upper):
        add(m.group(1), "merge")
    for m in re.finditer(r"\bUPDATE\s+(" + _IDENT + r")\s", upper + " "):
        add(m.group(1), "update")
    for m in re.finditer(r"\bDELETE\s+(?:FROM\s+)?(" + _IDENT + ")", upper):
        add(m.group(1), "delete")
    for m in re.finditer(r"\bFROM\s+(.+?)(?=\b" + _TABLE_STOP + r"|\)|$)", upper, re.S):
        if stmt == "delete" and re.match(r"\s*DELETE\s+FROM", upper[max(0, m.start() - 8): m.start() + 5]):
            continue
        for item in m.group(1).split(","):
            im = re.match(r"\s*(" + _IDENT + ")", item)
            if im:
                add(im.group(1), "select")
    for m in re.finditer(r"\bJOIN\s+(" + _IDENT + ")", upper):
        add(m.group(1), "select")
    for m in re.finditer(r"\bUSING\s+(" + _IDENT + ")", upper):
        add(m.group(1), "select")
    return found


def assemble(query: SqlQuery, fragment_ids: list[str] | None) -> tuple[str, list[str]]:
    """선택된 조각으로 SQL 조합. 반환 (sql_text, required_binds). 규칙 위반 시 ValueError."""
    chosen = set(fragment_ids or [])
    known = {f.id for f in query.fragments}
    unknown = chosen - known
    if unknown:
        raise ValueError(f"존재하지 않는 조각: {', '.join(sorted(unknown))}. 가능한 조각: {', '.join(sorted(known))}")
    groups: dict[str, list[str]] = {}
    for f in query.fragments:
        if f.id in chosen and f.group:
            groups.setdefault(f.group, []).append(f.id)
    clash = {g: ids for g, ids in groups.items() if len(ids) > 1}
    if clash:
        raise ValueError("같은 if/else 체인의 조각은 하나만 선택할 수 있습니다: "
                         + "; ".join(", ".join(ids) for ids in clash.values()))
    parts = []
    for f in query.fragments:
        if f.kind in ("base", "always") or (f.kind == "unsafe" and f.condition is None):
            if f.kind == "unsafe":
                raise ValueError(f"조각 {f.id}는 리터럴이 아닌 값이 연결된 무조건 조각이라 실행할 수 없습니다: {f.text.strip()}")
            parts.append(f.text)
        elif f.id in chosen:
            if f.kind == "unsafe":
                raise ValueError(f"조각 {f.id}는 값이 SQL에 직접 연결되는 unsafe 조각이라 선택할 수 없습니다: {f.text.strip()}")
            parts.append(f.text)
    sql = "".join(parts)  # 코드가 실제로 이어붙이는 그대로 (구분자 추가 안 함)
    sql = re.sub(r"[ \t]+\n", "\n", sql).strip()
    return sql, extract_binds(sql)
