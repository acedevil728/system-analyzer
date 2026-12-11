"""Composition Root: 설정 → 서비스 조립, 저장소 동기화·인덱싱.

Spring 전환 시 이 파일의 역할은 @Configuration / @Bean 정의가 맡는다.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping

from sysexplorer.config import Settings, load_settings, load_systems
from sysexplorer.domain.models import RepoConfig, SystemConfig
from sysexplorer.services.code.code_search import CodeSearcher
from sysexplorer.services.code.index_store import CodeIndexStore
from sysexplorer.services.code.repo_manager import RepoManager
from sysexplorer.services.code.sql_extractor import SqlExtractor
from sysexplorer.services.code.symbol_indexer import SymbolIndexer
from sysexplorer.services.code.text_io import iter_source_files, read_text
from sysexplorer.services.db.client import DbQueryClient, HttpDbQueryClient, MockDbQueryClient
from sysexplorer.services.db.sql_service import SqlService
from sysexplorer.services.knowledge.store import KnowledgeStore
from sysexplorer.services.logs.log_service import LogService
from sysexplorer.services.logs.routes import SplunkRouteRegistry
from sysexplorer.services.logs.splunk_client import MockSplunkClient, NativeSplunkClient, RelaySplunkClient, SplunkClient
from sysexplorer.services.masking import Masker


@dataclass
class Services:
    settings: Settings
    systems: list[SystemConfig]
    masker: Masker
    repo_manager: RepoManager
    index: CodeIndexStore
    searcher: CodeSearcher
    sql: SqlService
    logs: LogService
    routes: SplunkRouteRegistry
    knowledge: KnowledgeStore
    db_client: DbQueryClient
    splunk_client: SplunkClient
    symbol_indexer: SymbolIndexer = field(default_factory=SymbolIndexer)
    sql_extractor: SqlExtractor = field(default_factory=SqlExtractor)

    # ------------------------------------------------------------------ 조회 도우미
    def all_repos(self) -> list[tuple[SystemConfig, RepoConfig]]:
        return [(s, r) for s in self.systems for r in s.repos]

    def system(self, name: str) -> SystemConfig | None:
        return next((s for s in self.systems if s.name.lower() == (name or "").lower()), None)

    def repos_for(self, system: str | None = None, repo: str | None = None) -> list[str] | None:
        """도구 인자(system/repo) → 검색 대상 repo 목록. 둘 다 없으면 None(전체). 잘못된 이름은 ValueError."""
        if repo:
            names = [r.name for _, r in self.all_repos()]
            if repo not in names:
                raise ValueError(f"repo '{repo}' 없음. 사용 가능: {', '.join(names)}")
            return [repo]
        if system:
            s = self.system(system)
            if s is None:
                raise ValueError(f"시스템 '{system}' 없음. 사용 가능: {', '.join(x.name for x in self.systems)}")
            return [r.name for r in s.repos]
        return None

    def close(self) -> None:
        self.index.close()


def build_services(settings: Settings | None = None, env: Mapping[str, str] | None = None,
                   systems: list[SystemConfig] | None = None,
                   db_client: DbQueryClient | None = None, splunk_client: SplunkClient | None = None) -> Services:
    env = dict(os.environ if env is None else env)
    settings = settings or load_settings(env=env)
    systems = systems if systems is not None else load_systems(settings.resolve(settings.systems_file), env=env)
    p = settings.paths
    masker = Masker(settings.resolve(settings.masking.rules_file))

    repo_manager = RepoManager(settings.resolve(p.repos_dir), base_dir=settings.base_dir)
    repo_manager.register([r for s in systems for r in s.repos])
    index = CodeIndexStore(settings.resolve(p.index_db))
    searcher = CodeSearcher(repo_manager.all_paths())

    if db_client is None:
        if settings.adapters.db == "http":
            db_client = HttpDbQueryClient(settings.db_api)
        elif settings.adapters.db == "mock":
            db_client = MockDbQueryClient(settings.resolve(settings.db_api.mock_fixture))
        else:
            raise ValueError(f"알 수 없는 DB 어댑터: {settings.adapters.db} (mock | http)")
    sql = SqlService(index, db_client, systems, default_max_rows=settings.db_api.max_rows)

    sp = settings.splunk
    routes = SplunkRouteRegistry.from_env(env, sp.route_env_pattern)
    if splunk_client is None:
        if settings.adapters.splunk == "relay":
            splunk_client = RelaySplunkClient(sp.relay)
        elif settings.adapters.splunk == "native":
            splunk_client = NativeSplunkClient(sp.base_url, env.get(sp.token_env, ""), sp.verify_ssl)
        elif settings.adapters.splunk == "mock":
            splunk_client = MockSplunkClient(settings.resolve(sp.mock_fixture))
        else:
            raise ValueError(f"알 수 없는 Splunk 어댑터: {settings.adapters.splunk} (mock | relay | native)")
    logs = LogService(routes, splunk_client, sp.max_range_days, sp.default_earliest, sp.default_latest, sp.max_events)

    knowledge = KnowledgeStore(settings.resolve(p.knowledge_dir), masker=masker.apply)
    return Services(settings, systems, masker, repo_manager, index, searcher, sql, logs, routes, knowledge,
                    db_client, splunk_client)


# ============================================================================ 동기화·인덱싱

@dataclass
class RepoIndexReport:
    repo: str
    system: str
    commit: str | None
    changed: bool
    error: str | None = None
    files: int = 0
    failed_files: list[str] = field(default_factory=list)
    stats: dict = field(default_factory=dict)
    elapsed_sec: float = 0.0


class _SyncLock:
    """다중 실행 방지용 파일 잠금 (2시간 지난 잠금은 비정상 종료로 보고 제거)."""

    def __init__(self, path: Path, stale_sec: int = 7200):
        self.path, self.stale = path, stale_sec

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists() and time.time() - self.path.stat().st_mtime > self.stale:
            self.path.unlink(missing_ok=True)
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError as e:
            raise RuntimeError(f"다른 sync 가 실행 중입니다 (잠금 파일: {self.path})") from e
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        return self

    def __exit__(self, *exc):
        self.path.unlink(missing_ok=True)


def sync_and_index(svc: Services, system: str | None = None, repo: str | None = None,
                   force: bool = False, fetch: bool = True) -> list[RepoIndexReport]:
    targets = svc.repos_for(system, repo)
    lock = _SyncLock(svc.index.db_path.with_suffix(".sync.lock"))
    reports: list[RepoIndexReport] = []
    with lock:
        for sysc, rc in svc.all_repos():
            if targets is not None and rc.name not in targets:
                continue
            t0 = time.monotonic()
            if fetch:
                res = svc.repo_manager.sync(rc)
                commit, path, err = res.commit, res.path, res.error
            else:
                commit, path, err = svc.repo_manager.head_commit(rc.name), svc.repo_manager.local_path(rc.name), None
            rep = RepoIndexReport(rc.name, sysc.name, commit, changed=False, error=err)
            if commit is None:
                rep.error = err or "repo 경로 없음"
                reports.append(rep)
                continue
            if not force and svc.index.repo_commit(rc.name) == commit:
                rep.stats = svc.index.stats(rc.name)
                reports.append(rep)
                continue
            symbols, queries, failed, files = [], [], [], 0
            for rel, abs_path in iter_source_files(path):
                files += 1
                try:
                    text = read_text(abs_path)
                    syms = svc.symbol_indexer.extract(rc.name, rel, text)
                    symbols += syms
                    queries += svc.sql_extractor.extract(rc.name, rel, text, syms)
                except Exception as e:  # noqa: BLE001 - 파일 하나 실패가 전체 인덱싱을 막지 않게
                    failed.append(f"{rel}: {type(e).__name__}: {e}")
            svc.index.replace_repo(rc.name, commit, symbols, queries, system=sysc.name, files=files, failed=failed)
            rep.changed, rep.files, rep.failed_files = True, files, failed
            rep.stats = svc.index.stats(rc.name)
            rep.elapsed_sec = round(time.monotonic() - t0, 2)
            reports.append(rep)
    return reports
