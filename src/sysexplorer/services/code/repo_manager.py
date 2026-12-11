"""GitHub repo clone / pull. 인증은 서버의 git credential helper 또는 URL 내 토큰(환경변수 치환)을 사용."""
from __future__ import annotations

import hashlib
import subprocess
from dataclasses import dataclass
from pathlib import Path

from sysexplorer.domain.models import RepoConfig


@dataclass
class SyncResult:
    repo: str
    commit: str | None
    path: Path
    error: str | None = None


class RepoManager:
    def __init__(self, repos_dir: Path, base_dir: Path | None = None, git: str = "git", timeout_sec: int = 900):
        self.repos_dir = Path(repos_dir)
        self.base_dir = Path(base_dir) if base_dir else None
        self.git = git
        self.timeout = timeout_sec
        self._repos: dict[str, RepoConfig] = {}

    def register(self, repos: list[RepoConfig]) -> None:
        for r in repos:
            self._repos[r.name] = r

    def local_path(self, repo_name: str) -> Path:
        r = self._repos.get(repo_name)
        if r and r.local_path:
            p = Path(r.local_path)
            return p if p.is_absolute() or not self.base_dir else (self.base_dir / p).resolve()
        return self.repos_dir / repo_name

    def all_paths(self) -> dict[str, Path]:
        return {name: self.local_path(name) for name in self._repos}

    def head_commit(self, repo_name: str) -> str | None:
        path = self.local_path(repo_name)
        if (path / ".git").exists():
            res = self._run(["rev-parse", "HEAD"], cwd=path, check=False)
            if res.returncode == 0:
                return res.stdout.strip()
        if path.exists():  # git 이 아닌 로컬 경로: 파일 mtime 지문
            h = hashlib.sha1()
            for p in sorted(path.rglob("*")):
                if p.is_file() and ".git" not in p.parts:
                    st = p.stat()
                    h.update(f"{p.relative_to(path).as_posix()}:{st.st_size}:{int(st.st_mtime)}".encode())
            return "local-" + h.hexdigest()[:12]
        return None

    def sync(self, repo: RepoConfig) -> SyncResult:
        self._repos[repo.name] = repo
        path = self.local_path(repo.name)
        if repo.local_path:
            if not path.exists():
                return SyncResult(repo.name, None, path, f"local_path 없음: {path}")
            return SyncResult(repo.name, self.head_commit(repo.name), path)
        try:
            if not (path / ".git").exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                self._run(["clone", "--depth", "1", "--single-branch", "--branch", repo.branch, repo.url, str(path)])
            else:
                self._run(["fetch", "--depth", "1", "origin", repo.branch], cwd=path)
                self._run(["reset", "--hard", "FETCH_HEAD"], cwd=path)
                self._run(["clean", "-fdq"], cwd=path)
        except subprocess.CalledProcessError as e:
            msg = (e.stderr or e.stdout or str(e)).strip().splitlines()
            return SyncResult(repo.name, self.head_commit(repo.name), path, "git 실패: " + (msg[-1] if msg else str(e)))
        except (OSError, subprocess.TimeoutExpired) as e:
            return SyncResult(repo.name, self.head_commit(repo.name), path, f"git 실패: {e}")
        return SyncResult(repo.name, self.head_commit(repo.name), path)

    def _run(self, args: list[str], cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess:
        return subprocess.run([self.git, *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=self.timeout, check=check)
