import pytest

from sysexplorer.app import build_services, sync_and_index


def test_sync_indexes_fixture_repos(test_settings, route_env):
    svc = build_services(test_settings, env=route_env)
    try:
        reports = {r.repo: r for r in sync_and_index(svc)}
        assert set(reports) == {"order-wpf", "order-web", "order-svc", "order-api", "order-next", "order-vue"}
        api = reports["order-api"]
        assert api.changed and api.commit.startswith("local-") and not api.failed_files
        assert api.stats["sql"] == 4 and api.stats["sql_dynamic"] == 1 and api.stats["api_routes"] == 2
        assert reports["order-wpf"].stats["screens"] == 1
        # 변경 없으면 재인덱싱 생략
        again = {r.repo: r for r in sync_and_index(svc)}
        assert not again["order-api"].changed and again["order-api"].stats["sql"] == 4
        # force
        assert all(r.changed for r in sync_and_index(svc, system="order", force=True))
    finally:
        svc.close()


def test_sync_scoping_and_errors(test_settings, route_env):
    svc = build_services(test_settings, env=route_env)
    try:
        assert [r.repo for r in sync_and_index(svc, repo="order-vue")] == ["order-vue"]
        with pytest.raises(ValueError, match="repo 'nope'"):
            sync_and_index(svc, repo="nope")
        with pytest.raises(ValueError, match="시스템 'nope'"):
            svc.repos_for(system="nope")
    finally:
        svc.close()


def test_sync_lock_prevents_parallel_run(test_settings, route_env):
    svc = build_services(test_settings, env=route_env)
    try:
        lock = svc.index.db_path.with_suffix(".sync.lock")
        lock.write_text("123")
        with pytest.raises(RuntimeError, match="다른 sync"):
            sync_and_index(svc)
        lock.unlink()
    finally:
        svc.close()


def test_adapter_selection(test_settings):
    test_settings.adapters.db = "http"
    test_settings.adapters.splunk = "native"
    svc = build_services(test_settings, env={})
    try:
        assert type(svc.db_client).__name__ == "HttpDbQueryClient"
        assert type(svc.splunk_client).__name__ == "NativeSplunkClient"
    finally:
        svc.close()
    test_settings.adapters.db = "oracle"
    with pytest.raises(ValueError, match="DB 어댑터"):
        build_services(test_settings, env={})
