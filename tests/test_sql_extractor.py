import pytest

from sysexplorer.services.code.sql_extractor import (
    SqlExtractor, assemble, extract_binds, extract_tables, sql_hash, statement_kind,
)
from sysexplorer.services.code.symbol_indexer import SymbolIndexer


def _extract(code: str, path: str = "X.cs"):
    syms = SymbolIndexer().extract("r", path, code)
    return SqlExtractor().extract("r", path, code, syms)


def test_java_concat_static_select():
    code = '''class A {
    public Map<String, Object> get(String no) {
        String sql = "SELECT A, B "
                   + "  FROM TB_X X "
                   + " WHERE X.NO = :no";
        return q(sql);
    }
}'''
    [q] = _extract(code, "A.java")
    assert [f.kind for f in q.fragments] == ["base"]
    assert q.binds == ["no"] and q.tables == [("TB_X", "select")] and q.executable and not q.dynamic
    assert q.method == "A.get"


def test_csharp_verbatim_and_conditional_append():
    code = '''class R {
    public DataTable Get(string a, string b) {
        var sql = @"SELECT *
                      FROM TB_Y
                     WHERE 1=1 ";
        if (!string.IsNullOrEmpty(a))
            sql += " AND A = :a ";
        if (b != null)
        {
            sql += " AND B = :b ";
        }
        sql += " ORDER BY A";
        return Query(sql);
    }
}'''
    [q] = _extract(code)
    kinds = [(f.kind, f.condition) for f in q.fragments]
    assert kinds == [("base", None), ("conditional", "!string.IsNullOrEmpty(a)"), ("conditional", "b != null"), ("always", None)]
    assert q.dynamic and q.executable


def test_java_text_block():
    code = 'class A {\n  public List<X> f() {\n    String sql = """\n        SELECT ID\n          FROM TB_Z\n         WHERE ID = ?\n        """;\n    return j.query(sql);\n  }\n}'
    [q] = _extract(code, "A.java")
    assert q.fragments[0].text.startswith("SELECT ID\n  FROM TB_Z")
    assert q.binds == ["?1"]


def test_stringbuilder_chain_and_unsafe_fragment():
    code = '''class A {
    public void f(String s, String c) {
        StringBuilder sb = new StringBuilder();
        sb.append("SELECT ID ").append("FROM TB_Q ");
        if (s != null) { sb.append(" AND S = :s "); }
        if (c != null) { sb.append(" AND C = '" + c + "' "); }
    }
}'''
    [q] = _extract(code, "A.java")
    assert [f.kind for f in q.fragments] == ["base", "always", "conditional", "unsafe"]
    assert "<expr:c>" in q.fragments[3].text
    assert q.executable  # unsafe 는 조건부라 선택만 안 하면 실행 가능


def test_unconditional_unsafe_makes_query_not_executable():
    code = 'class A { public void f(String t) { String sql = "SELECT * FROM " + t + " WHERE 1=1"; q(sql); } }'
    [q] = _extract(code, "A.java")
    assert not q.executable and "unsafe" in q.not_executable_reason


def test_csharp_interpolated_string_is_unsafe():
    code = 'class A { public void F(string id) { var sql = $"SELECT * FROM TB_A WHERE ID = \'{id}\'"; Q(sql); } }'
    [q] = _extract(code)
    assert q.fragments[0].kind == "unsafe" and "<expr:id>" in q.fragments[0].text


def test_sql_eq_sql_plus_append():
    code = 'class P { protected void B() { string sql = "SELECT A FROM T1 WHERE X = :x"; if (y) sql = sql + " AND Y = :y"; Q(sql); } }'
    [q] = _extract(code)
    assert [(f.kind, f.condition) for f in q.fragments] == [("base", None), ("conditional", "y")]


def test_dml_is_indexed_but_not_executable():
    code = 'class A { public int u() { String sql = "UPDATE TB_ORDER SET S = :s WHERE NO = :no"; return x(sql); } }'
    [q] = _extract(code, "A.java")
    assert q.statement == "update" and not q.executable and q.tables == [("TB_ORDER", "update")]


