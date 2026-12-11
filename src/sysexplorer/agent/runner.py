"""질문 1건 실행: Agent 호출 → 답변·근거·트레이스 → 지식 문서 저장 → 감사 로그."""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage

from sysexplorer.agent.builder import build_agent
from sysexplorer.agent.llm import make_chat_model
from sysexplorer.agent.middleware import RunContext, extract_text
from sysexplorer.app import Services
from sysexplorer.config import LlmProfile
from sysexplorer.domain.models import Evidence, KnowledgeEntry, ToolTrace

CITE_CODE = re.compile(r"\[code\]\s*`?([\w.\-]+:[^\s`:]+:\d+(?:-\d+)?)")
CITE_SQL = re.compile(r"\[sql\]\s*`?([\w.\-]+:[^\s`]+?#[0-9a-f]{8})")
LIMIT_MSG = re.compile(r"^Model call limits? exceeded", re.I)
CITE_LOG = re.compile(r"\[log\]\s*`?([A-Z0-9_]+)")


class AgentRunError(RuntimeError):
    """LLM 연결 실패 등으로 질문을 처리하지 못함 (지식 문서는 저장하지 않는다)."""


@dataclass
class AskResult:
    answer: str
    session_id: str
    profile: str
    evidence: list[Evidence] = field(default_factory=list)
    tool_trace: list[ToolTrace] = field(default_factory=list)
    knowledge_id: str | None = None
    usage: dict = field(default_factory=dict)
    forced_final: bool = False

    def to_dict(self) -> dict:
        return {
            "answer": self.answer, "session_id": self.session_id, "profile": self.profile,
            "evidence": [e.model_dump() for e in self.evidence],
            "tool_trace": [t.model_dump() for t in self.tool_trace],
            "knowledge_id": self.knowledge_id, "usage": self.usage, "forced_final": self.forced_final,
        }


