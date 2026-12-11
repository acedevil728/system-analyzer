"""SPL 구성·검증. index/host/source 는 라우트 값으로 강제하고, 위험 명령·범위 이탈을 차단한다."""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from sysexplorer.domain.models import SplunkRoute

ALLOWED_COMMANDS = {
    "search", "where", "eval", "rex", "stats", "timechart", "chart", "table", "fields", "sort", "dedup", "head",
    "tail", "rename", "top", "rare", "transaction", "spath", "fillnull", "eventstats", "streamstats", "bin", "bucket",
    "regex", "convert", "makemv", "mvexpand", "reverse", "addtotals", "fieldformat",
}
SCOPE_FIELD_RE = re.compile(
    r"(?i)(?<![\w.])(index|host|source|sourcetype|splunk_server|splunk_server_group|eventtype|_index_earliest|_index_latest"
    r"|earliest|latest|(?:start|end)?(?:days|hours|minutes|months)ago|searchtimespan\w*|(?:start|end)timeu?)\s*(=|!=|::|<|>)"
)
_REL_RE = re.compile(r"^-(\d+)(s|sec|m|min|h|hr|d|day|w|week|mon|month)s?(@[a-z0-9]+)?$", re.I)
_ALLOWED_SNAPS = {"@s": "second", "@sec": "second", "@m": "minute", "@min": "minute", "@h": "hour", "@hr": "hour",
                  "@hour": "hour", "@d": "day", "@day": "day"}
_UNIT_SECONDS = {"s": 1, "sec": 1, "m": 60, "min": 60, "h": 3600, "hr": 3600, "d": 86400, "day": 86400,
                 "w": 604800, "week": 604800, "mon": 2592000, "month": 2592000}


class SplGuardError(ValueError):
    pass


def _scan(text: str) -> tuple[list[str], str]:
    """Splunk 인용 규칙(큰따옴표, 백슬래시 이스케이프)으로 분석.

    반환: (따옴표 밖 '|' 기준 분할 목록, 따옴표 안을 지운 텍스트). 작은따옴표는 인용으로 보지 않는다.
    따옴표 짝이 맞지 않으면 SplGuardError.
    """
    parts, buf, bare = [], [], []
    in_q = False
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "\\" and i + 1 < len(text) and not (text[i + 1] == "|" and not in_q):  # 따옴표 밖 \| 는 보수적으로 파이프 취급
            buf.append(text[i:i + 2])
            if not in_q:
                bare.append("_")  # 이스케이프된 문자는 리터럴
            i += 2
            continue
        if ch == '"':
            in_q = not in_q
            buf.append(ch)
            bare.append('"')
        elif ch == "|" and not in_q:
            parts.append("".join(buf))
            buf = []
            bare.append("|")
        else:
            buf.append(ch)
            if not in_q:
                bare.append(ch)
        i += 1
    if in_q:
        raise SplGuardError("큰따옴표 짝이 맞지 않습니다.")
    parts.append("".join(buf))
    return [p.strip() for p in parts], "".join(bare)


def split_pipes(text: str) -> list[str]:
    return _scan(text)[0]


def _unquoted(text: str) -> str:
    return _scan(text)[1]


def check_terms(terms: str) -> None:
    if re.search(r"[\r\n]", terms or ""):
        raise SplGuardError("검색어에 줄바꿈을 쓸 수 없습니다.")
    u = _unquoted(terms or "")
    if "|" in u:
        raise SplGuardError("terms 에는 '|' 를 쓸 수 없습니다. 파이프 명령은 filter_spl 로 전달하세요.")
    if "[" in u or "]" in u or "`" in u:
        raise SplGuardError("서브서치([...])와 매크로(`...`)는 허용되지 않습니다.")
    if SCOPE_FIELD_RE.search(u):
        raise SplGuardError("index/host/source/sourcetype/시간 조건은 라우트와 earliest/latest 인자로만 지정합니다. terms 에서 제거하세요.")


def check_filter(filter_spl: str | None) -> list[str]:
    if not filter_spl or not filter_spl.strip():
        return []
    if re.search(r"[\r\n]", filter_spl):
        raise SplGuardError("filter_spl 에 줄바꿈을 쓸 수 없습니다.")
    cmds = [c for c in split_pipes(filter_spl.strip().lstrip("|")) if c]
    for c in cmds:
        _check_command(c)
    return cmds


