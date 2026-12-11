import os
import time
from pathlib import Path

from sysexplorer.services.masking import Masker, parse_rules

FIX = Path(__file__).parent / "fixtures" / "config" / "MASKING_RULES.md"


def test_parse_rules_from_markdown():
    rules, warnings = parse_rules(FIX.read_text(encoding="utf-8"))
    assert [r.name for r in rules] == ["휴대폰번호", "고객번호", "파이프포함"]  # 사용 N 제외, 잘못된 정규식 제외
    assert len(warnings) == 1 and "잘못된정규식" in warnings[0]


def test_apply_masks():
    m = Masker(FIX)
    out = m.apply("고객 CUST000123 연락처 010-1234-5678, ZZ1 ZZ2, ORDER 유지")
    assert out == "고객 CUST****** 연락처 010-****-5678, ZZ? ZZ?, ORDER 유지"


def test_reload_on_change(tmp_path):
    p = tmp_path / "rules.md"
    p.write_text("| 이름 | 정규식 | 치환 | 사용 |\n|---|---|---|---|\n| a | `secret` | `***` | Y |\n", encoding="utf-8")
    m = Masker(p)
    assert m.apply("my secret") == "my ***"
    p.write_text("| 이름 | 정규식 | 치환 | 사용 |\n|---|---|---|---|\n| a | `secret` | `***` | N |\n", encoding="utf-8")
    t = time.time() + 5
    os.utime(p, (t, t))
    assert m.apply("my secret") == "my secret"


def test_missing_file_is_noop(tmp_path):
    assert Masker(tmp_path / "none.md").apply("x") == "x"
    assert Masker(None).apply("x") == "x"


def test_project_rules_mask_credentials_only():
    root = Path(__file__).parents[1]
    rules, warnings = parse_rules((root / "config" / "MASKING_RULES.md").read_text(encoding="utf-8"))
    assert [r.name for r in rules] == ["URL 자격증명", "비밀값 문자열 리터럴", "연결문자열 비밀번호"] and warnings == []
    m = Masker(root / "config" / "MASKING_RULES.md")
    assert m.apply("url = https://svc:ghp_abc123@github.company.com/a.git") == "url = https://****:****@github.company.com/a.git"
    assert m.apply('Data Source=ORA;User Id=app;Password=s3cr3t;') == "Data Source=ORA;User Id=app;Password=****;"
    assert m.apply('private static final String API_KEY = "abcd1234";') == 'private static final String API_KEY = "****";'
    assert m.apply("var token = await _auth.GetTokenAsync();") == "var token = await _auth.GetTokenAsync();"
