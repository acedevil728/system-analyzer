"""CLI·API 공통 기동: .env 로드 → 설정 → Services → AgentRunner."""
from __future__ import annotations

import os
from pathlib import Path


def load_env_file(path: Path | str | None) -> dict[str, str]:
    """KEY=VALUE 형식 .env 로드 (주석·따옴표 처리). 이미 설정된 OS 환경변수가 우선."""
    env = {}
    if path and Path(path).exists():
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            v = v.strip()
            if v[:1] in ("'", '"') and v[0] in v[1:]:
                v = v[1:v.index(v[0], 1)]  # 따옴표 값: 안쪽 '#' 유지
            else:
                v = v.split(" #", 1)[0].strip()
            env[k.strip()] = v
    env.update(os.environ)
    return env


def bootstrap(config: str | None = None, env_file: str | None = None):
    from sysexplorer.app import build_services
    from sysexplorer.config import load_settings

    env_file = env_file or os.environ.get("SYSEXPLORER_ENV_FILE") or (Path.cwd() / ".env")
    env = load_env_file(env_file)
    os.environ.update({k: v for k, v in env.items() if k not in os.environ})  # LLM 클라이언트 등에서 참조
    settings = load_settings(config, env=env)
    return build_services(settings, env=env), env


def parse_api_keys(raw: str | None) -> dict[str, str]:
    """'name:key,name2:key2' → {key: name}"""
    out = {}
    for item in (raw or "").split(","):
        if ":" in item:
            name, key = item.split(":", 1)
            if key.strip():
                out[key.strip()] = name.strip()
    return out
