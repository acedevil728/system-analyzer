"""정규식 기반 심볼 추출 (C# / XAML / ASPX / Java / Vue / JS·TS).

정확한 파서가 아니라 휴리스틱이다. 메서드 끝 줄은 중괄호 균형으로 '추정'한다.
추출 kind: class, interface, method, property, screen, xaml_handler, api_route, vue_method, ui_route
"""
from __future__ import annotations

import re
from pathlib import PurePosixPath

from sysexplorer.domain.models import Symbol

CONTROL_WORDS = {
    "if", "for", "foreach", "while", "switch", "catch", "using", "lock", "return", "new", "throw",
    "else", "do", "try", "finally", "synchronized", "await", "yield", "base", "this", "super", "typeof",
    "sizeof", "nameof", "default", "case", "when", "fixed",
}

TYPE_PAT = r"[\w\.\?]+(?:\s*<.*>)?(?:\[\])*\??"
CS_MODS = r"(?:public|private|protected|internal|static|virtual|override|async|abstract|sealed|new|extern|unsafe|partial)"
JAVA_MODS = r"(?:public|private|protected|static|final|synchronized|abstract|default|native|strictfp)"

RE_CS_TYPE = re.compile(rf"^\s*(?:\[[^\]]*\]\s*)*(?:{CS_MODS}\s+|readonly\s+)*(class|interface|struct|enum|record)\s+(\w+)")
RE_CS_METHOD = re.compile(rf"^\s*(?:{CS_MODS}\s+)+(?:{TYPE_PAT}\s+)?(\w+)\s*(?:<[^>]*>)?\s*\(")
RE_CS_PROP = re.compile(rf"^\s*(?:{CS_MODS}\s+)+{TYPE_PAT}\s+(\w+)\s*\{{\s*(?:get|set|init)")
RE_CS_ROUTE_PREFIX = re.compile(r'\[\s*RoutePrefix\s*\(\s*"([^"]*)"')
RE_CS_ROUTE = re.compile(r'\[\s*(?:Route|Http(Get|Post|Put|Delete|Patch))\s*(?:\(\s*"([^"]*)")?')
RE_CS_HTTP_VERB = re.compile(r"\[\s*Http(Get|Post|Put|Delete|Patch)\b")

RE_JAVA_TYPE = re.compile(rf"^\s*(?:@\w+(?:\([^)]*\))?\s*)*(?:{JAVA_MODS}\s+)*(class|interface|enum|record|@interface)\s+(\w+)")
RE_JAVA_METHOD = re.compile(rf"^\s*(?:{JAVA_MODS}\s+)*(?:<[^>]+>\s+)?({TYPE_PAT})\s+(\w+)\s*\(")
RE_JAVA_CTOR = re.compile(rf"^\s*(?:{JAVA_MODS}\s+)+(\w+)\s*\(")
RE_SPRING_MAPPING = re.compile(
    r'@(Get|Post|Put|Delete|Patch|Request)Mapping\b\s*(?:\(\s*(?:(?:value|path)\s*=\s*)?\{?\s*"([^"]*)")?'
)
RE_JAVA_STR_ANNOTATION = re.compile(r'^\s*@(\w+)\s*\(\s*(?:value\s*=\s*)?"([^"]+)"\s*\)')
NON_ROUTE_ANNOTATIONS = {
    "SuppressWarnings", "Qualifier", "Value", "Named", "Resource", "Deprecated", "Transactional", "Cacheable",
    "CacheEvict", "Scheduled", "JsonProperty", "Column", "Table", "Query", "PathVariable", "RequestParam",
    "Profile", "ConditionalOnProperty", "Tag", "DisplayName", "Description", "ApiOperation", "Operation",
}

RE_XAML_ROOT = re.compile(r"<\s*(Window|UserControl|Page|ResourceDictionary|Application)\b[^>]*?x:Class\s*=\s*\"([^\"]+)\"", re.S)
RE_XAML_TITLE = re.compile(r'\bTitle\s*=\s*"([^"]*)"')
XAML_EVENTS = (
    "Click|DoubleClick|MouseDoubleClick|MouseDown|MouseUp|Loaded|Unloaded|Closing|Closed|SelectionChanged|"
    "TextChanged|KeyDown|KeyUp|PreviewKeyDown|Checked|Unchecked|ValueChanged|SelectedDateChanged|LostFocus|GotFocus|"
    "CellEditEnding|LoadingRow|Sorting|DropDownClosed|ContextMenuOpening"
)
RE_XAML_EVENT = re.compile(rf'\b({XAML_EVENTS})\s*=\s*"(\w+)"')
RE_XAML_COMMAND = re.compile(r'\bCommand\s*=\s*"\{Binding\s+(?:Path=)?([\w\.]+)')
RE_XAML_BINDING = re.compile(r'\{Binding\s+(?:Path=)?([\w\.]+)')

