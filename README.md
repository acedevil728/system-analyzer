# sysexplorer — 시스템 탐색 Agent

사내 시스템에 대한 질문을 받으면, LLM이 필요한 근거를 스스로 판단해 **소스코드(GitHub)**, **DB 적재 이력(소스 안의 SQL만 실행)**, **Splunk 로그**를 필요한 만큼 조회하고 근거가 달린 답변을 만듭니다. 질문 이력은 지식 문서로 남겨 다음 질문에서 재사용합니다.

- 탐색 흐름을 미리 정해두지 않습니다. LangChain `create_agent`의 도구 호출 루프 안에서 LLM이 12개 도구 중 무엇을 몇 번 쓸지 결정합니다.
- 대상 스택: C# WPF / ASP.NET, Java·C# 백엔드(사내 프레임워크, Spring), Vue + Spring Boot
- DB: Oracle 11g/19c를 DB 조회 API로 호출합니다. API 규격이 아직 정해지지 않아 설정 템플릿으로 맞춥니다.
- LLM: OpenAI 호환 API를 쓰며, 32K~1M 컨텍스트의 여러 프로필을 지원합니다.

## 빠른 시작

```powershell
python -m venv .venv; .\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
pytest -q
python examples/demo_offline.py
```

```powershell
copy config\.env.example .env      # 값 채우기
sysexplorer sync --report          # repo clone + 인덱싱
sysexplorer doctor                 # LLM/Splunk/DB API 연결 점검
sysexplorer ask "TB_ORDER_HIST 테이블이 연관있는 모든 기능 찾아줘" -t
sysexplorer serve --port 8080      # REST API (/docs)
```

## 문서

| 문서 | 내용 |
|---|---|
| [docs/DESIGN.md](docs/DESIGN.md) | 설계문서 (목적, 제약, 구조, 도구 명세, 보안, Spring 전환) |
| [docs/MODULE_DIAGRAM.md](docs/MODULE_DIAGRAM.md) | method 단위 모듈 다이어그램과 시퀀스 다이어그램 (`scripts/gen_module_diagram.py`로 생성) |
| [docs/KNOWLEDGE_FORMAT.md](docs/KNOWLEDGE_FORMAT.md) | 지식 문서 포맷 (사람·다른 AI가 추가할 때 참고) |
| [docs/DEPLOY_GUIDE.md](docs/DEPLOY_GUIDE.md) | 사내 반입, 단계별 검증, 규격 맞추기, 운영 |
| [config/MASKING_RULES.md](config/MASKING_RULES.md) | 마스킹 규칙 |

## 구조

```
src/sysexplorer/
  domain/       순수 데이터 모델
  services/     프레임워크 독립 (Spring @Service로 이식 대상)
    code/       RepoManager · SymbolIndexer · SqlExtractor · CodeIndexStore · CodeSearcher
    db/         SqlService · DbQueryClient (Mock / Http 템플릿)
    logs/       LogService · SplunkRouteRegistry · spl_guard · SplunkClient (Mock / Relay / Native)
    knowledge/  KnowledgeStore · BM25
    masking.py  Markdown 표 기반 마스킹
  agent/        LangChain 배선 (llm · tools · middleware · prompts · builder · runner)
  interfaces/   CLI (typer) · REST (FastAPI)
  app.py        Composition Root · sync_and_index
tests/          137개 테스트 (가짜 repo 6종, Mock DB/Splunk, 스크립트형 가짜 LLM, OpenAI 와이어 형식)
```
