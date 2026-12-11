"""순수 도메인 모델 (프레임워크 독립).

Spring 전환 시 각 클래스는 Java record로 1:1 이식한다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

# --------------------------------------------------------------------------- 설정 모델

Stack = Literal[
    "csharp-wpf", "csharp-aspnet", "csharp-backend",
    "java-inhouse", "java-spring", "vue", "springboot", "other",
]


class RepoConfig(BaseModel):
    name: str
    url: str = ""
    branch: str = "master"
    stack: Stack = "other"
    role: str = "backend"
    local_path: str | None = None  # 지정 시 clone 대신 해당 경로를 그대로 사용 (테스트·수동 배치용)


class SystemConfig(BaseModel):
    name: str
    description: str = ""
    db_datasource: str | None = None
    db_version: str | None = None
    log_routes: list[str] = Field(default_factory=list)
    repos: list[RepoConfig] = Field(default_factory=list)


# --------------------------------------------------------------------------- 코드

SymbolKind = Literal[
    "class", "interface", "method", "property", "screen", "xaml_handler", "api_route", "vue_method",
]


@dataclass
class Symbol:
    repo: str
    path: str
    name: str
    kind: str
    line: int
    end_line: int
    container: str | None = None  # 소속 클래스/컴포넌트
    signature: str = ""
    extra: str = ""  # 라우트 경로, 화면 타이틀 등


@dataclass
class CodeHit:
    repo: str
    path: str
    line: int
    text: str

    def ref(self) -> str:
        return f"{self.repo}:{self.path}:{self.line}"


# --------------------------------------------------------------------------- SQL

FragmentKind = Literal["base", "always", "conditional", "unsafe"]
StatementKind = Literal["select", "insert", "update", "delete", "merge", "other"]


@dataclass
class SqlFragment:
    id: str  # f0, f1 ...
    kind: str
    text: str
    line: int
    condition: str | None = None
    group: str | None = None  # 같은 if/else 체인의 배타적 조각 묶음 (하나만 선택 가능)


@dataclass
class SqlQuery:
    query_id: str
    repo: str
    path: str
    line: int
    method: str | None
    fragments: list[SqlFragment]
    binds: list[str]
    statement: str
    tables: list[tuple[str, str]]  # (TABLE, op)
    dynamic: bool = False
    dynamic_uncertain: bool = False
    executable: bool = True
    not_executable_reason: str | None = None

    @property
    def full_text(self) -> str:
        return " ".join(f.text.strip() for f in self.fragments if f.text.strip())


@dataclass
class DbQueryRequest:
    datasource: str | None
    query_id: str
    fragment_ids: list[str]
    sql_text: str
    params: dict[str, Any]
    max_rows: int


@dataclass
class DbQueryResult:
    columns: list[str] = field(default_factory=list)
    rows: list[list[Any]] = field(default_factory=list)
    truncated: bool = False
    elapsed_ms: int = 0
    error: str | None = None


# --------------------------------------------------------------------------- 로그

@dataclass
class SplunkRoute:
    name: str
    index: str
    hosts: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    sourcetype: str | None = None
    description: str = ""


@dataclass
class LogEvent:
    time: str
    host: str = ""
    source: str = ""
    raw: str = ""
    fields: dict[str, Any] = field(default_factory=dict)


@dataclass
class LogSearchResult:
    spl: str
    events: list[LogEvent] = field(default_factory=list)
    truncated: bool = False
    error: str | None = None


# --------------------------------------------------------------------------- 지식 / 트레이스

EvidenceKind = Literal["code", "sql", "log", "knowledge", "note"]


class Evidence(BaseModel):
    kind: str
    ref: str  # code: repo:path:line / sql: query_id / log: route
    commit: str | None = None
    detail: str = ""


class ToolTrace(BaseModel):
    step: int
    tool: str
    args: dict[str, Any]
    elapsed_ms: int
    result_chars: int
    truncated: bool = False
    error: bool = False


class KnowledgeEntry(BaseModel):
    id: str = ""
    type: Literal["qa", "note"] = "qa"
    title: str
    question: str | None = None
    systems: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    created: datetime = Field(default_factory=datetime.now)
    author: str = "sysexplorer"
    model: str | None = None
    evidence: list[Evidence] = Field(default_factory=list)
    tool_trace: list[ToolTrace] = Field(default_factory=list)
    status: Literal["active", "stale", "deprecated"] = "active"
    body: str = ""  # Markdown 본문