RE_ASPX_DIRECTIVE = re.compile(r"<%@\s*(Page|Control|Master)\b([^%]*)%>", re.S | re.I)
RE_ATTR = re.compile(r'(\w+)\s*=\s*"([^"]*)"')
RE_ASPX_EVENT = re.compile(r'\b(On\w+)\s*=\s*"(\w+)"')

RE_VUE_NAME = re.compile(r"\bname\s*:\s*['\"]([\w-]+)['\"]")
RE_VUE_HEADING = re.compile(r"<h[1-3][^>]*>\s*([^<{]+?)\s*</h[1-3]>")
RE_JS_API = re.compile(r"""\b(?:axios|http|api|\$http|request|fetch)\s*(?:\.\s*(get|post|put|delete|patch))?\s*\(\s*[`'"]([^`'"]+)""")
RE_JS_FUNC = re.compile(r"^\s*(?:export\s+)?(?:async\s+)?function\s+(\w+)\s*\(")
RE_JS_ARROW = re.compile(r"^\s*(?:export\s+)?(?:const|let)\s+(\w+)\s*=\s*(?:async\s*)?(?:\([^)]*\)|\w+)\s*=>")
RE_VUE_METHOD = re.compile(r"^\s*(?:async\s+)?(\w+)\s*\([^)]*\)\s*\{")
RE_JS_ROUTE = re.compile(r"""path\s*:\s*['"]([^'"]+)['"][^}]*?component\s*:\s*(\w+)""", re.S)


def find_block_end(lines: list[str], start_idx: int, max_scan: int = 3000) -> int:
    """start_idx(0-base) 줄부터 첫 '{' 이후 중괄호가 닫히는 줄(0-base)을 추정. '{' 전에 ';' 가 오면 해당 줄."""
    depth = 0
    opened = False
    end = min(len(lines), start_idx + max_scan)
    for i in range(start_idx, end):
        line = _strip_strings_comments(lines[i])
        for ch in line:
            if ch == "{":
                depth += 1
                opened = True
            elif ch == "}":
                depth -= 1
                if opened and depth <= 0:
                    return i
            elif ch == ";" and not opened:
                return i
        if not opened and "=>" in line and line.rstrip().endswith(";"):
            return i
    return start_idx


_STR_RE = re.compile(r'@"(?:[^"]|"")*"|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|`[^`]*`')


def _strip_strings_comments(line: str) -> str:
    line = _STR_RE.sub('""', line)
    idx = line.find("//")
    return line[:idx] if idx >= 0 else line


