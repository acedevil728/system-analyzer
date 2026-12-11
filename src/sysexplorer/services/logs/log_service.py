"""로그 검색 서비스 (search_logs 도구의 본체)."""
from __future__ import annotations

from datetime import datetime

from sysexplorer.services.logs.routes import SplunkRouteRegistry
from sysexplorer.services.logs.spl_guard import SplGuardError, build_spl, check_range
from sysexplorer.services.logs.splunk_client import LogSearchRequest, SplunkClient

MAX_RAW = 1000


class LogService:
    def __init__(self, routes: SplunkRouteRegistry, client: SplunkClient, max_range_days: int = 7,
                 default_earliest: str = "-24h", default_latest: str = "now", max_events: int = 200,
                 now_fn=datetime.now):
        self.routes = routes
        self.client = client
        self.max_range_days = max_range_days
        self.default_earliest = default_earliest
        self.default_latest = default_latest
        self.max_events = max_events
        self.now_fn = now_fn

    def describe_routes(self) -> str:
        if not self.routes.all():
            return "설정된 Splunk 라우트 없음 (환경변수 SPLUNK_ROUTE_<이름>_INDEX 등)."
        return "\n".join(
            f"- {r.name}: {r.description or '-'} (index={r.index}, host={','.join(r.hosts) or '*'}, "
            f"source={','.join(r.sources) or '*'})" for r in self.routes.all())

    def search(self, route: str, terms: str = "", earliest: str | None = None, latest: str | None = None,
               filter_spl: str | None = None, max_events: int = 50) -> str:
        r = self.routes.get(route)
        if r is None:
            return f"ERROR: 라우트 '{route}' 없음. 사용 가능: {', '.join(self.routes.names()) or '(없음)'}"
        earliest = earliest or self.default_earliest
        latest = latest or self.default_latest
        max_events = max(1, min(int(max_events or 50), self.max_events))
        try:
            e_dt, l_dt = check_range(earliest, latest, self.max_range_days, self.now_fn())
            spl = build_spl(r, terms, filter_spl, max_events)
        except SplGuardError as e:
            return f"ERROR: {e}"
        res = self.client.search(LogSearchRequest(spl=spl, route=r, terms=terms or "", filter_spl=filter_spl,
                                                  earliest=earliest, latest=latest, earliest_dt=e_dt, latest_dt=l_dt,
                                                  max_events=max_events))
        head = [f"route={r.name} 기간={e_dt:%Y-%m-%d %H:%M:%S} ~ {l_dt:%Y-%m-%d %H:%M:%S}", f"SPL: {spl}"]
        if res.error:
            return "\n".join(["ERROR: " + res.error, *head])
        head.append(f"결과 {len(res.events)}건" + (" (max_events 에서 잘림 - 조건/기간을 좁히세요)" if res.truncated else ""))
        if not res.events:
            head.append("(검색 결과 없음 - 키워드/기간/라우트를 바꿔 보세요)")
            return "\n".join(head)
        for ev in res.events:
            if ev.raw:
                raw = ev.raw if len(ev.raw) <= MAX_RAW else ev.raw[:MAX_RAW] + "…"
                head.append(f"[{ev.time}] {ev.host} {ev.source} | {raw}")
            else:  # stats/table 결과
                head.append(" | ".join(f"{k}={v}" for k, v in ev.fields.items()) or f"[{ev.time}]")
        return "\n".join(head)