def test_direct_literal_in_call():
    code = 'class A { public void f() { jdbc.query("SELECT NAME FROM TB_CODE WHERE GRP = ?", m, g); } }'
    [q] = _extract(code, "A.java")
    assert q.tables == [("TB_CODE", "select")]


def test_non_sql_strings_ignored():
    code = 'class A { public void f() { String m = "select a value"; log.info("updated"); } }'
    assert _extract(code, "A.java") == []


def test_loop_marks_uncertain():
    code = '''class A { public void f(List<String> xs) {
        String sql = "SELECT * FROM TB_L WHERE 1=1";
        for (String x : xs) { sql += " OR X = :x"; }
    } }'''
    [q] = _extract(code, "A.java")
    assert q.dynamic_uncertain and q.fragments[1].condition.startswith("loop:")


def test_assemble_rules():
    code = '''class A { public void f(String s, String c) {
        StringBuilder sb = new StringBuilder("SELECT ID FROM TB_Q WHERE 1=1 ");
        if (s != null) sb.append(" AND S = :s ");
        if (c != null) sb.append(" AND C = '" + c + "' ");
    } }'''
    [q] = _extract(code, "A.java")
    sql, binds = assemble(q, [])
    assert "AND S" not in sql and binds == []
    sql, binds = assemble(q, ["f1"])
    assert "AND S = :s" in sql and binds == ["s"]
    with pytest.raises(ValueError, match="unsafe"):
        assemble(q, ["f2"])
    with pytest.raises(ValueError, match="존재하지 않는"):
        assemble(q, ["f9"])


def test_query_id_hash_stable_across_line_moves():
    code1 = 'class A { public void f() { String sql = "SELECT A FROM T WHERE B = :b"; } }'
    code2 = "\n\n\n" + code1
    [q1], [q2] = _extract(code1, "A.java"), _extract(code2, "A.java")
    assert q1.query_id != q2.query_id
    assert q1.query_id.split("#")[1] == q2.query_id.split("#")[1] == sql_hash(q1.full_text)


def test_sql_utils():
    assert extract_tables("SELECT * FROM A a, ORD.B b JOIN C c ON 1=1 WHERE x IN (SELECT 1 FROM D)") == [
        ("A", "select"), ("ORD.B", "select"), ("D", "select"), ("C", "select")]
    assert extract_tables("WITH T AS (SELECT 1 FROM REAL_T) SELECT * FROM T") == [("REAL_T", "select")]
    assert extract_tables("DELETE FROM TB_D WHERE 1=1") == [("TB_D", "delete")]
    assert extract_binds("SELECT TO_CHAR(D, 'HH24:MI:SS') FROM T WHERE A = :a AND B = :b AND C = :a") == ["a", "b"]
    assert statement_kind("WITH x AS (SELECT 1 FROM dual) SELECT * FROM x") == "select"


def test_fixture_repo_extraction(repos_dir):
    from sysexplorer.services.code.text_io import read_text

    rel = "src/main/java/com/company/order/dao/OrderDao.java"
    code = read_text(repos_dir / "order-api" / rel)
    qs = SqlExtractor().extract("order-api", rel, code, SymbolIndexer().extract("order-api", rel, code))
    by_method = {q.method: q for q in qs}
    lst = by_method["OrderDao.selectOrderList"]
    assert [f.kind for f in lst.fragments] == ["base", "always", "always", "conditional", "conditional", "unsafe", "always"]
    assert {t for t, _ in lst.tables} == {"TB_ORDER", "TB_CUSTOMER"}
    assert by_method["OrderDao.insertHistory"].tables == [("TB_ORDER_HIST", "insert")]


# ---------------------------------------------------------------- 리뷰 지적 회귀 테스트

def test_where_after_if_else_branches_is_kept():
    code = 'class A { public void f(int t) { String sql; if (t == 1) { sql = "SELECT A FROM T1"; } else { sql = "SELECT B FROM T2"; } sql += " WHERE ID = :id"; q(sql); } }'
    qs = _extract(code, "A.java")
    assert len(qs) == 2
    for q in qs:
        sql, binds = assemble(q, [])
        assert sql.endswith("WHERE ID = :id") and binds == ["id"]
        assert q.dynamic_uncertain


