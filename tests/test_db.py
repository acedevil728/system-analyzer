import json

import httpx

from sysexplorer.config import DbApiSettings
from sysexplorer.domain.models import DbQueryRequest
from sysexplorer.services.db.client import HttpDbQueryClient
from sysexplorer.services.http_template import json_path, parse_verify, render

LIST_Q = "order-api:src/main/java/com/company/order/dao/OrderDao.java"


def _qid(services, method):
    return next(q.query_id for q in services.index.find_sql(method) if q.method and q.method.endswith(method))


def test_template_render_and_json_path():
    body = render({"sql": "{sql_text}", "params": "{params}", "n": "{max_rows}", "s": "ds={datasource}"},
                  {"sql_text": "SELECT 1", "params": {"a": 1}, "max_rows": 5, "datasource": "X"})
    assert body == {"sql": "SELECT 1", "params": {"a": 1}, "n": 5, "s": "ds=X"}
    assert json_path({"a": {"b": [{"c": 3}]}}, "$.a.b[0].c") == 3
    assert json_path({"a": 1}, "$.x.y", "d") == "d"
    assert parse_verify("false") is False and parse_verify("true") is True and parse_verify("/ca.pem") == "/ca.pem"


def test_http_client_maps_request_and_response():
    seen = {}

    def handler(request: httpx.Request):
        seen["body"] = json.loads(request.content)
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json={"data": {"rows": [{"A": 1, "B": "x"}, {"A": 2, "B": "y"}, {"A": 3, "B": "z"}]}})

    s = DbApiSettings(url="http://db/q", headers={"Authorization": "Bearer t"},
                      body={"sqlId": "{query_id}", "sql": "{sql_text}", "params": "{params}", "maxRows": "{max_rows}"},
                      response={"rows": "$.data.rows", "error": "$.error.message"})
    client = HttpDbQueryClient(s, http=httpx.Client(transport=httpx.MockTransport(handler)))
    res = client.execute(DbQueryRequest("DS", "q1", [], "SELECT A, B FROM T", {"a": "1"}, 2))
    assert seen["body"] == {"sqlId": "q1", "sql": "SELECT A, B FROM T", "params": {"a": "1"}, "maxRows": 2}
    assert seen["auth"] == "Bearer t"
    assert res.columns == ["A", "B"] and res.rows == [[1, "x"], [2, "y"]] and res.truncated


def test_http_client_error_paths():
    def handler(request):
        return httpx.Response(400, json={"error": {"message": "ORA-00942: table or view does not exist"}})

    s = DbApiSettings(url="http://db/q", response={"rows": "$.rows", "error": "$.error.message"})
    res = HttpDbQueryClient(s, http=httpx.Client(transport=httpx.MockTransport(handler))).execute(
        DbQueryRequest(None, "q", [], "SELECT 1 FROM DUAL", {}, 10))
    assert "ORA-00942" in res.error
    assert "미설정" in HttpDbQueryClient(DbApiSettings(url="")).execute(DbQueryRequest(None, "q", [], "x", {}, 1)).error


def test_run_sql_success_with_fragments(services):
    qid = _qid(services, "GetHistory")
    out = services.sql.run(qid, ["f2"], {"orderNo": "O20261210002", "status": "20"})
    assert "AND H.STATUS = :status" in out and "fromDt" not in out.split("```")[1]
    assert "user01" in out and "datasource=ORDER_19C" in out


def test_run_sql_missing_binds_not_executed(services):
    qid = _qid(services, "GetHistory")
    before = len(services.db_client.calls)
    out = services.sql.run(qid, ["f1"], {"orderNo": "O1"})
    assert out.startswith("ERROR: 바인드 변수 누락") and "fromDt" in out
    assert len(services.db_client.calls) == before


def test_run_sql_rejects_unsafe_and_unknown(services):
    qid = _qid(services, "selectOrderList")
    assert "unsafe" in services.sql.run(qid, ["f5"], {})
    assert "존재하지 않는 조각" in services.sql.run(qid, ["f99"], {})
    assert services.sql.run("nope:x:1#deadbeef", [], {}).startswith("ERROR: query_id")


def test_run_sql_dml_returns_table_and_sql(services):
    qid = _qid(services, "insertHistory")
    out = services.sql.run(qid, [], {})
    assert out.startswith("ERROR: 실행 불가") and "TB_ORDER_HIST(insert)" in out and "INSERT INTO TB_ORDER_HIST" in out


def test_run_sql_positional_bind_and_max_rows(services):
    qid = _qid(services, "findHistory")
    out = services.sql.run(qid, [], {"1": "O20261210002"}, max_rows=1)
    assert "결과: 1행 (max_rows 에서 잘림" in out


def test_run_sql_db_error_is_reported(services):
    qid = _qid(services, "btnSearch_Click")
    out = services.sql.run(qid, [], {"fromDt": "ERROR"})
    assert out.startswith("ERROR: DB API 오류") and "ORA-01858" in out


def test_find_sql_and_tables_text(services):
    out = services.sql.find_sql("TB_ORDER_HIST", None)
    assert "OrderDao.insertHistory" in out and "OrderHistoryRepository.GetHistory" in out
    assert "f1 conditional [조건: !string.IsNullOrEmpty(fromDt)]" in out
    tables = services.sql.find_tables("HIST", None)
    assert "TB_ORDER_HIST: SELECT 2 / DML 1 / repo 3" in tables
    assert "찾지 못했습니다" in services.sql.find_sql("ZZZ_NONE", None)