class SymbolIndexer:
    def extract(self, repo: str, rel_path: str, text: str) -> list[Symbol]:
        ext = PurePosixPath(rel_path).suffix.lower()
        lines = text.split("\n")
        if ext == ".cs":
            return self._csharp(repo, rel_path, lines)
        if ext == ".xaml":
            return self._xaml(repo, rel_path, text)
        if ext in (".aspx", ".ascx", ".master"):
            return self._aspx(repo, rel_path, text)
        if ext == ".java":
            return self._java(repo, rel_path, lines)
        if ext == ".vue":
            return self._vue(repo, rel_path, text, lines)
        if ext in (".js", ".ts", ".jsx", ".tsx"):
            return self._js(repo, rel_path, text, lines)
        return []

    # ------------------------------------------------------------------ C#
    def _csharp(self, repo: str, path: str, lines: list[str]) -> list[Symbol]:
        out: list[Symbol] = []
        types: list[Symbol] = []
        prefix = ""
        pending_route: tuple[str | None, str | None] | None = None  # (verb, path)
        for i, line in enumerate(lines):
            stripped = line.strip()
            if stripped.startswith("//"):
                continue
            m = RE_CS_ROUTE_PREFIX.search(line)
            if m:
                prefix = m.group(1)
            for rm in RE_CS_ROUTE.finditer(line):
                verb, rpath = rm.group(1), rm.group(2)
                prev = pending_route or (None, None)
                pending_route = (verb or prev[0], rpath if rpath is not None else prev[1])
            if not pending_route:
                vm = RE_CS_HTTP_VERB.search(line)
                if vm:
                    pending_route = (vm.group(1), None)
            m = RE_CS_TYPE.match(line)
            if m:
                end = find_block_end(lines, i)
                sym = Symbol(repo, path, m.group(2), "interface" if m.group(1) == "interface" else "class", i + 1, end + 1,
                             signature=stripped[:200])
                types.append(sym)
                out.append(sym)
                pending_route = None
                continue
            m = RE_CS_PROP.match(line)
            if m:
                out.append(Symbol(repo, path, m.group(1), "property", i + 1, i + 1, signature=stripped[:200]))
                continue
            m = RE_CS_METHOD.match(line)
            if m and m.group(1) not in CONTROL_WORDS and "=" not in line.split("(")[0]:
                end = find_block_end(lines, i)
                out.append(Symbol(repo, path, m.group(1), "method", i + 1, end + 1, signature=stripped[:200]))
                if pending_route:
                    verb, rpath = pending_route
                    full = _join_route(prefix, rpath or "")
                    out.append(Symbol(repo, path, full, "api_route", i + 1, end + 1, signature=stripped[:200],
                                      extra=f"{(verb or 'ANY').upper()} -> {m.group(1)}"))
                pending_route = None
            elif stripped and not stripped.startswith("["):
                pending_route = None if not RE_CS_ROUTE.search(line) else pending_route
        _assign_containers(out, types)
        return out

    # ------------------------------------------------------------------ XAML
    def _xaml(self, repo: str, path: str, text: str) -> list[Symbol]:
        out: list[Symbol] = []
        m = RE_XAML_ROOT.search(text)
        cls = None
        if m:
            cls = m.group(2).split(".")[-1]
            title_m = RE_XAML_TITLE.search(text[m.start(): m.end() + 500])
            bindings = sorted({b for b in RE_XAML_BINDING.findall(text)})
            extra = f"type={m.group(1)}"
            if title_m:
                extra += f"; title={title_m.group(1)}"
            if bindings:
                extra += f"; bindings={','.join(bindings[:40])}"
            line = text[: m.start()].count("\n") + 1
            out.append(Symbol(repo, path, cls, "screen", line, text.count("\n") + 1, signature=m.group(2), extra=extra))
        for em in RE_XAML_EVENT.finditer(text):
            line = text[: em.start()].count("\n") + 1
            out.append(Symbol(repo, path, em.group(2), "xaml_handler", line, line, container=cls, extra=f"event={em.group(1)}"))
        for cm in RE_XAML_COMMAND.finditer(text):
            line = text[: cm.start()].count("\n") + 1
            out.append(Symbol(repo, path, cm.group(1), "xaml_handler", line, line, container=cls, extra="command"))
        return out

    # ------------------------------------------------------------------ ASPX
    def _aspx(self, repo: str, path: str, text: str) -> list[Symbol]:
        out: list[Symbol] = []
        m = RE_ASPX_DIRECTIVE.search(text)
        name = PurePosixPath(path).stem
        if m:
            attrs = {k.lower(): v for k, v in RE_ATTR.findall(m.group(2))}
            if attrs.get("inherits"):
                name = attrs["inherits"].split(".")[-1]
            extra = "; ".join(f"{k}={attrs[k]}" for k in ("title", "codebehind", "codefile", "masterpagefile") if attrs.get(k))
            out.append(Symbol(repo, path, name, "screen", 1, text.count("\n") + 1, signature=m.group(0)[:200],
                              extra=f"type={m.group(1)}; {extra}".strip("; ")))
        for em in RE_ASPX_EVENT.finditer(text):
            line = text[: em.start()].count("\n") + 1
            out.append(Symbol(repo, path, em.group(2), "xaml_handler", line, line, container=name, extra=f"event={em.group(1)}"))
        return out

    # ------------------------------------------------------------------ Java
    def _java(self, repo: str, path: str, lines: list[str]) -> list[Symbol]:
        out: list[Symbol] = []
        types: list[Symbol] = []
        class_prefix = ""
        pending: list[tuple[str, str, str]] = []  # (kind, verb/annotation, path)
        depth_at_type = None
        for i, line in enumerate(lines):
            stripped = line.strip()
            if stripped.startswith(("//", "*", "/*")):
                continue
            sm = RE_SPRING_MAPPING.search(line)
            if sm and stripped.startswith("@"):
                verb = sm.group(1)
                mapping = sm.group(2) or ""
                if verb == "Request":
                    mm = re.search(r"RequestMethod\.(\w+)", line)
                    verb = mm.group(1) if mm else "ANY"
                pending.append(("spring", verb.upper(), mapping))
                continue
            am = RE_JAVA_STR_ANNOTATION.match(line)
            if am and am.group(1) not in NON_ROUTE_ANNOTATIONS and not am.group(1).endswith("Mapping"):
                pending.append(("annotation", "@" + am.group(1), am.group(2)))
                continue
            if stripped.startswith("@"):
                continue
            tm = RE_JAVA_TYPE.match(line)
            if tm:
                end = find_block_end(lines, i)
                sym = Symbol(repo, path, tm.group(2), "interface" if "interface" in tm.group(1) else "class", i + 1, end + 1,
                             signature=stripped[:200])
                types.append(sym)
                out.append(sym)
                spring = [p for p in pending if p[0] == "spring"]
                if spring and not types[:-1]:
                    class_prefix = spring[0][2]
                pending = []
                continue
            name = None
            mm = RE_JAVA_METHOD.match(line)
            if mm and mm.group(2) not in CONTROL_WORDS and mm.group(1) not in CONTROL_WORDS | {"else"}:
                before = line.split("(")[0]
                has_mod = re.match(rf"^\s*{JAVA_MODS}\b", line) is not None
                if "=" not in before and "." not in mm.group(2) and (has_mod or stripped.endswith("{") or pending):
                    name = mm.group(2)
            if name is None:
                cm = RE_JAVA_CTOR.match(line)
                if cm and types and cm.group(1) == types[-1].name:
                    name = cm.group(1)
            if name:
                end = find_block_end(lines, i)
                out.append(Symbol(repo, path, name, "method", i + 1, end + 1, signature=stripped[:200]))
                for kind, verb, rpath in pending:
                    if kind == "spring":
                        out.append(Symbol(repo, path, _join_route(class_prefix, rpath), "api_route", i + 1, end + 1,
                                          signature=stripped[:200], extra=f"{verb} -> {name}"))
                    else:
                        out.append(Symbol(repo, path, rpath, "api_route", i + 1, end + 1,
                                          signature=stripped[:200], extra=f"{verb} -> {name}"))
                pending = []
            elif stripped and not stripped.startswith("@"):
                pending = []
        _assign_containers(out, types)
        return out

    # ------------------------------------------------------------------ Vue / JS
    def _vue(self, repo: str, path: str, text: str, lines: list[str]) -> list[Symbol]:
        out: list[Symbol] = []
        nm = RE_VUE_NAME.search(text)
        name = nm.group(1) if nm else PurePosixPath(path).stem
        hm = RE_VUE_HEADING.search(text)
        apis = sorted({f"{(m.group(1) or 'call').upper()} {m.group(2)}" for m in RE_JS_API.finditer(text)})
        extra = []
        if hm:
            extra.append(f"title={hm.group(1).strip()}")
        if apis:
            extra.append("api=" + ", ".join(apis[:20]))
        out.append(Symbol(repo, path, name, "screen", 1, len(lines), signature=f"vue component {name}", extra="; ".join(extra)))
        in_methods = False
        methods_depth = 0
        for i, line in enumerate(lines):
            s = line.strip()
            if re.match(r"^methods\s*:\s*\{", s):
                in_methods = True
                methods_depth = len(line) - len(line.lstrip())
                continue
            if in_methods:
                indent = len(line) - len(line.lstrip())
                if s.startswith("}") and indent <= methods_depth:
                    in_methods = False
                    continue
                mm = RE_VUE_METHOD.match(line)
                if mm and mm.group(1) not in CONTROL_WORDS and indent == methods_depth + 2:
                    end = find_block_end(lines, i)
                    out.append(Symbol(repo, path, mm.group(1), "vue_method", i + 1, end + 1, container=name, signature=s[:200]))
                continue
            for rx in (RE_JS_FUNC, RE_JS_ARROW):
                fm = rx.match(line)
                if fm:
                    end = find_block_end(lines, i)
                    out.append(Symbol(repo, path, fm.group(1), "vue_method", i + 1, end + 1, container=name, signature=s[:200]))
                    break
        return out

    def _js(self, repo: str, path: str, text: str, lines: list[str]) -> list[Symbol]:
        out: list[Symbol] = []
        for i, line in enumerate(lines):
            for rx in (RE_JS_FUNC, RE_JS_ARROW):
                fm = rx.match(line)
                if fm:
                    end = find_block_end(lines, i)
                    out.append(Symbol(repo, path, fm.group(1), "method", i + 1, end + 1, signature=line.strip()[:200]))
                    break
        for rm in RE_JS_ROUTE.finditer(text):
            line = text[: rm.start()].count("\n") + 1
            out.append(Symbol(repo, path, rm.group(1), "ui_route", line, line, extra=f"component={rm.group(2)}"))
        return out


def _join_route(prefix: str, sub: str) -> str:
    parts = [p.strip("/") for p in (prefix, sub) if p and p.strip("/")]
    return "/" + "/".join(parts)


def _assign_containers(symbols: list[Symbol], types: list[Symbol]) -> None:
    for s in symbols:
        if s.kind in ("class", "interface") or s.container:
            continue
        best = None
        for t in types:
            if t.line <= s.line <= t.end_line and (best is None or t.line >= best.line):
                best = t
        if best:
            s.container = best.name
