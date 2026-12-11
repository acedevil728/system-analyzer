import json
from datetime import datetime

import httpx
import pytest

from sysexplorer.config import HttpTemplate
from sysexplorer.domain.models import SplunkRoute
from sysexplorer.services.logs.log_service import LogService
from sysexplorer.services.logs.routes import SplunkRouteRegistry
from sysexplorer.services.logs.spl_guard import SplGuardError, build_spl, check_range
from sysexplorer.services.logs.splunk_client import LogSearchRequest, NativeSplunkClient, RelaySplunkClient

NOW = datetime(2026, 12, 11, 9, 0, 0)
ROUTE = SplunkRoute("ORDER_API_PRD", "order_prd", ["ordapi01", "ordapi02"], ["/app/logs/order-api*.log"])


def test_route_registry_from_env(route_env):
    reg = SplunkRouteRegistry.from_env(route_env)
    r = reg.get("order_api_prd")
    assert r.index == "order_prd" and r.hosts == ["ordapi01", "ordapi02"] and r.description == "주문 API 운영 로그"
    assert reg.names() == ["BILLING_PRD", "ORDER_API_PRD"]


def test_build_spl_forces_scope():
    spl = build_spl(ROUTE, 'orderNo=O1 "상태 변경"', "stats count by host", 50)
    assert spl.startswith('search index="order_prd" (host="ordapi01" OR host="ordapi02") (source="/app/logs/order-api*.log")')
    assert spl.endswith("| stats count by host | head 50")


@pytest.mark.parametrize("terms,filt", [
    ("index=other error", None),
    ("error | delete", None),
    ("error", "delete"),
    ("error", "search host=other"),
    ("error", "stats count [search index=x]"),
    ("`macro`", None),
    ("error", "outputlookup x.csv"),
])
def test_build_spl_rejects(terms, filt):
    with pytest.raises(SplGuardError):
        build_spl(ROUTE, terms, filt, 10)


def test_quoted_pipe_in_terms_is_allowed():
    assert '"a | b"' in build_spl(ROUTE, '"a | b"', None, 10)


def test_time_range_rules():
    e, l = check_range("-24h", "now", 7, NOW)
    assert (l - e).total_seconds() == 86400
    e, _ = check_range("-1d@d", "now", 7, NOW)
    assert e == datetime(2026, 12, 10)
    with pytest.raises(SplGuardError, match="허용 7일"):
        check_range("-10d", "now", 7, NOW)
    with pytest.raises(SplGuardError, match="시간 형식"):
        check_range("yesterday", "now", 7, NOW)
    with pytest.raises(SplGuardError, match="늦습니다"):
        check_range("2026-12-10T10:00:00", "2026-12-10T09:00:00", 7, NOW)


def test_mock_search_filters_route_time_terms(services):
    services.logs.now_fn = lambda: NOW
    out = services.logs.search("ORDER_API_PRD", "orderNo=O20261210002", "2026-12-10T00:00:00", "2026-12-11T00:00:00")
    assert "결과 1건" in out and "주문 상태 변경 실패" in out
    assert "라우트 범위 밖" not in out and "정산 실패" not in out


def test_log_service_errors(services):
    assert services.logs.search("NOPE", "x").startswith("ERROR: 라우트 'NOPE' 없음")
    assert "허용 7일" in services.logs.search("ORDER_API_PRD", "x", "-30d", "now")
    assert "결과 없음" in services.logs.search("ORDER_API_PRD", "zzzz-no-match", "2026-12-10T00:00:00", "2026-12-11T00:00:00")


def test_relay_client_template():
    seen = {}

    def handler(req):
        seen.update(json.loads(req.content))
        return httpx.Response(200, json={"results": [
            {"_time": "2026-12-10T10:00:00", "_raw": "line1", "host": "h1", "source": "s"},
            {"_time": "2026-12-10T10:00:01", "_raw": "line2", "host": "h1", "source": "s"}]})

    t = HttpTemplate(url="http://relay/search", body={"search": "{spl}", "from": "{earliest}", "count": "{max_events}", "idx": "{index}"},
                     response={"events": "$.results"})
    c = RelaySplunkClient(t, http=httpx.Client(transport=httpx.MockTransport(handler)))
    res = c.search(LogSearchRequest("search x | head 1", ROUTE, "x", None, "-1h", "now", NOW, NOW, 1))
    assert seen == {"search": "search x | head 1", "from": "-1h", "count": 1, "idx": "order_prd"}
    assert [e.raw for e in res.events] == ["line1"] and res.truncated


def test_native_client_parses_export_stream():
    lines = [
        {"preview": False, "result": {"_time": "2026-12-10T10:00:00", "_raw": "r1", "host": "h", "source": "s"}},
        {"preview": False, "result": {"host": "ordapi01", "count": "12"}},
    ]

    def handler(req):
        assert req.headers["authorization"] == "Bearer tok"
        assert b"output_mode=json" in req.content
        return httpx.Response(200, content="\n".join(json.dumps(l) for l in lines).encode())

    c = NativeSplunkClient("https://splunk:8089", "tok", http=httpx.Client(transport=httpx.MockTransport(handler)))
    res = c.search(LogSearchRequest("search x", ROUTE, "x", None, "-1h", "now", NOW, NOW, 10))
    assert res.events[0].raw == "r1" and res.events[1].fields == {"count": "12"}


def test_stats_result_formatting():
    class C:
        def search(self, req):
            from sysexplorer.domain.models import LogEvent, LogSearchResult
            return LogSearchResult(spl=req.spl, events=[LogEvent(time="", fields={"host": "ordapi01", "count": "3"})])

    out = LogService(SplunkRouteRegistry([ROUTE]), C(), now_fn=lambda: NOW).search("ORDER_API_PRD", "error", filter_spl="stats count by host")
    assert "host=ordapi01 | count=3" in out


# ---------------------------------------------------------------- 리뷰 지적 회귀 테스트

@pytest.mark.parametrize("terms,filt", [
    ("error", "search foo' | delete | outputlookup x.csv | search 'bar"),
    ("error", 'search a\\"b | delete | outputlookup append=t x.csv | search c\\"d'),
    ("error", 'map search="search index=secret"'),
    ("error", "search x \\| delete"),
    ("error", 'search "unterminated'),
    ("error daysago=365", None),
    ('error starttime="01/01/2020:00:00:00"', None),
    ("error searchtimespandays=400", None),
    ("error\n| delete", None),
    ("error", "eval index=\"x\""),
])
def test_guard_bypass_attempts_rejected(terms, filt):
    with pytest.raises(SplGuardError):
        build_spl(ROUTE, terms, filt, 10)


def test_quoted_pipe_in_filter_allowed():
    spl = build_spl(ROUTE, "error", 'search msg="a | b" | stats count by host', 10)
    assert spl.endswith('| search msg="a | b" | stats count by host | head 10')


@pytest.mark.parametrize("earliest", ["-1d@y", "-1d@mon", "-7d@w0", "-1h@q"])
def test_unsupported_snaps_rejected(earliest):
    with pytest.raises(SplGuardError, match="스냅"):
        check_range(earliest, "now", 7, NOW)


def test_supported_snaps():
    e, _ = check_range("-2h@h", "now", 7, NOW)
    assert e == datetime(2026, 12, 11, 7, 0, 0)
    e, _ = check_range("-30m@m", "now", 7, NOW)
    assert e == datetime(2026, 12, 11, 8, 30, 0)
