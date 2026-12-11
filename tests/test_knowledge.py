from datetime import datetime, timedelta

from sysexplorer.domain.models import Evidence, KnowledgeEntry
from sysexplorer.services.knowledge.search import tokenize
from sysexplorer.services.knowledge.store import KnowledgeStore, parse_entry, render_entry


def _entry(title, body, **kw):
    return KnowledgeEntry(title=title, body=body, systems=kw.pop("systems", ["order"]), **kw)


def test_save_get_roundtrip(tmp_path):
    store = KnowledgeStore(tmp_path)
    e = _entry("주문 이력 화면", "## 답변\n이력은 TB_ORDER_HIST", question="주문 이력 화면 있어?", tags=["이력"],
               evidence=[Evidence(kind="code", ref="order-wpf:Views/OrderHistoryWindow.xaml:1", commit="abc")])
    kid = store.save(e)
    files = list(tmp_path.rglob("*.md"))
    assert len(files) == 1 and files[0].stem == kid and files[0].parent.name == f"{e.created:%m}"
    got = store.get(kid)
    assert got.title == "주문 이력 화면" and got.evidence[0].commit == "abc" and "TB_ORDER_HIST" in got.body


def test_korean_bigram_search_ranking(tmp_path):
    store = KnowledgeStore(tmp_path)
    store.save(_entry("정산 배치 실패 원인", "정산 배치가 실패한 이유"))
    store.save(_entry("주문 이력 조회 화면", "OrderHistoryWindow 에서 TB_ORDER_HIST 조회"))
    store.save(_entry("주문 상태 코드", "90 은 취소"))
    hits = store.search("주문 이력 보는 화면 있나요")
    assert hits[0][0].title == "주문 이력 조회 화면"
    assert "hist" in tokenize("TB_ORDER_HIST") and "이력" in tokenize("주문이력")


def test_search_filters_systems_and_deprecated(tmp_path):
    store = KnowledgeStore(tmp_path)
    store.save(_entry("정산 문서", "정산", systems=["billing"]))
    store.save(_entry("주문 문서 폐기", "주문", status="deprecated"))
    assert store.search("문서", systems=["order"]) == []


def test_invalid_front_matter_reported_and_skipped(tmp_path):
    store = KnowledgeStore(tmp_path)
    store.save(_entry("정상", "본문"))
    (tmp_path / "bad.md").write_text("---\ntype: weird\n---\n본문", encoding="utf-8")
    (tmp_path / "nofront.md").write_text("그냥 텍스트", encoding="utf-8")
    errors = store.validate_all()
    assert len(errors) == 2 and any("title" in e for e in errors) and any("front matter" in e for e in errors)
    assert [e.title for e in store.all()] == ["정상"]


def test_handwritten_entry_by_other_ai_is_accepted(tmp_path):
    text = """---
title: 주문 상태코드 의미
type: note
systems: [order]
tags: [코드, 상태]
created: 2026-12-01T10:00:00
author: 사람
evidence:
  - kind: sql
    ref: "order-svc:Repositories/OrderHistoryRepository.cs:27#0a026d91"
---
10 접수, 20 결제완료, 30 출고, 90 취소
"""
    e = parse_entry(text)
    assert e.type == "note" and e.evidence[0].kind == "sql"
    assert parse_entry(render_entry(e)).title == e.title


def test_search_report_marks_stale_code(tmp_path):
    store = KnowledgeStore(tmp_path)
    store.save(_entry("이력 화면", "이력", evidence=[Evidence(kind="code", ref="order-wpf:a.cs:1", commit="old")]))
    out = store.search_report("이력 화면", None, 5, commit_of=lambda repo: "new")
    assert "⚠ 근거 코드 변경됨(order-wpf)" in out


def test_masking_applied_on_save(tmp_path):
    store = KnowledgeStore(tmp_path, masker=lambda s: s.replace("010-1234-5678", "010-****-5678"))
    kid = store.save(_entry("고객", "연락처 010-1234-5678"))
    assert "010-****-5678" in store.get(kid).body


def test_newer_entry_wins_tie(tmp_path):
    store = KnowledgeStore(tmp_path)
    old = _entry("같은 제목", "같은 본문", created=datetime.now() - timedelta(days=3))
    new = _entry("같은 제목", "같은 본문")
    store.save(old)
    nid = store.save(new)
    assert store.search("같은 제목")[0][0].id == nid
