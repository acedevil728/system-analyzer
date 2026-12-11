"""심볼·SQL 카탈로그 저장소 (SQLite).

다중 서버 확장 시 같은 메서드 시그니처로 공유 DB 구현체를 추가한다 (설계 §11.1).
"""
from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from sysexplorer.domain.models import SqlFragment, SqlQuery, Symbol

SCHEMA = """
CREATE TABLE IF NOT EXISTS repos (
  repo TEXT PRIMARY KEY, system TEXT, commit_id TEXT, indexed_at TEXT, files INTEGER, failed TEXT
);
CREATE TABLE IF NOT EXISTS symbols (
  repo TEXT, path TEXT, name TEXT, name_lc TEXT, kind TEXT, line INTEGER, end_line INTEGER,
  container TEXT, signature TEXT, extra TEXT
);
CREATE INDEX IF NOT EXISTS ix_symbols_name ON symbols(name_lc);
CREATE INDEX IF NOT EXISTS ix_symbols_repo ON symbols(repo);
CREATE TABLE IF NOT EXISTS sql_queries (
  query_id TEXT PRIMARY KEY, repo TEXT, path TEXT, line INTEGER, method TEXT, statement TEXT,
  executable INTEGER, reason TEXT, dynamic INTEGER, uncertain INTEGER, binds TEXT, fragments TEXT,
  full_text TEXT, hash TEXT
);
CREATE INDEX IF NOT EXISTS ix_sql_repo ON sql_queries(repo);
CREATE INDEX IF NOT EXISTS ix_sql_hash ON sql_queries(hash);
CREATE TABLE IF NOT EXISTS sql_tables (query_id TEXT, repo TEXT, table_name TEXT, op TEXT);
CREATE INDEX IF NOT EXISTS ix_sql_tables_name ON sql_tables(table_name);
"""