class AgentRunner:
    def __init__(self, svc: Services, model_factory: Callable[[LlmProfile], BaseChatModel] | None = None,
                 checkpointer=None):
        self.svc = svc
        self.model_factory = model_factory or (lambda p: make_chat_model(p))
        self._agents: dict[str, object] = {}
        self._lock = threading.Lock()
        if checkpointer is None:
            from langgraph.checkpoint.sqlite import SqliteSaver

            path = svc.settings.resolve(svc.settings.paths.checkpoint_db)
            path.parent.mkdir(parents=True, exist_ok=True)
            checkpointer = SqliteSaver(sqlite3.connect(str(path), check_same_thread=False))
        self.checkpointer = checkpointer
        owners = svc.settings.resolve(svc.settings.paths.checkpoint_db).with_suffix(".owners.db")
        owners.parent.mkdir(parents=True, exist_ok=True)
        self._owners = sqlite3.connect(str(owners), check_same_thread=False)
        self._owners.execute("CREATE TABLE IF NOT EXISTS session_owner (session_id TEXT PRIMARY KEY, user TEXT, created TEXT)")
        self._owners.commit()

    # ------------------------------------------------------------------ 세션 소유자
    def session_owner(self, session_id: str) -> str | None:
        with self._lock:
            row = self._owners.execute("SELECT user FROM session_owner WHERE session_id=?", (session_id,)).fetchone()
        return row[0] if row else None

    def _claim(self, session_id: str, user: str) -> None:
        owner = self.session_owner(session_id)
        if owner is not None and owner != user:
            raise PermissionError("다른 사용자의 세션입니다. session_id 없이 새 세션으로 질문하세요.")
        if owner is None:
            with self._lock:
                self._owners.execute("INSERT OR IGNORE INTO session_owner VALUES (?,?,?)",
                                     (session_id, user, datetime.now().isoformat(timespec="seconds")))
                self._owners.commit()

    def _agent(self, profile_name: str):
        with self._lock:
            if profile_name not in self._agents:
                _, profile = self.svc.settings.profile(profile_name)
                model = self.model_factory(profile)
                summ_name = self.svc.settings.llm.summarizer_profile
                summarizer = self.model_factory(self.svc.settings.profile(summ_name)[1]) if summ_name else None
                self._agents[profile_name] = build_agent(self.svc, model, profile, self.checkpointer, summarizer)
            return self._agents[profile_name]

    def ask(self, question: str, profile: str | None = None, session_id: str | None = None, user: str = "anonymous",
            on_tool: Callable[[ToolTrace], None] | None = None) -> AskResult:
        question = (question or "").strip()
        if not question:
            raise ValueError("질문이 비어 있습니다.")
        profile_name, profile_cfg = self.svc.settings.profile(profile)
        session_id = session_id or uuid.uuid4().hex
        self._claim(session_id, user)
        agent = self._agent(profile_name)
        ctx = RunContext(on_tool=on_tool)
        a = self.svc.settings.agent
        try:
            state = agent.invoke(
                {"messages": [HumanMessage(content=question)]},
                config={"configurable": {"thread_id": session_id}, "recursion_limit": a.max_model_calls * 8 + 50},
                context=ctx,
            )
        except Exception as e:  # noqa: BLE001 - LLM/네트워크 오류를 호출자에게 일관된 형태로
            failed = AskResult(f"ERROR: {type(e).__name__}: {e}", session_id, profile_name, [], ctx.trace)
            self._audit(user, question, failed)
            raise AgentRunError(f"질문 처리 실패 ({profile_cfg.model}): {type(e).__name__}: {e}") from e
        msgs = state["messages"]
        run_msgs = _since_last_human(msgs)
        final = next((m for m in reversed(run_msgs) if isinstance(m, AIMessage) and not m.tool_calls), None)
        answer = extract_text(final).strip() if final else ""
        if LIMIT_MSG.match(answer):  # ModelCallLimitMiddleware 가 종료시킨 경우 (모델이 도구 제거 후에도 도구를 호출)
            answer, final = "", None
        if not answer:
            answer = "답변을 생성하지 못했습니다 (모델 호출 한도 도달 또는 오류). 도구 호출 트레이스를 확인하세요."
        usage = _sum_usage(run_msgs)
        evidence = self._evidence(answer, ctx)
        result = AskResult(answer, session_id, profile_name, evidence, ctx.trace, None, usage, ctx.forced_final)
        if a.save_knowledge and final is not None:
            result.knowledge_id = self._save_knowledge(question, result, profile_cfg.model)
        self._audit(user, question, result)
        return result

    def history(self, session_id: str, user: str | None = None) -> list[dict]:
        if user is not None:
            owner = self.session_owner(session_id)
            if owner is not None and owner != user:
                raise PermissionError("다른 사용자의 세션입니다.")
        cfg = {"configurable": {"thread_id": session_id}}
        snap = self.checkpointer.get_tuple(cfg)
        if not snap:
            return []
        msgs = snap.checkpoint.get("channel_values", {}).get("messages", [])
        out = []
        for m in msgs:
            role = {"human": "user", "ai": "assistant", "tool": "tool"}.get(m.type, m.type)
            item = {"role": role, "content": extract_text(m)}
            if isinstance(m, AIMessage) and m.tool_calls:
                item["tool_calls"] = [{"name": c["name"], "args": c["args"]} for c in m.tool_calls]
            out.append(item)
        return out

    # ------------------------------------------------------------------ 근거·지식·감사
    def _evidence(self, answer: str, ctx: RunContext) -> list[Evidence]:
        ev: list[Evidence] = []
        seen = set()

        def add(kind: str, ref: str, detail: str = "", commit: str | None = None):
            if (kind, ref) not in seen:
                seen.add((kind, ref))
                ev.append(Evidence(kind=kind, ref=ref, detail=detail, commit=commit))

        for m in CITE_CODE.finditer(answer):
            ref = m.group(1)
            add("code", ref, commit=self.svc.index.repo_commit(ref.split(":", 1)[0]))
        for m in CITE_SQL.finditer(answer):
            add("sql", m.group(1))
        for m in CITE_LOG.finditer(answer):
            add("log", m.group(1))
        for tool, args, text in ctx.tool_outputs:  # 실제로 조회한 데이터는 인용이 없어도 근거로 기록
            if text.startswith("ERROR"):
                continue
            if tool == "run_sql":
                add("sql", str(args.get("query_id")), detail=f"fragments={args.get('fragments') or []} params={args.get('params') or {}}")
            elif tool == "search_logs":
                add("log", str(args.get("route")), detail=f"terms={args.get('terms', '')} {args.get('earliest') or ''}~{args.get('latest') or ''}")
            elif tool == "read_file":
                repo = str(args.get("repo"))
                ref = f"{repo}:{args.get('path')}:{args.get('start_line', 1)}"
                if not any(e.kind == "code" and e.ref.startswith(f"{repo}:{args.get('path')}:") for e in ev):
                    add("code", ref, commit=self.svc.index.repo_commit(repo))
        return ev

    def _systems_touched(self, ctx_trace: list[ToolTrace]) -> list[str]:
        names: list[str] = []
        repo_sys = {r.name: s.name for s, r in self.svc.all_repos()}
        route_sys = {rt.upper(): s.name for s in self.svc.systems for rt in s.log_routes}
        for t in ctx_trace:
            cand = [t.args.get("system"), repo_sys.get(str(t.args.get("repo"))), route_sys.get(str(t.args.get("route", "")).upper())]
            qid = str(t.args.get("query_id", ""))
            if ":" in qid:
                cand.append(repo_sys.get(qid.split(":", 1)[0]))
            for c in cand:
                if c and c not in names:
                    names.append(c)
        return names

    def _save_knowledge(self, question: str, r: AskResult, model: str) -> str | None:
        tags = []
        for t in r.tool_trace:
            for key in ("keyword", "route"):
                v = t.args.get(key)
                if isinstance(v, str) and v and v not in tags and len(tags) < 10:
                    tags.append(v)
        trace_md = "\n".join(
            f"{t.step}. `{t.tool}` {json.dumps(t.args, ensure_ascii=False)[:300]} → {t.result_chars:,}자"
            + (" (잘림)" if t.truncated else "") + (" (오류)" if t.error else "") for t in r.tool_trace) or "(도구 호출 없음)"
        body = f"{r.answer}\n\n## 탐색 과정\n{trace_md}\n"
        entry = KnowledgeEntry(type="qa", title=question[:80], question=question, systems=self._systems_touched(r.tool_trace),
                               tags=tags, model=model, evidence=r.evidence, tool_trace=r.tool_trace, body=body)
        try:
            return self.svc.knowledge.save(entry)
        except OSError:
            return None

    def _audit(self, user: str, question: str, r: AskResult) -> None:
        d = self.svc.settings.resolve(self.svc.settings.paths.audit_dir)
        try:
            d.mkdir(parents=True, exist_ok=True)
            rec = {"time": datetime.now().isoformat(timespec="seconds"), "user": user, "session_id": r.session_id,
                   "profile": r.profile, "question": question, "knowledge_id": r.knowledge_id, "usage": r.usage,
                   "forced_final": r.forced_final, "tool_trace": [t.model_dump() for t in r.tool_trace]}
            line = self.svc.masker.apply(json.dumps(rec, ensure_ascii=False))
            with open(d / f"{datetime.now():%Y-%m-%d}.jsonl", "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass


def _since_last_human(msgs: list) -> list:
    for i in range(len(msgs) - 1, -1, -1):
        if isinstance(msgs[i], HumanMessage):
            return msgs[i + 1:]
    return msgs


def _sum_usage(msgs: list) -> dict:
    tot = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0, "model_calls": 0}
    for m in msgs:
        if isinstance(m, AIMessage):
            tot["model_calls"] += 1
            u = m.usage_metadata or {}
            for k in ("input_tokens", "output_tokens", "total_tokens"):
                tot[k] += int(u.get(k, 0) or 0)
    return tot
