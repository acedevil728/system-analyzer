# 지식 문서 포맷 명세

sysexplorer 가 질문 이력·사실 노트를 저장하고 재사용하는 형식입니다.
**Agent 가 주로 읽고 쓰며**, 사람이나 다른 생성형 AI 도 이 명세를 지키면 문서를 추가할 수 있습니다.
추가 후 `sysexplorer knowledge validate` 로 검증하세요.

## 위치와 파일명

```
data/knowledge/YYYY/MM/<id>.md        # 예: data/knowledge/2026/12/20261211-a1b2c3d4.md
```

- `id` 는 파일명(확장자 제외)과 같아야 합니다. 권장 형식: `YYYYMMDD-<8자리 16진수>`.
- 하위 폴더 구조는 정리용입니다. `data/knowledge` 아래 어디에 두어도 읽힙니다.
- 인코딩은 UTF-8입니다.

## 구조

```markdown
---
(YAML front matter)
---

(Markdown 본문)
```

### Front matter 필드

| 필드 | 필수 | 타입 | 설명 |
|---|---|---|---|
| `title` | ✅ | 문자열 | 제목. 검색에 가중치 2배 |
| `id` | | 문자열 | 생략하면 파일명 사용 |
| `type` | | `qa` \| `note` | `qa`: 질문 1건 실행 결과(자동 저장), `note`: 재사용할 사실. 기본 `qa` |
| `question` | | 문자열 | 원 질문 (`qa`) |
| `systems` | | 문자열 목록 | `systems.yaml` 의 시스템 이름. 비우면 모든 시스템 검색에 노출 |
| `tags` | | 문자열 목록 | 검색 키워드 (테이블명, 화면명 등) |
| `created` | | ISO 8601 일시 | 예: `2026-12-11T10:00:00`. 생략 시 읽은 시각 |
| `author` | | 문자열 | `sysexplorer`, `sysexplorer-agent`, 사람 이름, 사용한 AI 이름 등 |
| `model` | | 문자열 | 답변을 만든 LLM 모델 |
| `status` | | `active` \| `stale` \| `deprecated` | `deprecated` 는 검색에서 제외. 기본 `active` |
| `evidence` | | 목록 | 근거 (아래) |
| `tool_trace` | | 목록 | 자동 저장된 도구 호출 기록. 사람이 쓸 때는 생략 |

### evidence 항목

| 필드 | 필수 | 설명 |
|---|---|---|
| `kind` | ✅ | `code` \| `sql` \| `log` \| `knowledge` \| `note` |
| `ref` | ✅ | `code`: `repo:경로:줄` / `sql`: query_id (`repo:경로:줄#해시8자리`) / `log`: Splunk 라우트 이름 |
| `commit` | | `code` 근거를 확인한 시점의 repo 커밋. 현재 인덱스 커밋과 다르면 검색 결과에 **⚠ 근거 코드 변경됨** 경고가 붙습니다 |
| `detail` | | 보충 설명 (SQL 파라미터, 로그 기간 등) |

### 본문 (권장 구성)

```markdown
## 답변
결론.

## 근거
- [code] repo:경로:줄 — 설명
- [sql] query_id — 설명
- [log] 라우트, 기간, 검색어 — 설명

## 확인하지 못한 것 / 가정
- ...

## 탐색 과정        ← 자동 저장 문서에만 있음
1. `find_symbol` {...} → 353자
```

## 예시: 사람(또는 다른 AI)이 추가하는 사실 노트

```markdown
---
title: 주문 상태코드 의미
type: note
systems: [order]
tags: [상태코드, TB_ORDER, ORD_STATUS]
created: 2026-12-11T10:00:00
author: 홍길동
evidence:
  - kind: sql
    ref: "order-svc:Repositories/OrderHistoryRepository.cs:27#0a026d91"
    detail: TB_COMM_CODE GRP_CD='ORD_STATUS'
---

10 접수, 20 결제완료, 30 출고, 90 취소.
90(취소) 주문은 OrderService.changeStatus 에서 상태 변경이 무시되고 이력이 남지 않는다.
```

## 다른 생성형 AI 에게 요청할 때 쓰는 프롬프트 예

> 아래 내용을 sysexplorer 지식 문서 포맷으로 변환해줘. YAML front matter 에 title(필수), type: note, systems, tags,
> created(ISO 8601), author, evidence(kind/ref/detail)를 넣고, 본문은 Markdown 으로 간결하게.
> 근거 ref 형식: code=`repo:경로:줄`, sql=`query_id`, log=`라우트 이름`. 출력은 파일 내용만.

## 검색 방식

- BM25 점수를 씁니다. 한글은 문자 2-gram으로, 영문과 숫자는 단어 단위로 나눕니다. `TB_ORDER_HIST` 같은 이름은 `_` 기준으로도 나눠 색인합니다.
- 제목, 질문, 태그, 시스템은 2배 가중치를 받습니다. 본문은 앞 4,000자만 색인합니다.
- 점수가 같으면 최신 문서가 먼저 나옵니다. 파일을 수정하면 다음 검색부터 바로 반영됩니다.
- 저장 직전에 `config/MASKING_RULES.md` 마스킹이 적용됩니다.
