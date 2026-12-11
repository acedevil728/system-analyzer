"""소스 파일 읽기 단일 경로. 레거시 C# 소스의 CP949(EUC-KR) 인코딩을 자동 처리한다."""
from __future__ import annotations

from pathlib import Path

ENCODINGS = ("utf-8-sig", "cp949")

SOURCE_EXTS = {
    ".cs", ".xaml", ".aspx", ".ascx", ".asax", ".cshtml", ".master", ".config",
    ".java", ".xml", ".properties", ".yml", ".yaml",
    ".vue", ".ts", ".js", ".tsx", ".jsx",
    ".sql",
}
SKIP_DIRS = {".git", "bin", "obj", "node_modules", "target", "build", "dist", ".idea", ".vs", "packages", ".gradle"}
MAX_FILE_BYTES = 2_000_000


def decode_bytes(data: bytes) -> str:
    for enc in ENCODINGS:
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def read_text(path: Path | str) -> str:
    """UTF-8(BOM 포함) → CP949 순으로 시도. 줄바꿈은 \\n 으로 정규화."""
    text = decode_bytes(Path(path).read_bytes())
    return text.replace("\r\n", "\n").replace("\r", "\n")


def iter_source_files(root: Path):
    """인덱싱/검색 대상 소스 파일 (상대경로 posix, 절대경로)."""
    root = Path(root)
    stack = [root]
    while stack:
        d = stack.pop()
        try:
            entries = sorted(d.iterdir())
        except OSError:
            continue
        for p in entries:
            if p.is_dir():
                if p.name not in SKIP_DIRS and not p.name.startswith("."):
                    stack.append(p)
            elif p.suffix.lower() in SOURCE_EXTS:
                try:
                    if p.stat().st_size > MAX_FILE_BYTES:
                        continue
                except OSError:
                    continue
                yield p.relative_to(root).as_posix(), p