def test_if_else_chain_labels_and_exclusive_group():
    code = '''class A { public void f(boolean a, boolean b, int k) {
        String sql = "SELECT * FROM T WHERE 1=1";
        if (a) { sql += " AND A = 1"; if (b) { sql += " AND B = 1"; } }
        else { sql += " AND A = 2"; }
        if (k == 1) sql += " AND K = 1";
        else if (k == 2) sql += " AND K = 2";
        else sql += " AND K = 3";
        q(sql);
    } }'''
    [q] = _extract(code, "A.java")
    conds = {f.text.strip(): (f.condition, f.group) for f in q.fragments[1:]}
    assert conds["AND A = 2"][0] == "not(a)"
    assert conds["AND B = 1"][0] == "a && b"
    assert conds["AND A = 1"][1] == conds["AND A = 2"][1] == conds["AND B = 1"][1]
    assert conds["AND K = 2"][0] == "not(k == 1) && k == 2" and conds["AND K = 3"][0] == "not(k == 1 || k == 2)"
    k_ids = [f.id for f in q.fragments if f.text.strip().startswith("AND K")]
    with pytest.raises(ValueError, match="하나만"):
        assemble(q, k_ids[:2])
    sql, _ = assemble(q, [k_ids[1]])
    assert sql.endswith("AND K = 2")


def test_builder_clear_starts_new_query():
    code = '''class A { public void F() {
        var sb = new StringBuilder();
        sb.Append("SELECT A FROM T1 WHERE X = :x");
        Q(sb.ToString());
        sb.Clear();
        sb.Append("DELETE FROM T2 WHERE Y = :y");
        E(sb.ToString());
        sb.Length = 0;
        sb.Append("UPDATE T3 SET Z = 1");
    } }'''
    qs = _extract(code)
    assert [q.statement for q in qs] == ["select", "delete", "update"]
    assert qs[0].executable and "DELETE" not in qs[0].full_text


def test_appendformat_and_replace_are_unsafe():
    code = '''class A { public void F(string d) {
        var sb = new StringBuilder("SELECT * FROM EMP WHERE 1=1 ");
        sb.AppendFormat(" AND DEPT = '{0}'", d);
        Q(sb.ToString());
    } }'''
    [q] = _extract(code)
    assert q.fragments[-1].kind == "unsafe" and not q.executable
    code2 = 'class A { public void f(String t) { String sql = "SELECT * FROM T WHERE A = :a"; sql = sql.replace("T", t); q(sql); } }'
    [q2] = _extract(code2, "A.java")
    assert not q2.executable and "replace" in q2.fragments[-1].text


@pytest.mark.parametrize("sql,reason", [
    ("SELECT * FROM T WHERE ID = :id FOR UPDATE", "FOR UPDATE"),
    ("SELECT SQ_X.NEXTVAL FROM DUAL", "NEXTVAL"),
    ("SELECT * FROM T WHERE ID = '{0}'", "자리표시자"),
    ("SELECT * FROM T WHERE ID = '%s'", "자리표시자"),
])
def test_non_readonly_or_format_selects_not_executable(sql, reason):
    [q] = _extract(f'class A {{ public void f() {{ String sql = "{sql}"; q(sql); }} }}', "A.java")
    assert not q.executable and reason in q.not_executable_reason


def test_like_percent_is_not_placeholder():
    [q] = _extract('class A { public void f() { String sql = "SELECT * FROM T WHERE N LIKE \'%sales%\'"; q(sql); } }', "A.java")
    assert q.executable


def test_assemble_joins_fragments_exactly():
    code = '''class A { public void f(boolean x) { String sql = "SELECT * FROM T WHERE C IN ('A"; if (x) sql += "B')"; } }'''
    [q] = _extract(code, "A.java")
    sql, _ = assemble(q, ["f1"])
    assert sql.endswith("IN ('AB')")
