"""Splunk 라우트 레지스트리: SPLUNK_ROUTE_<NAME>_<FIELD> 환경변수 → 시스템별 index/host/source 매핑."""
from __future__ import annotations

import re
from typing import Mapping

from sysexplorer.domain.models import SplunkRoute

DEFAULT_PATTERN = r"^SPLUNK_ROUTE_(?P<name>[A-Z0-9_]+?)_(?P<field>INDEX|HOST|SOURCE|SOURCETYPE|DESC)$"


class SplunkRouteRegistry:
    def __init__(self, routes: list[SplunkRoute]):
        self._routes = {r.name.upper(): r for r in routes}

    @classmethod
    def from_env(cls, env: Mapping[str, str], pattern: str = DEFAULT_PATTERN) -> "SplunkRouteRegistry":
        rx = re.compile(pattern)
        raw: dict[str, dict[str, str]] = {}
        for key, value in env.items():
            m = rx.match(key)
            if m and value is not None and str(value).strip():
                raw.setdefault(m.group("name").upper(), {})[m.group("field").upper()] = str(value).strip()
        routes = []
        for name, f in sorted(raw.items()):
            if "INDEX" not in f:
                continue  # index 없는 라우트는 무시 (범위 강제가 불가능)
            routes.append(SplunkRoute(
                name=name, index=f["INDEX"], hosts=_split(f.get("HOST")), sources=_split(f.get("SOURCE")),
                sourcetype=f.get("SOURCETYPE"), description=f.get("DESC", ""),
            ))
        return cls(routes)

    def get(self, name: str) -> SplunkRoute | None:
        return self._routes.get((name or "").upper())

    def all(self) -> list[SplunkRoute]:
        return list(self._routes.values())

    def names(self) -> list[str]:
        return list(self._routes)


def _split(v: str | None) -> list[str]:
    return [x.strip() for x in (v or "").split(",") if x.strip()]
