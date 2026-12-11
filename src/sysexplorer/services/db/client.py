"""DB 조회 API 클라이언트. 규격 미정 → Protocol + Mock + 설정 템플릿 기반 HTTP 구현."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Protocol

import httpx

from sysexplorer.domain.models import DbQueryRequest, DbQueryResult
from sysexplorer.services.code.sql_extractor import normalize_sql
from sysexplorer.services.http_template import json_path, parse_verify, render


class DbQueryClient(Protocol):
    def execute(self, req: DbQueryRequest) -> DbQueryResult: ...


class MockDbQueryClient:
    """fixture JSON: [{"match": "FROM TB_X" | [..], "params": {..}?, "columns": [..], "rows": [[..]], "error": ".."?}]
    match 문자열이 모두 SQL(정규화, 대문자)에 포함되고 params 가 부분 일치하면 첫 항목을 반환. 없으면 빈 결과."""

    def __init__(self, fixture_path: Path | None):
        self.entries: list[dict] = []
        if fixture_path and Path(fixture_path).exists():
            self.entries = json.loads(Path(fixture_path).read_text(encoding="utf-8"))
        self.calls: list[DbQueryRequest] = []

    def execute(self, req: DbQueryRequest) -> DbQueryResult:
        self.calls.append(req)
        sql = normalize_sql(req.sql_text)
        for e in self.entries:
            matches = e.get("match", [])
            matches = [matches] if isinstance(matches, str) else matches
            if not all(normalize_sql(m) in sql for m in matches):
                continue
            if any(str(req.params.get(k, req.params.get(f"?{k}"))) != str(v) for k, v in (e.get("params") or {}).items()):
                continue
            if e.get("error"):
                return DbQueryResult(error=e["error"])
            rows = e.get("rows", [])
            return DbQueryResult(columns=e.get("columns", []), rows=rows[: req.max_rows], truncated=len(rows) > req.max_rows)
        return DbQueryResult(columns=[], rows=[])


class HttpDbQueryClient:
    def __init__(self, settings, http: httpx.Client | None = None):
        self.s = settings
        self.http = http or httpx.Client(timeout=settings.timeout_sec, verify=parse_verify(settings.verify_ssl))

    def execute(self, req: DbQueryRequest) -> DbQueryResult:
        if not self.s.url:
            return DbQueryResult(error="DB API URL 미설정 (settings.yaml db_api.url / 환경변수 DB_API_URL)")
        values: dict[str, Any] = {
            "datasource": req.datasource or "", "query_id": req.query_id, "fragment_ids": req.fragment_ids,
            "sql_text": req.sql_text, "params": req.params, "max_rows": req.max_rows,
        }
        tmpl = self.s.body
        if not self.s.send_max_rows and isinstance(tmpl, dict):
            tmpl = {k: v for k, v in tmpl.items() if v != "{max_rows}"}
        body = render(tmpl, values)
        t0 = time.monotonic()
        try:
            method = self.s.method.upper()
            if method == "GET":
                resp = self.http.get(self.s.url, params=body, headers=self.s.headers)
            else:
                resp = self.http.request(method, self.s.url, json=body, headers=self.s.headers)
            elapsed = int((time.monotonic() - t0) * 1000)
            try:
                data = resp.json()
            except ValueError:
                return DbQueryResult(error=f"HTTP {resp.status_code}: JSON 아님 - {resp.text[:300]}", elapsed_ms=elapsed)
        except httpx.HTTPError as e:
            return DbQueryResult(error=f"DB API 호출 실패: {e}")
        rmap = self.s.response
        err = json_path(data, rmap.get("error")) if rmap.get("error") else None
        if resp.status_code >= 400 or err:
            return DbQueryResult(error=f"HTTP {resp.status_code}: {err or str(data)[:300]}", elapsed_ms=elapsed)
        rows = (json_path(data, rmap["rows"], []) if rmap.get("rows") else data) or []
        columns = json_path(data, rmap["columns"], None) if rmap.get("columns") else None
        if rows and isinstance(rows[0], dict):
            columns = columns or list(rows[0].keys())
            rows = [[r.get(c) for c in columns] for r in rows]
        columns = columns or []
        truncated = len(rows) > req.max_rows
        return DbQueryResult(columns=list(columns), rows=rows[: req.max_rows], truncated=truncated, elapsed_ms=elapsed)
