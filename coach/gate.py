"""거름망: AI를 부르지 않고 코드 규칙만으로 거르는 단계. 싸고, 매번 같은 답이 나온다."""

from .ledger import MISS, RESOLVED, Ledger


def triage_concept(ledger: Ledger, profile: dict, cid: str, result: str | None = None) -> tuple[str, str]:
    """개념 하나를 판단 후보로 넘길지 정한다. (결과, 이유)를 돌려준다.

    결과: candidate(AI 판단으로 넘김) / silent(침묵) / record_only(기록만)
    """
    c = ledger.concept(cid)
    limit = profile["limits"]["max_mentions_per_concept"]
    if c["status"] in RESOLVED:
        if result is None or result not in MISS:
            return "silent", f"'{c['status']}' 상태이고 이번에도 맞힘 → 해결된 개념이라 끼어들지 않음"
        return "candidate", f"'{c['status']}' 상태였지만 다시 놓침({result})"
    if result is not None and result not in MISS:
        return "record_only", f"맞힘({result}) → 이력만 더함"
    if result is None and c.get("confirmed_on"):
        return "silent", f"{c['confirmed_on']}에 설명 없이 다시 맞힘 → 진행표에 적을지 답을 기다리는 중"
    if result is None and c.get("recheck_on"):
        return "silent", f"카드 문제를 맞힘 → {c['recheck_on']}에 설명 없이 다시 물을 차례"
    if c["mentions"] >= limit:
        return "silent", f"이미 {c['mentions']}번 설명함(한도 {limit}) → 같은 말을 더 하지 않음"
    return "candidate", f"아직 '{c['status']}' 상태" + (f", 이번 결과 {result}" if result else "")


def goal_first(ledger: Ledger, profile: dict, cids: list[str]) -> tuple[list[str], list[str]]:
    """목표 태그가 맞는 개념을 앞에 둔다. (목표에 맞는 것, 나머지)."""
    goal = profile["goal"]["current"]
    match = [cid for cid in cids if goal in ledger.concept(cid)["goal_tags"]]
    rest = [cid for cid in cids if cid not in match]
    return match, rest


def question_room(ledger: Ledger, profile: dict, day: str) -> bool:
    return ledger.questions_today(day) < profile["limits"]["questions_per_day"]
