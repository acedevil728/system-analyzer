from pathlib import Path

from sysexplorer.services.code.code_search import CodeSearcher, log_fragments, route_pattern
from sysexplorer.services.code.symbol_indexer import SymbolIndexer
from sysexplorer.services.code.text_io import read_text

REPOS = Path(__file__).parent / "fixtures" / "repos"
CP949_FILE = REPOS / "order-svc" / "Repositories" / "OrderHistoryRepository.cs"


def _searcher() -> CodeSearcher:
    return CodeSearcher({p.name: p for p in REPOS.iterdir()}, use_rg=False)


def _symbols(repo: str, rel: str):
    return SymbolIndexer().extract(repo, rel, read_text(REPOS / repo / rel))


def test_cp949_file_is_decoded():
    raw = CP949_FILE.read_bytes()
    try:
        raw.decode("utf-8")
        raise AssertionError("fixture 가 CP949 가 아님")
    except UnicodeDecodeError:
        pass
    assert "주문 이력 조회 저장소" in read_text(CP949_FILE)


def test_csharp_methods_and_end_lines():
    syms = {s.name: s for s in _symbols("order-svc", "Repositories/OrderHistoryRepository.cs")}
    m = syms["GetHistory"]
    assert m.kind == "method" and m.container == "OrderHistoryRepository"
    assert (m.line, m.end_line) == (9, 23)


def test_csharp_web_api_route():
    routes = [s for s in _symbols("order-svc", "Controllers/OrderHistoryController.cs") if s.kind == "api_route"]
    assert [(r.name, r.extra) for r in routes] == [("/api/order/history", "GET -> GetHistory")]


def test_xaml_screen_and_handler():
    syms = _symbols("order-wpf", "Views/OrderHistoryWindow.xaml")
    screen = next(s for s in syms if s.kind == "screen")
    assert screen.name == "OrderHistoryWindow"
    assert "title=주문 이력 조회" in screen.extra and "Histories" in screen.extra
    assert any(s.kind == "xaml_handler" and s.name == "BtnSearch_Click" for s in syms)


def test_aspx_screen():
    screen = next(s for s in _symbols("order-web", "OrderSearch.aspx") if s.kind == "screen")
    assert screen.name == "OrderSearch" and "title=주문 조회" in screen.extra


def test_spring_route_and_inhouse_annotation():
    r = [s for s in _symbols("order-next", "src/main/java/com/company/order/next/OrderHistoryController.java") if s.kind == "api_route"]
    assert r[0].name == "/api/v2/orders/{orderNo}/history" and r[0].extra == "GET -> history"
    fw = [s for s in _symbols("order-api", "src/main/java/com/company/order/service/OrderService.java") if s.kind == "api_route"]
    assert ("ORD.changeStatus", "@FwService -> changeStatus") in [(s.name, s.extra) for s in fw]


def test_java_generic_return_type_method():
    names = [s.name for s in _symbols("order-api", "src/main/java/com/company/order/dao/OrderDao.java") if s.kind == "method"]
    assert names == ["selectOrder", "selectOrderList", "updateStatus", "insertHistory"]


def test_vue_screen_methods_and_router():
    syms = _symbols("order-vue", "src/views/OrderHistory.vue")
    screen = next(s for s in syms if s.kind == "screen")
    assert screen.name == "OrderHistory" and "title=주문 이력" in screen.extra
    assert "GET /api/v2/orders/${orderNo}/history" in screen.extra
    assert any(s.kind == "vue_method" and s.name == "fetchHistory" for s in syms)
    route = next(s for s in _symbols("order-vue", "src/router/index.js") if s.kind == "ui_route")
    assert route.name == "/order/history" and route.extra == "component=OrderHistory"


def test_search_returns_repo_path_line_and_glob():
    hits, total = _searcher().search("TB_ORDER_HIST", max_results=50)
    refs = {h.ref() for h in hits}
    assert "order-svc:Repositories/OrderHistoryRepository.cs:12" in refs  # CP949 파일도 검색됨
    assert total == len(hits)
    only_java, _ = _searcher().search("TB_ORDER_HIST", path_glob="*.java")
    assert only_java and all(h.path.endswith(".java") for h in only_java)


def test_search_korean_in_cp949_file():
    hits, _ = _searcher().search("이력 조회 orderNo", repos=["order-svc"])
    assert [h.line for h in hits] == [21]


def test_search_unknown_repo_and_bad_regex():
    s = _searcher()
    for kwargs in ({"repos": ["nope"]}, {"regex": True}):
        try:
            s.search("([", **kwargs) if kwargs.get("regex") else s.search("x", **kwargs)
        except ValueError:
            continue
        raise AssertionError(kwargs)


def test_read_file_bounds_and_traversal():
    s = _searcher()
    lines, total = s.read_file("order-svc", "Repositories/OrderHistoryRepository.cs", 9, 11)
    assert len(lines) == 3 and total >= 30 and "GetHistory" in lines[0]
    try:
        s.read_file("order-svc", "../order-api/pom.xml")
    except ValueError:
        pass
    else:
        raise AssertionError


def test_find_usages_excludes_definition():
    hits, _ = _searcher().find_usages("selectOrderList")
    refs = [h.ref() for h in hits]
    assert refs == ["order-api:src/main/java/com/company/order/service/OrderService.java:30"]


def test_find_usages_of_route_matches_template_literals():
    hits, _ = _searcher().find_usages("/api/v2/orders/{orderNo}/history")
    assert any(h.repo == "order-vue" for h in hits)
    hits2, _ = _searcher().find_usages("/api/order/history")
    assert any(h.repo == "order-wpf" for h in hits2)
    assert route_pattern("/a/{id}/b").startswith("/?a/")


def test_log_fragments_strip_variables():
    line = "2026-12-10 09:15:02.123 ERROR [http-nio-8080-exec-3] c.c.o.dao.OrderDao - 주문 상태 변경 실패. orderNo=O20261210001, status=30"
    frags = log_fragments(line)
    assert frags[0] == "주문 상태 변경 실패. orderNo="
    assert "status=" in frags and not any("2026" in f or "ERROR" in f for f in frags)


def test_find_log_origin_prefers_logger_line():
    ranked, frags = _searcher().find_log_origin(
        "2026-12-10 09:15:02 WARN [main] OrderService - 취소된 주문은 상태를 변경할 수 없습니다. orderNo=O20261210009")
    top = ranked[0]["hit"]
    assert top.ref() == "order-api:src/main/java/com/company/order/service/OrderService.java:21"
    assert frags