class CodeIndexStore:
    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA)

    def close(self) -> None:
        self._conn.close()

    # ------------------------------------------------------------------ 쓰기
    def replace_repo(self, repo: str, commit: str | None, symbols: list[Symbol], queries: list[SqlQuery],
                     system: str | None = None, files: int = 0, failed: list[str] | None = None) -> None:
        with self._lock, self._conn:
            c = self._conn
            for t in ("symbols", "sql_queries", "sql_tables"):
                c.execute(f"DELETE FROM {t} WHERE repo = ?", (repo,))
            c.executemany(
                "INSERT INTO symbols VALUES (?,?,?,?,?,?,?,?,?,?)",
                [(s.repo, s.path, s.name, s.name.lower(), s.kind, s.line, s.end_line, s.container, s.signature, s.extra)
                 for s in symbols],
            )
            for q in queries:
                c.execute(
                    "INSERT OR REPLACE INTO sql_queries VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (q.query_id, q.repo, q.path, q.line, q.method, q.statement, int(q.executable), q.not_executable_reason,
                     int(q.dynamic), int(q.dynamic_uncertain), json.dumps(q.binds),
                     json.dumps([asdict(f) for f in q.fragments], ensure_ascii=False), q.full_text,
                     q.query_id.rsplit("#", 1)[-1]),
                )
                c.executemany("INSERT INTO sql_tables VALUES (?,?,?,?)", [(q.query_id, q.repo, t, op) for t, op in q.tables])
            c.execute(
                "INSERT OR REPLACE INTO repos VALUES (?,?,?,?,?,?)",
                (repo, system, commit, datetime.now().isoformat(timespec="seconds"), files, json.dumps(failed or [])),
            )

    # ------------------------------------------------------------------ 읽기
    def repo_commit(self, repo: str) -> str | None:
        row = self._q1("SELECT commit_id FROM repos WHERE repo = ?", (repo,))
        return row["commit_id"] if row else None

    def repo_info(self) -> list[dict]:
        return [dict(r) for r in self._q("SELECT * FROM repos ORDER BY repo")]

    def find_symbols(self, name: str, kind: str | None = None, repos: list[str] | None = None, limit: int = 30) -> list[Symbol]:
        name_lc = name.lower().strip()
        rows = []
        for cond, arg in (("name_lc = ?", name_lc), ("name_lc LIKE ?", f"%{name_lc}%"),
                          ("(signature LIKE ? OR extra LIKE ?)", f"%{name}%")):
            sql = f"SELECT * FROM symbols WHERE {cond}"
            args: list = [arg] if cond.count("?") == 1 else [arg, arg]
            sql, args = self._filter(sql, args, kind, repos)
            for r in self._q(sql + " ORDER BY repo, path, line LIMIT ?", args + [limit]):
                key = (r["repo"], r["path"], r["line"], r["kind"], r["name"])
                if key not in {(x["repo"], x["path"], x["line"], x["kind"], x["name"]) for x in rows}:
                    rows.append(r)
            if len(rows) >= limit:
                break
        return [self._sym(r) for r in rows[:limit]]

    def symbols_in_file(self, repo: str, path: str) -> list[Symbol]:
        return [self._sym(r) for r in self._q("SELECT * FROM symbols WHERE repo=? AND path=? ORDER BY line", (repo, path))]

    def find_sql(self, keyword: str, repos: list[str] | None = None, limit: int = 20) -> list[SqlQuery]:
        kw = keyword.strip()
        ids: list[str] = []
        for r in self._q_repo("SELECT DISTINCT query_id FROM sql_tables WHERE table_name = ?", [kw.upper()], repos):
            ids.append(r["query_id"])
        for r in self._q_repo("SELECT DISTINCT query_id FROM sql_tables WHERE table_name LIKE ?", [f"%{kw.upper()}%"], repos):
            if r["query_id"] not in ids:
                ids.append(r["query_id"])
        for r in self._q_repo("SELECT query_id FROM sql_queries WHERE method LIKE ? OR full_text LIKE ? OR path LIKE ?",
                              [f"%{kw}%", f"%{kw}%", f"%{kw}%"], repos):
            if r["query_id"] not in ids:
                ids.append(r["query_id"])
        return [q for q in (self.get_sql(i) for i in ids[:limit]) if q]

    def get_sql(self, query_id: str) -> SqlQuery | None:
        row = self._q1("SELECT * FROM sql_queries WHERE query_id = ?", (query_id,))
        if row is None and "#" in query_id:  # 줄 번호가 바뀐 경우 repo+path+hash 로 재탐색
            head, h = query_id.rsplit("#", 1)
            repo_path = head.rsplit(":", 1)[0]
            row = self._q1("SELECT * FROM sql_queries WHERE hash = ? AND query_id LIKE ?", (h, f"{repo_path}:%"))
            row = row or self._q1("SELECT * FROM sql_queries WHERE hash = ?", (h,))
        return self._sql(row) if row else None

    def find_tables(self, keyword: str, repos: list[str] | None = None, limit: int = 50) -> list[dict]:
        sql = ("SELECT table_name, SUM(CASE WHEN op='select' THEN 1 ELSE 0 END) AS select_cnt, "
               "SUM(CASE WHEN op!='select' THEN 1 ELSE 0 END) AS dml_cnt, COUNT(DISTINCT repo) AS repo_cnt "
               "FROM sql_tables WHERE table_name LIKE ?")
        args: list = [f"%{keyword.upper().strip()}%"]
        if repos:
            sql += f" AND repo IN ({','.join('?' * len(repos))})"
            args += repos
        sql += " GROUP BY table_name ORDER BY table_name LIMIT ?"
        return [dict(r) for r in self._q(sql, args + [limit])]

    def stats(self, repo: str) -> dict:
        one = lambda s: self._q1(s, (repo,))[0]  # noqa: E731
        return {
            "symbols": one("SELECT COUNT(*) FROM symbols WHERE repo=?"),
            "screens": one("SELECT COUNT(*) FROM symbols WHERE repo=? AND kind='screen'"),
            "api_routes": one("SELECT COUNT(*) FROM symbols WHERE repo=? AND kind='api_route'"),
            "sql": one("SELECT COUNT(*) FROM sql_queries WHERE repo=?"),
            "sql_select": one("SELECT COUNT(*) FROM sql_queries WHERE repo=? AND statement='select'"),
            "sql_dynamic": one("SELECT COUNT(*) FROM sql_queries WHERE repo=? AND dynamic=1"),
            "sql_not_executable_select": one("SELECT COUNT(*) FROM sql_queries WHERE repo=? AND statement='select' AND executable=0"),
            "sql_uncertain": one("SELECT COUNT(*) FROM sql_queries WHERE repo=? AND uncertain=1"),
            "tables": one("SELECT COUNT(DISTINCT table_name) FROM sql_tables WHERE repo=?"),
        }

    # ------------------------------------------------------------------ 내부
    def _filter(self, sql: str, args: list, kind: str | None, repos: list[str] | None) -> tuple[str, list]:
        if kind:
            sql += " AND kind = ?"
            args = args + [kind]
        if repos:
            sql += f" AND repo IN ({','.join('?' * len(repos))})"
            args = args + list(repos)
        return sql, args

    def _q_repo(self, sql: str, args: list, repos: list[str] | None):
        if repos:
            sql += f" AND repo IN ({','.join('?' * len(repos))})"
            args = args + list(repos)
        return self._q(sql, args)

    def _q(self, sql: str, args=()):
        with self._lock:
            return self._conn.execute(sql, tuple(args)).fetchall()

    def _q1(self, sql: str, args=()):
        with self._lock:
            return self._conn.execute(sql, tuple(args)).fetchone()

    @staticmethod
    def _sym(r) -> Symbol:
        return Symbol(r["repo"], r["path"], r["name"], r["kind"], r["line"], r["end_line"], r["container"],
                      r["signature"] or "", r["extra"] or "")

    def _sql(self, r) -> SqlQuery:
        tables = [(t["table_name"], t["op"]) for t in self._q("SELECT table_name, op FROM sql_tables WHERE query_id=?", (r["query_id"],))]
        return SqlQuery(
            query_id=r["query_id"], repo=r["repo"], path=r["path"], line=r["line"], method=r["method"],
            fragments=[SqlFragment(**f) for f in json.loads(r["fragments"])], binds=json.loads(r["binds"]),
            statement=r["statement"], tables=tables, dynamic=bool(r["dynamic"]), dynamic_uncertain=bool(r["uncertain"]),
            executable=bool(r["executable"]), not_executable_reason=r["reason"],
        )
