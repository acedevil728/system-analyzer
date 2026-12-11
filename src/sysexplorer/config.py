"""설정 로드 (settings.yaml / systems.yaml / 환경변수).

- YAML 내 `${ENV_NAME}` 또는 `${ENV_NAME:-default}` 는 환경변수로 치환된다.
- 경로 값은 설정 파일이 있는 디렉터리의 상위(프로젝트 루트) 기준 상대경로로 해석한다.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Mapping

import yaml
from pydantic import BaseModel, Field

from sysexplorer.domain.models import SystemConfig

_ENV_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_DIR = PROJECT_ROOT / "config"


class LlmProfile(BaseModel):
    model: str
    base_url_env: str = "LLM_BASE_URL"
    api_key_env: str = "LLM_API_KEY"
    context_window: int = 32768
    max_output_tokens: int = 4096
    temperature: float = 0.0
    timeout_sec: int = 120
    verify_ssl: bool | str = True  # true | false | 사내 CA 파일 경로


class LlmSettings(BaseModel):
    default_profile: str = "mid"
    profiles: dict[str, LlmProfile] = Field(default_factory=dict)
    summarizer_profile: str | None = None


class AgentSettings(BaseModel):
    max_model_calls: int = 30
    tool_result_budget_ratio: float = 0.08
    tool_result_min_chars: int = 2000
    tool_result_max_chars: int = 60000
    summarize_trigger_ratio: float = 0.70
    summarize_keep_ratio: float = 0.30
    chars_per_token: float = 3.0  # 한글·코드 혼합 기준 보수적 환산 (영문만이면 4)
    save_knowledge: bool = True
    timezone: str = "Asia/Seoul"


class PathSettings(BaseModel):
    repos_dir: Path = Path("./data/repos")
    index_db: Path = Path("./data/index.db")
    knowledge_dir: Path = Path("./data/knowledge")
    checkpoint_db: Path = Path("./data/checkpoints.db")
    audit_dir: Path = Path("./data/audit")


class AdapterSettings(BaseModel):
    db: str = "mock"  # mock | http
    splunk: str = "mock"  # mock | relay | native


class HttpTemplate(BaseModel):
    """규격 미정 외부 API를 코드 수정 없이 맞추기 위한 요청/응답 매핑 템플릿."""

    url: str = ""
    method: str = "POST"
    headers: dict[str, str] = Field(default_factory=dict)
    body: dict[str, Any] = Field(default_factory=dict)
    response: dict[str, str] = Field(default_factory=dict)  # 필드 -> "$.a.b" 경로
    timeout_sec: int = 60
    verify_ssl: bool | str = True


class DbApiSettings(HttpTemplate):
    max_rows: int = 100
    send_max_rows: bool = True
    mock_fixture: Path | None = None


class SplunkSettings(BaseModel):
    base_url: str = ""
    token_env: str = "SPLUNK_TOKEN"
    verify_ssl: bool | str = True
    route_env_pattern: str = r"^SPLUNK_ROUTE_(?P<name>[A-Z0-9_]+?)_(?P<field>INDEX|HOST|SOURCE|SOURCETYPE|DESC)$"
    max_range_days: int = 7
    default_earliest: str = "-24h"
    default_latest: str = "now"
    max_events: int = 200
    relay: HttpTemplate = Field(default_factory=HttpTemplate)
    mock_fixture: Path | None = None


class StorageSettings(BaseModel):
    index: str = "sqlite"
    checkpoint: str = "sqlite"
    knowledge: str = "filesystem"


class MaskingSettings(BaseModel):
    rules_file: Path | None = Path("./config/MASKING_RULES.md")


class ApiSettings(BaseModel):
    api_keys_env: str = "SYSEXPLORER_API_KEYS"  # "name1:key1,name2:key2" 형식. 비어 있으면 인증 비활성


class Settings(BaseModel):
    llm: LlmSettings = Field(default_factory=LlmSettings)
    agent: AgentSettings = Field(default_factory=AgentSettings)
    paths: PathSettings = Field(default_factory=PathSettings)
    adapters: AdapterSettings = Field(default_factory=AdapterSettings)
    db_api: DbApiSettings = Field(default_factory=DbApiSettings)
    splunk: SplunkSettings = Field(default_factory=SplunkSettings)
    storage: StorageSettings = Field(default_factory=StorageSettings)
    masking: MaskingSettings = Field(default_factory=MaskingSettings)
    api: ApiSettings = Field(default_factory=ApiSettings)
    systems_file: Path = Path("./config/systems.yaml")
    base_dir: Path = PROJECT_ROOT

    def resolve(self, p: Path | str | None) -> Path | None:
        if p is None or str(p) == "":
            return None
        p = Path(p)
        return p if p.is_absolute() else (self.base_dir / p).resolve()

    def profile(self, name: str | None = None) -> tuple[str, LlmProfile]:
        key = name or self.llm.default_profile
        if key not in self.llm.profiles:
            raise KeyError(f"LLM 프로필 '{key}' 없음. 사용 가능: {', '.join(self.llm.profiles) or '(없음)'}")
        return key, self.llm.profiles[key]


def substitute_env(value: Any, env: Mapping[str, str] | None = None) -> Any:
    env = os.environ if env is None else env
    if isinstance(value, str):
        def repl(m: re.Match) -> str:
            val = env.get(m.group(1))
            if m.group(2) is not None:  # ${X:-d}: 미설정 또는 빈 값이면 기본값 (셸과 동일)
                return val if val else m.group(2)
            return val or ""
        return _ENV_RE.sub(repl, value)
    if isinstance(value, list):
        return [substitute_env(v, env) for v in value]
    if isinstance(value, dict):
        return {k: substitute_env(v, env) for k, v in value.items()}
    return value


def _read_yaml(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def load_settings(path: Path | str | None = None, env: Mapping[str, str] | None = None) -> Settings:
    """settings.yaml 로드. 경로 미지정 시 $SYSEXPLORER_CONFIG 또는 ./config/settings.yaml."""
    env_map = os.environ if env is None else env
    if path is None:
        path = env_map.get("SYSEXPLORER_CONFIG") or DEFAULT_CONFIG_DIR / "settings.yaml"
    path = Path(path).resolve()
    if not path.exists():
        raise FileNotFoundError(f"설정 파일 없음: {path} (--config 또는 SYSEXPLORER_CONFIG 확인)")
    raw = substitute_env(_read_yaml(path), env_map)
    raw.setdefault("base_dir", str(path.parent.parent))
    return Settings.model_validate(raw)


def load_systems(path: Path | str, env: Mapping[str, str] | None = None) -> list[SystemConfig]:
    raw = substitute_env(_read_yaml(Path(path)), os.environ if env is None else env)
    return [SystemConfig.model_validate(s) for s in raw.get("systems", [])]
