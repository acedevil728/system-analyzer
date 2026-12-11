"""소스 SQL 조회·실행 서비스 (find_sql / find_tables / run_sql 도구의 본체)."""
from __future__ import annotations

from typing import Any

from sysexplorer.domain.models import DbQueryRequest, SqlQuery, SystemConfig
from sysexplorer.services.code.index_store import CodeIndexStore
from sysexplorer.services.code.sql_extractor import assemble
from sysexplorer.services.db.client import DbQueryClient

MAX_CELL = 200


class SqlService:
    def __init__(self, index: CodeIndexStore, client: DbQueryClient, systems: list[SystemConfig], default_max_rows: int = 100):
        self.index = index
        self.client = client
        self.default_max_rows = default_max_rows
        self.repo_system: dict[str, SystemConfig] = {r.name: s for s in systems for r in s.repos}

    # ------------------------------------------------------------------ 검색
    def find_sql(self, keyword: str, repos: list[str] | None, limit: int = 20) -> str:
        qs = self.index.find_sql(keyword, repos, limit + 1)
        if not qs:
            return f"'{keyword}' 와 관련된 SQL 을 찾지 못했습니다. 테이블명/메서드명/컬럼명을 바꿔 검색하거나 search_code 를 사용하세요."
        more = len(qs) > limit
        out = [f"SQL {min(len(qs), limit)}건{' (더 있음 - 범위를 좁히세요)' if more else ''}"]
        for q in qs[:limit]:
            out.append(self.describe(q))
        return "\n\n".join(out)

    def describe(self, q: SqlQuery, full: bool = True) -> str:
        sysc = self.repo_system.get(q.repo)
        head = [
            f"### query_id: {q.query_id}",
            f"- 위치: {q.repo}:{q.path}:{q.line}  메서드: {q.method or '-'}",
            f"- 종류: {q.statement.upper()}  실행가능: {'예' if q.executable else '아니오 (' + (q.not_executable_reason or '') + ')'}",
            f"- 테이블: {', '.join(f'{t}({op})' for t, op in q.tables) or '-'}",
            f"- 바인드 변수: {', '.join(q.binds) or '없음'}",
        ]
        if sysc:
            head.append(f"- DB: {sysc.db_datasource or '-'} (Oracle {sysc.db_version or '?'})")
        if q.dynamic_uncertain:
            head.append("- 주의: 반복문/복잡한 분기로 조각 추적이 불확실함 - 원본 코드를 read_file 로 확인하세요")
        if len(q.fragments) == 1:
            head.append("```sql\n" + q.fragments[0].text.strip() + "\n```")
        else:
            head.append("- 조각 (base/always 는 항상 포함, conditional 은 run_sql 의 fragments 로 선택, unsafe 는 선택 불가, "
                        "같은 배타그룹(if/else 체인)에서는 하나만 선택):")
            for f in q.fragments:
                cond = f" [조건: {f.condition}]" if f.condition else ""
                if f.group and f.kind == "conditional":
                    cond += f" [배타그룹 {f.group}]"
                head.append(f"  - {f.id} {f.kind}{cond} (line {f.line}): {' '.join(f.text.split())}")
        return "\n".join(head)

    def find_tables(self, keyword: str, repos: list[str] | None) -> str:
        rows = self.index.find_tables(keyword, repos)
        if not rows:
            return f"'{keyword}' 가 포함된 테이블명을 소스 SQL 에서 찾지 못했습니다."
        lines = [f"테이블 {len(rows)}개 (소스 SQL 기준, SELECT 수 / DML 수 / repo 수)"]
        lines += [f"- {r['table_name']}: SELECT {r['select_cnt']} / DML {r['dml_cnt']} / repo {r['repo_cnt']}" for r in rows]
        lines.append("※ find_sql(테이블명) 으로 해당 테이블을 쓰는 쿼리와 메서드를 볼 수 있습니다.")
        return "\n".join(lines)

    # ------------------------------------------------------------------ 실행
    def run(self, query_id: str, fragment_ids: list[str] | None, params: dict[str, Any] | None, max_rows: int | None = None) -> str:
        q = self.index.get_sql(query_id)
        if q is None:
            return f"ERROR: query_id '{query_id}' 없음. find_sql 로 query_id 를 먼저 확인하세요."
        if not q.executable:
            return (f"ERROR: 실행 불가 쿼리 - {q.not_executable_reason}\n"
                    f"테이블명과 SQL 원문으로 답변에 활용하세요:\n{self.describe(q)}")
        try:
            sql_text, required = assemble(q, fragment_ids)
        except ValueError as e:
            return f"ERROR: {e}"
        params = dict(params or {})
        normalized = _normalize_params(params, required)
        missing = [b for b in required if b not in normalized]
        if missing:
            return (f"ERROR: 바인드 변수 누락으로 실행하지 않았습니다: {', '.join(missing)}\n"
                    f"params 에 값을 넣어 다시 호출하세요 (위치 바인드 '?1' 은 키 '1' 또는 '?1').\n조합된 SQL:\n{sql_text}")
        max_rows = max(1, min(max_rows or self.default_max_rows, self.default_max_rows))
        sysc = self.repo_system.get(q.repo)
        req = DbQueryRequest(datasource=sysc.db_datasource if sysc else None, query_id=q.query_id,
                             fragment_ids=list(fragment_ids or []), sql_text=sql_text,
                             params={k: normalized[k] for k in required}, max_rows=max_rows)
        res = self.client.execute(req)
        header = [f"실행 SQL (query_id={q.query_id}, fragments={fragment_ids or []}, datasource={req.datasource}):",
                  "```sql", sql_text, "```", f"params: {req.params}"]
        if res.error:
            return "\n".join(["ERROR: DB API 오류 - " + res.error, *header])
        rows = res.rows[:max_rows]
        truncated = res.truncated or len(res.rows) > max_rows
        header.append(f"결과: {len(rows)}행{' (max_rows 에서 잘림 - 조건을 좁히세요)' if truncated else ''}"
                      + (f", {res.elapsed_ms}ms" if res.elapsed_ms else ""))
        if not rows:
            header.append("(조회 결과 없음)")
            return "\n".join(header)
        header.append(format_table(res.columns, rows))
        return "\n".join(header)


def _normalize_params(params: dict[str, Any], required: list[str]) -> dict[str, Any]:
    """키 대소문자 무시, ':name' / '@name' 표기 허용, 위치 바인드 '1' ↔ '?1'."""
    lower = {str(k).lstrip(":@").lower(): v for k, v in params.items()}
    out = {}
    for b in required:
        key = b.lstrip("?").lower() if b.startswith("?") else b.lower()
        for cand in (b.lower(), key):
            if cand in lower:
                out[b] = lower[cand]
                break
    return out


def format_table(columns: list[str], rows: list[list[Any]]) -> str:
    cols = columns or [f"c{i + 1}" for i in range(len(rows[0]))]

    def cell(v: Any) -> str:
        s = "" if v is None else str(v)
        s = s.replace("\n", " ").replace("|", "\\|")
        return s if len(s) <= MAX_CELL else s[:MAX_CELL] + "…"

    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    lines += ["| " + " | ".join(cell(v) for v in r) + " |" for r in rows]
    return "\n".join(lines)
