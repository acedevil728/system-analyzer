from pathlib import Path

from typer.testing import CliRunner

from sysexplorer.interfaces import cli

FIX = Path(__file__).parent / "fixtures"


def _invoke(tmp_path, monkeypatch, *args):
    cfg = tmp_path / "settings.yaml"
    text = (FIX / "config" / "settings.yaml").read_text(encoding="utf-8").replace("./_work", str(tmp_path).replace("\\", "/"))
    cfg.write_text(text, encoding="utf-8")
    # base_dir = 설정 파일의 상위 폴더 → fixture 상대경로를 위해 설정을 fixtures/config 와 같은 깊이에 둠
    work_cfg = FIX / "config" / f"_tmp_{tmp_path.name}.yaml"
    work_cfg.write_text(text, encoding="utf-8")
    monkeypatch.setenv("SPLUNK_ROUTE_ORDER_API_PRD_INDEX", "order_prd")
    monkeypatch.setenv("SPLUNK_ROUTE_ORDER_API_PRD_DESC", "주문 API")
    cli._state.clear()
    try:
        return CliRunner().invoke(cli.app, ["--config", str(work_cfg), "--env-file", str(tmp_path / "none.env"), *args])
    finally:
        work_cfg.unlink(missing_ok=True)
        svc = cli._state.get("svc")
        if svc:
            svc.close()
        cli._state.clear()


def test_cli_sync_report(tmp_path, monkeypatch):
    r = _invoke(tmp_path, monkeypatch, "sync", "--report")
    assert r.exit_code == 0, r.output
    assert "[인덱싱] order/order-api" in r.output and "SQL 4 (SELECT 2, 동적 1" in r.output


def test_cli_routes_and_systems(tmp_path, monkeypatch):
    r = _invoke(tmp_path, monkeypatch, "routes")
    assert r.exit_code == 0 and "ORDER_API_PRD: 주문 API" in r.output
    r = _invoke(tmp_path, monkeypatch, "systems")
    assert "repo order-vue [vue/next-ui]" in r.output


def test_cli_knowledge_validate_empty(tmp_path, monkeypatch):
    r = _invoke(tmp_path, monkeypatch, "knowledge", "validate")
    assert r.exit_code == 0 and "오류 0건" in r.output
