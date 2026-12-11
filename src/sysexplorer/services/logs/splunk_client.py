"""Splunk 검색 클라이언트: Mock / 사내 중계 API(템플릿) / Splunk 기본 REST(export)."""
from __future__ import annotations

import fnmatch
import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol

import httpx

from sysexplorer.domain.models import LogEvent, LogSearchResult, SplunkRoute
from sysexplorer.services.http_template import json_path, parse_verify, render


@dataclass
class LogSearchRequest:
    spl: str  # 가드를 통과한 완성 SPL ("search index=... | head N")
    route: SplunkRoute
    terms: str
    filter_spl: str | None
    earliest: str
    latest: str
    earliest_dt: datetime
    latest_dt: datetime
    max_events: int


class SplunkClient(Protocol):
    def search(self, req: LogSearchRequest) -> LogSearchResult: ...


class MockSplunkClient:
    """fixture JSONL: {"_time": ISO, "index", "host", "source", "_raw"}. 라우트·시간·키워드(AND, 대소문자 무시)로 필터."""

    def __init__(self, fixture_path: Path | None):
        self.events: list[dict] = []
        if fixture_path and Path(fixture_path).exists():
            for line in Path(fixture_path).read_text(encoding="utf-8").splitlines():
                if line.strip():
                    self.events.append(json.loads(line))
        self.calls: list[LogSearchRequest] = []

    def search(self, req: LogSearchRequest) -> LogSearchResult:
        self.calls.append(req)
        r = req.route
        words = [w.strip('"').lower() for w in _split_terms(req.terms) if w.upper() not in ("AND", "OR", "NOT")]
        out = []
        for e in sorted(self.events, key=lambda x: x["_time"], reverse=True):
            t = datetime.fromisoformat(e["_time"]).replace(tzinfo=None)
            if not (req.earliest_dt <= t <= req.latest_dt):
                continue
            if e.get("index") != r.index:
                continue
            if r.hosts and not any(fnmatch.fnmatch(e.get("host", ""), h) for h in r.hosts):
                continue
            if r.sources and not any(fnmatch.fnmatch(e.get("source", ""), s) for s in r.sources):
                continue
            raw = e.get("_raw", "")
            if not all(fnmatch.fnmatch(raw.lower(), f"*{w}*") for w in words):
                continue
            out.append(LogEvent(time=e["_time"], host=e.get("host", ""), source=e.get("source", ""), raw=raw))
        truncated = len(out) > req.max_events
        return LogSearchResult(spl=req.spl, events=out[: req.max_events], truncated=truncated)


class RelaySplunkClient:
    """사내 중계 API. settings.splunk.relay 템플릿으로 요청/응답을 맞춘다."""

    def __init__(self, tmpl, http: httpx.Client | None = None):
        self.t = tmpl
        self.http = http or httpx.Client(timeout=tmpl.timeout_sec, verify=parse_verify(tmpl.verify_ssl))

    def search(self, req: LogSearchRequest) -> LogSearchResult:
        if not self.t.url:
            return LogSearchResult(spl=req.spl, error="Splunk 중계 API URL 미설정 (SPLUNK_RELAY_URL)")
        r = req.route
        values = {"spl": req.spl, "earliest": req.earliest, "latest": req.latest, "max_events": req.max_events,
                  "route": r.name, "index": r.index, "hosts": r.hosts, "sources": r.sources, "sourcetype": r.sourcetype or ""}
        body = render(self.t.body, values)
        try:
            if self.t.method.upper() == "GET":
                resp = self.http.get(self.t.url, params=body, headers=self.t.headers)
            else:
                resp = self.http.request(self.t.method.upper(), self.t.url, json=body, headers=self.t.headers)
            data = resp.json()
        except (httpx.HTTPError, ValueError) as e:
            return LogSearchResult(spl=req.spl, error=f"Splunk 중계 API 호출 실패: {e}")
        m = self.t.response
        err = json_path(data, m.get("error")) if m.get("error") else None
        if resp.status_code >= 400 or err:
            return LogSearchResult(spl=req.spl, error=f"HTTP {resp.status_code}: {err or str(data)[:300]}")
        items = json_path(data, m.get("events"), []) or []
        return LogSearchResult(spl=req.spl, events=[_event(i, m) for i in items[: req.max_events]],
                               truncated=len(items) > req.max_events)


class NativeSplunkClient:
    """Splunk 기본 REST: POST {base}/services/search/v2/jobs/export (output_mode=json, Bearer 토큰)."""

    def __init__(self, base_url: str, token: str, verify: bool | str = True, timeout: int = 120, http: httpx.Client | None = None):
        self.base = base_url.rstrip("/")
        self.headers = {"Authorization": f"Bearer {token}"} if token else {}
        self.http = http or httpx.Client(timeout=timeout, verify=parse_verify(verify))

    def search(self, req: LogSearchRequest) -> LogSearchResult:
        if not self.base:
            return LogSearchResult(spl=req.spl, error="SPLUNK_BASE_URL 미설정")
        data = {"search": req.spl, "earliest_time": req.earliest, "latest_time": req.latest, "output_mode": "json"}
        events: list[LogEvent] = []
        try:
            with self.http.stream("POST", f"{self.base}/services/search/v2/jobs/export", data=data, headers=self.headers) as resp:
                if resp.status_code >= 400:
                    resp.read()
                    return LogSearchResult(spl=req.spl, error=f"HTTP {resp.status_code}: {resp.text[:300]}")
                for line in resp.iter_lines():
                    if not line.strip():
                        continue
                    try:
                        obj = json.loads(line)
                    except ValueError:
                        continue
                    if obj.get("messages") and not obj.get("result"):
                        errs = [m.get("text") for m in obj["messages"] if m.get("type") in ("ERROR", "FATAL")]
                        if errs:
                            return LogSearchResult(spl=req.spl, error="; ".join(errs))
                    res = obj.get("result")
                    if res is None or obj.get("preview"):
                        continue
                    events.append(_event(res, {"event_time": "_time", "event_raw": "_raw", "event_host": "host", "event_source": "source"}))
                    if len(events) > req.max_events:
                        break
        except httpx.HTTPError as e:
            return LogSearchResult(spl=req.spl, error=f"Splunk REST 호출 실패: {e}")
        return LogSearchResult(spl=req.spl, events=events[: req.max_events], truncated=len(events) > req.max_events)


def _event(item: dict, m: dict) -> LogEvent:
    tk, rk, hk, sk = (m.get("event_time", "_time"), m.get("event_raw", "_raw"), m.get("event_host", "host"),
                      m.get("event_source", "source"))
    fields = {k: v for k, v in item.items() if k not in (tk, rk, hk, sk) and not str(k).startswith("_")}
    return LogEvent(time=str(item.get(tk, "")), host=str(item.get(hk, "")), source=str(item.get(sk, "")),
                    raw=str(item.get(rk, "")), fields=fields)


def _split_terms(terms: str) -> list[str]:
    import shlex

    try:
        return shlex.split(terms or "")
    except ValueError:
        return (terms or "").split()
