"""규격 미정 외부 API(DB 조회 API, Splunk 중계 API)를 설정만으로 맞추기 위한 템플릿 유틸."""
from __future__ import annotations

import re
from typing import Any

_PLACEHOLDER = re.compile(r"\{(\w+)\}")
_PATH_TOKEN = re.compile(r"\.([^.\[\]]+)|\[(\d+)\]")


def render(template: Any, values: dict[str, Any]) -> Any:
    """dict/list/str 템플릿의 {name} 을 values 로 치환.

    값 전체가 "{name}" 하나면 원래 타입(dict, list, int)을 그대로 넣는다.
    """
    if isinstance(template, dict):
        return {k: render(v, values) for k, v in template.items()}
    if isinstance(template, list):
        return [render(v, values) for v in template]
    if isinstance(template, str):
        m = _PLACEHOLDER.fullmatch(template.strip())
        if m and m.group(1) in values:
            return values[m.group(1)]
        return _PLACEHOLDER.sub(lambda mm: str(values.get(mm.group(1), mm.group(0))), template)
    return template


def json_path(obj: Any, path: str | None, default: Any = None) -> Any:
    """'$.a.b[0].c' 형식 경로 조회. 경로가 없거나 '$' 면 obj 자체."""
    if not path or path == "$":
        return obj
    if not path.startswith("$"):
        path = "$." + path
    cur = obj
    for m in _PATH_TOKEN.finditer(path[1:]):
        key, idx = m.group(1), m.group(2)
        try:
            cur = cur[int(idx)] if idx is not None else cur[key]
        except (KeyError, IndexError, TypeError):
            return default
    return cur


def parse_verify(value: bool | str | None) -> bool | str:
    """verify_ssl 설정값: true/false 문자열 또는 CA 파일 경로."""
    if isinstance(value, bool) or value is None:
        return True if value is None else value
    v = str(value).strip()
    if v.lower() in ("true", "yes", "1", ""):
        return True
    if v.lower() in ("false", "no", "0"):
        return False
    return v
