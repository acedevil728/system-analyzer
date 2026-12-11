from pathlib import Path

from sysexplorer.config import load_settings, load_systems, substitute_env

FIX = Path(__file__).parent / "fixtures"


def test_settings_env_substitution():
    s = load_settings(FIX / "config" / "settings.yaml", env={"DB_API_URL": "https://db.example/q"})
    assert s.db_api.url == "https://db.example/q"
    s2 = load_settings(FIX / "config" / "settings.yaml", env={})
    assert s2.db_api.url == "http://db-api.test/query"  # ${X:-default}


def test_substitute_env_nested():
    assert substitute_env({"a": ["${X}", "k=${Y:-d}"]}, {"X": "1"}) == {"a": ["1", "k=d"]}


def test_profiles_and_paths_resolve():
    s = load_settings(FIX / "config" / "settings.yaml", env={})
    name, p = s.profile()
    assert name == "small" and p.context_window == 32768
    assert s.profile("large")[1].context_window == 1_000_000
    assert s.resolve(s.db_api.mock_fixture) == (FIX / "db" / "results.json").resolve()


def test_unknown_profile_message():
    s = load_settings(FIX / "config" / "settings.yaml", env={})
    try:
        s.profile("nope")
    except KeyError as e:
        assert "small" in str(e)
    else:
        raise AssertionError


def test_systems_yaml_loads_repos_and_routes():
    systems = load_systems(FIX / "config" / "systems.yaml", env={})
    order = next(s for s in systems if s.name == "order")
    assert order.db_version == "19c"
    assert order.log_routes == ["ORDER_API_PRD"]
    assert {r.stack for r in order.repos} >= {"csharp-wpf", "java-inhouse", "vue", "springboot"}


def test_project_default_config_loads():
    root = Path(__file__).parents[1]
    s = load_settings(root / "config" / "settings.yaml", env={})
    assert set(s.llm.profiles) == {"small", "mid", "large"}
    assert s.agent.max_model_calls == 30 and s.agent.tool_result_budget_ratio == 0.08
    assert load_systems(root / "config" / "systems.yaml", env={})
