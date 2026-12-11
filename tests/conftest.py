from __future__ import annotations

import shutil
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture()
def fixtures_dir() -> Path:
    return FIXTURES


@pytest.fixture()
def repos_dir() -> Path:
    return FIXTURES / "repos"


@pytest.fixture()
def test_settings(tmp_path):
    """fixture 설정을 tmp_path 작업 디렉터리로 돌려 테스트 간 격리."""
    from sysexplorer.config import load_settings

    s = load_settings(FIXTURES / "config" / "settings.yaml", env={})
    s.paths.repos_dir = tmp_path / "repos"
    s.paths.index_db = tmp_path / "index.db"
    s.paths.knowledge_dir = tmp_path / "knowledge"
    s.paths.checkpoint_db = tmp_path / "checkpoints.db"
    s.paths.audit_dir = tmp_path / "audit"
    return s


@pytest.fixture()
def route_env() -> dict[str, str]:
    return {
        "SPLUNK_ROUTE_ORDER_API_PRD_INDEX": "order_prd",
        "SPLUNK_ROUTE_ORDER_API_PRD_HOST": "ordapi01, ordapi02",
        "SPLUNK_ROUTE_ORDER_API_PRD_SOURCE": "/app/logs/order-api*.log",
        "SPLUNK_ROUTE_ORDER_API_PRD_DESC": "주문 API 운영 로그",
        "SPLUNK_ROUTE_BILLING_PRD_INDEX": "bill_prd",
        "UNRELATED": "x",
    }


@pytest.fixture()
def services(test_settings, route_env):
    """fixture repo 가 인덱싱된 Services."""
    from sysexplorer.app import build_services, sync_and_index

    svc = build_services(test_settings, env=route_env)
    sync_and_index(svc)
    yield svc
    svc.close()


def copy_repo(src: Path, dst: Path) -> Path:
    shutil.copytree(src, dst)
    return dst