def _check_command(c: str) -> None:
    if not c.strip():
        raise SplGuardError("빈 파이프 명령이 있습니다.")
    u = _unquoted(c)
    if "[" in u or "]" in u or "`" in u:
        raise SplGuardError("서브서치([...])와 매크로(`...`)는 허용되지 않습니다.")
    name = c.split()[0].lower()
    if name not in ALLOWED_COMMANDS:
        raise SplGuardError(f"허용되지 않은 SPL 명령: {name}. 허용: {', '.join(sorted(ALLOWED_COMMANDS))}")
    if name in ("search", "where", "regex", "eval") and SCOPE_FIELD_RE.search(u):
        raise SplGuardError("filter_spl 에서 index/host/source/sourcetype/시간 범위를 바꿀 수 없습니다.")


def _q(v: str) -> str:
    return '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'


def build_spl(route: SplunkRoute, terms: str | None, filter_spl: str | None, max_events: int) -> str:
    check_terms(terms or "")
    cmds = check_filter(filter_spl)
    scope = [f"index={_q(route.index)}"]
    if route.hosts:
        scope.append("(" + " OR ".join(f"host={_q(h)}" for h in route.hosts) + ")")
    if route.sources:
        scope.append("(" + " OR ".join(f"source={_q(s)}" for s in route.sources) + ")")
    if route.sourcetype:
        scope.append(f"sourcetype={_q(route.sourcetype)}")
    spl = "search " + " ".join(scope)
    if terms and terms.strip():
        spl += f" ({terms.strip()})"
    for c in cmds:
        spl += f" | {c}"
    if not any(c.split()[0].lower() in ("head", "tail") for c in cmds):
        spl += f" | head {int(max_events)}"
    # 최종 SPL 을 다시 분할해 모든 명령을 재검증 (조합 과정에서 생길 수 있는 우회 방지)
    segments = split_pipes(spl)
    if not segments[0].startswith("search index="):
        raise SplGuardError("SPL 구성 오류")
    for seg in segments[1:]:
        _check_command(seg)
    return spl


def resolve_time(value: str | None, now: datetime) -> datetime:
    """Splunk 상대시간(-24h, -7d@d, now) / ISO8601 / epoch → datetime (범위 계산용)."""
    v = (value or "").strip()
    if not v or v.lower() == "now":
        return now
    m = _REL_RE.match(v)
    if m:
        dt = now - timedelta(seconds=int(m.group(1)) * _UNIT_SECONDS[m.group(2).lower()])
        snap = (m.group(3) or "").lower()
        if snap and snap not in _ALLOWED_SNAPS:
            raise SplGuardError(f"허용되지 않은 시간 스냅 '{snap}'. @s/@m/@h/@d 만 사용할 수 있습니다.")
        unit = _ALLOWED_SNAPS.get(snap)
        if unit == "day":
            dt = dt.replace(hour=0, minute=0, second=0, microsecond=0)
        elif unit == "hour":
            dt = dt.replace(minute=0, second=0, microsecond=0)
        elif unit == "minute":
            dt = dt.replace(second=0, microsecond=0)
        elif unit == "second":
            dt = dt.replace(microsecond=0)
        return dt
    if "@" in v:
        raise SplGuardError(f"시간 형식 오류: '{v}'. 예: -24h, -7d@d, now, 2026-12-10T09:00:00")
    if re.fullmatch(r"\d{9,11}(\.\d+)?", v):
        return datetime.fromtimestamp(float(v))
    try:
        return datetime.fromisoformat(v.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError as e:
        raise SplGuardError(f"시간 형식 오류: '{v}'. 예: -24h, -7d@d, now, 2026-12-10T09:00:00") from e


def check_range(earliest: str | None, latest: str | None, max_days: int, now: datetime | None = None) -> tuple[datetime, datetime]:
    now = now or datetime.now()
    e, l = resolve_time(earliest, now), resolve_time(latest, now)
    if e >= l:
        raise SplGuardError(f"earliest({earliest}) 가 latest({latest}) 보다 같거나 늦습니다.")
    if l - e > timedelta(days=max_days):
        raise SplGuardError(f"조회 범위 {(l - e).days}일 > 허용 {max_days}일. 범위를 좁히세요.")
    return e, l
