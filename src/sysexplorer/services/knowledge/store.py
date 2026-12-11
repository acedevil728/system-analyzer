"""지식 저장소: data/knowledge/YYYY/MM/<id>.md (YAML front matter + Markdown 본문).

포맷 명세: docs/KNOWLEDGE_FORMAT.md. 사람·다른 생성형 AI 도 같은 포맷으로 파일을 추가할 수 있다.
"""
from __future__ import annotations

import re
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Callable

import yaml
from pydantic import ValidationError

from sysexplorer.domain.models import KnowledgeEntry
from sysexplorer.services.knowledge.search import Bm25, tokenize

FRONT_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", re.S)


class KnowledgeFormatError(ValueError):
    pass


def parse_entry(text: str, fallback_id: str = "") -> KnowledgeEntry:
    m = FRONT_RE.match(text.lstrip("﻿"))
    if not m:
        raise KnowledgeFormatError("YAML front matter(--- ... ---) 가 없습니다.")
    try:
        meta = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError as e:
        raise KnowledgeFormatError(f"front matter YAML 오류: {e}") from e
    if not isinstance(meta, dict):
        raise KnowledgeFormatError("front matter 는 key: value 형식이어야 합니다.")
    meta.setdefault("id", fallback_id)
    meta["body"] = m.group(2).strip()
    try:
        return KnowledgeEntry.model_validate(meta)
    except ValidationError as e:
        msgs = "; ".join(f"{'.'.join(str(x) for x in err['loc'])}: {err['msg']}" for err in e.errors())
        raise KnowledgeFormatError(msgs) from e


def render_entry(e: KnowledgeEntry) -> str:
    meta = e.model_dump(mode="json", exclude={"body"})
    if not meta.get("tool_trace"):
        meta.pop("tool_trace", None)
    front = yaml.safe_dump(meta, allow_unicode=True, sort_keys=False, width=1000)
    return f"---\n{front}---\n\n{e.body.strip()}\n"


class KnowledgeStore:
    def __init__(self, root: Path, masker: Callable[[str], str] | None = None):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.masker = masker or (lambda s: s)
        self._lock = threading.RLock()
        self._cache: dict[Path, tuple[float, KnowledgeEntry | None]] = {}

    # ------------------------------------------------------------------ 쓰기
    def save(self, entry: KnowledgeEntry) -> str:
        with self._lock:
            if not entry.id:
                entry.id = f"{entry.created:%Y%m%d}-{uuid.uuid4().hex[:8]}"
            path = self.root / f"{entry.created:%Y}" / f"{entry.created:%m}" / f"{entry.id}.md"
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(self.masker(render_entry(entry)), encoding="utf-8")
            tmp.replace(path)
            return entry.id

    # ------------------------------------------------------------------ 읽기
    def _files(self) -> list[Path]:
        return sorted(self.root.rglob("*.md"))

    def all(self) -> list[KnowledgeEntry]:
        out = []
        with self._lock:
            files = self._files()
            for p in list(self._cache):
                if p not in files:
                    del self._cache[p]
            for p in files:
                mtime = p.stat().st_mtime
                cached = self._cache.get(p)
                if cached and cached[0] == mtime:
                    if cached[1]:
                        out.append(cached[1])
                    continue
                try:
                    e = parse_entry(p.read_text(encoding="utf-8"), p.stem)
                except (KnowledgeFormatError, OSError, UnicodeDecodeError):
                    e = None
                self._cache[p] = (mtime, e)
                if e:
                    out.append(e)
        return out

    def get(self, entry_id: str) -> KnowledgeEntry | None:
        for p in self.root.rglob(f"{entry_id}.md"):
            return parse_entry(p.read_text(encoding="utf-8"), p.stem)
        return next((e for e in self.all() if e.id == entry_id), None)

    def search(self, query: str, systems: list[str] | None = None, limit: int = 5,
               include_inactive: bool = False) -> list[tuple[KnowledgeEntry, float]]:
        entries = [e for e in self.all() if include_inactive or e.status != "deprecated"]
        if systems:
            want = {s.lower() for s in systems}
            entries = [e for e in entries if not e.systems or want & {s.lower() for s in e.systems}]
        if not entries:
            return []
        docs = []
        for e in entries:
            head = " ".join([e.title, e.question or "", " ".join(e.tags), " ".join(e.systems)])
            docs.append(tokenize(head) * 2 + tokenize(e.body[:4000]))
        scores = Bm25(docs).scores(tokenize(query))
        ranked = sorted(zip(entries, scores), key=lambda x: (-x[1], -x[0].created.timestamp()))
        return [(e, s) for e, s in ranked if s > 0][:limit]

    def validate_all(self) -> list[str]:
        errors = []
        for p in self._files():
            try:
                parse_entry(p.read_text(encoding="utf-8"), p.stem)
            except (KnowledgeFormatError, UnicodeDecodeError) as e:
                errors.append(f"{p.relative_to(self.root).as_posix()}: {e}")
        return errors

    # ------------------------------------------------------------------ 도구용 출력
    def search_report(self, query: str, systems: list[str] | None, limit: int,
                      commit_of: Callable[[str], str | None]) -> str:
        hits = self.search(query, systems, limit)
        if not hits:
            return "관련 지식 문서 없음. 소스/DB/로그 도구로 직접 확인하세요."
        out = [f"관련 지식 {len(hits)}건 (점수 순). 근거가 바뀌었을 수 있으니 중요한 내용은 재확인하세요."]
        for e, score in hits:
            stale = []
            for ev in e.evidence:
                if ev.kind == "code" and ev.commit:
                    repo = ev.ref.split(":", 1)[0]
                    cur = commit_of(repo)
                    if cur and cur != ev.commit:
                        stale.append(repo)
            warn = f" ⚠ 근거 코드 변경됨({', '.join(sorted(set(stale)))}) - 재검증 필요" if stale else ""
            status = "" if e.status == "active" else f" [{e.status}]"
            body = " ".join(e.body.split())
            out.append(f"### [{e.id}] ({e.type}, {e.created:%Y-%m-%d}, score={score:.1f}){status}{warn}\n"
                       f"제목: {e.title}\n" + (f"질문: {e.question}\n" if e.question else "")
                       + f"시스템: {', '.join(e.systems) or '-'}  태그: {', '.join(e.tags) or '-'}\n"
                       + f"요약: {body[:700]}{'…' if len(body) > 700 else ''}\n"
                       + ("근거: " + "; ".join(f"{ev.kind}:{ev.ref}" for ev in e.evidence[:8]) if e.evidence else ""))
        return "\n\n".join(out)


def new_note(title: str, content: str, systems: list[str], tags: list[str], evidence: list[dict], author: str) -> KnowledgeEntry:
    from sysexplorer.domain.models import Evidence

    return KnowledgeEntry(type="note", title=title, systems=systems, tags=tags, author=author, created=datetime.now(),
                          evidence=[Evidence.model_validate(e) for e in evidence], body=content)
