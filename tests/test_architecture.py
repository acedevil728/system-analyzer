"""services/ · domain/ · config.py 는 프레임워크 독립이어야 한다 (Spring 이식 대상, 설계 §12)."""
import ast
from pathlib import Path

SRC = Path(__file__).parents[1] / "src" / "sysexplorer"
FORBIDDEN = ("langchain", "langgraph", "fastapi", "typer", "uvicorn")


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    mods = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            mods.add(node.module.split(".")[0])
    return mods


def test_services_do_not_import_frameworks():
    files = list((SRC / "services").rglob("*.py")) + list((SRC / "domain").rglob("*.py")) + [SRC / "config.py"]
    bad = {str(f.relative_to(SRC)): sorted(_imports(f) & set(FORBIDDEN)) for f in files}
    bad = {k: v for k, v in bad.items() if v}
    assert not bad, f"프레임워크 import 금지 위반: {bad}"
