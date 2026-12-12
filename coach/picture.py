"""카드 그림: 누가 누구에게 무슨 말을 하는지를 컷으로 그린다 (SVG: 확대해도 깨지지 않는 그림 파일).

AI는 컷의 내용(누가 · 누구에게 · 말)만 정하고, 그리는 일은 이 코드가 한다.
그래서 카드마다 모양이 같고, 그림 속 글자가 깨지지 않으며, 그림을 그리는 AI를 따로 부르지 않는다.

컷 하나 = {"left": {"icon", "name"}, "right": {"icon", "name"}, "says": 왼쪽이 하는 말,
          "reply": 오른쪽이 돌려주는 말(없어도 됨), "note": 화살표 아래 덧붙이는 말(없어도 됨),
          "blocked": 오른쪽이 거절하거나 하지 못해 막혔으면 True (대답 화살표에 X, 대답이 없으면 말 화살표에 X)}

색 규칙은 하나다: 빨강 = 해커 쪽이 한 말. 누가 말하는지로 코드가 정한다
(2026-12-12 AI에게 '나쁜 일'을 고르게 했더니, 해커를 막은 서버의 말까지 빨개졌다).
"""

from html import escape

INK, LINE, BAD, SOFT = "#111827", "#d8dde3", "#b42318", "#9ca3af"
BLUE, RED, GREEN, YELLOW = "#BFDBFD", "#F9B4B4", "#ADF0C6", "#FCE38A"  # 서버·AI · 해커 · 안전한 것 · 꼭 볼 곳
WIDTH, ROW = 640, 162
FONT = "'Pretendard','Malgun Gothic','Apple SD Gothic Neo','Noto Sans KR',sans-serif"
LEFT, RIGHT = 122, WIDTH - 84  # 왼쪽·오른쪽 그림의 가운데
START, END = LEFT + 52, RIGHT - 48  # 화살표가 시작하고 끝나는 자리


# ---------------------------------------------------------------- 아이콘 (x, y = 가운데)
def _dot(x, y, r=2.0):
    return f'<circle cx="{x}" cy="{y}" r="{r}" fill="{INK}" stroke="none"/>'


def _horns(x, y, gap, k=1.25):
    """짧고 통통한 악마 뿔 한 쌍: 바깥으로 벌어졌다가 끝이 위로 선다 (2026-12-12 사용자가 준 본보기).
    (x, y) = 두 뿔 사이의 가운데, gap = 가운데에서 뿔 안쪽 뿌리까지, k = 크기."""
    out = ""
    for s in (-1, 1):  # 왼쪽·오른쪽 (dx는 바깥쪽이 +)
        at = lambda dx, dy: f"{round(x + s * (gap + dx * k), 1)} {round(y + dy * k, 1)}"  # noqa: E731, B023
        out += (f'<path d="M{at(0, 0)}C{at(5.5, -2.5)} {at(8.5, -7)} {at(8, -14)}'
                f'C{at(13, -8)} {at(14, 1)} {at(6, 7)}C{at(3, 6)} {at(0, 4)} {at(0, 0)}z" fill="{BAD}"/>')
    return out


def _browser(x, y):
    return (f'<rect x="{x - 36}" y="{y - 28}" width="72" height="54" rx="6" fill="#fff"/>'
            f'<path d="M{x - 36} {y - 14}h72"/>' + "".join(_dot(x - 28 + i * 8, y - 21) for i in range(3))
            + f'<path d="M{x - 24} {y - 1}h48M{x - 24} {y + 11}h30" stroke="{SOFT}"/>')


def _browser_warn(x, y):
    return (_browser(x, y) + f'<path d="M{x} {y - 10}l17 30h-34z" fill="{YELLOW}"/>'
            f'<path d="M{x} {y + 1}v8" stroke-width="2.4"/>' + _dot(x, y + 14.5, 1.6))


def _server(x, y, fill=BLUE):
    return "".join(f'<rect x="{x - 32}" y="{y - 29 + i * 19}" width="64" height="17" rx="4" fill="{fill}"/>'
                   + _dot(x - 22, y - 20.5 + i * 19, 2.4) + f'<path d="M{x - 6} {y - 20.5 + i * 19}h28"/>' for i in range(3))


def _hacker_server(x, y):
    return _horns(x, y - 27, 15) + _server(x, y, RED)


def _hacker(x, y):
    # 모자 달린 옷을 입은 사람 + 뿔
    return (_horns(x, y - 24, 6)
            + f'<path d="M{x - 34} {y + 28}c0-22 12-30 34-30s34 8 34 30z" fill="{RED}"/>'
            f'<path d="M{x - 19} {y - 2}c-6-34 44-34 38 0c-8 8-30 8-38 0z" fill="{RED}"/>'
            f'<ellipse cx="{x}" cy="{y - 8}" rx="11" ry="10" fill="#fff"/>'
            f'<path d="M{x - 6} {y - 10}l4 2M{x + 6} {y - 10}l-4 2"/>')


def _person(x, y):
    return (f'<path d="M{x - 30} {y + 28}c0-20 11-27 30-27s30 7 30 27z" fill="#fff"/>'
            f'<circle cx="{x}" cy="{y - 13}" r="15" fill="#fff"/>' + _dot(x - 5, y - 14, 1.7) + _dot(x + 5, y - 14, 1.7)
            + f'<path d="M{x - 4} {y - 7}q4 3 8 0"/>')


def _ai(x, y):
    return (f'<path d="M{x} {y - 22}v-7"/>' + _dot(x, y - 30, 2.6)
            + f'<rect x="{x - 27}" y="{y - 22}" width="54" height="36" rx="13" fill="{BLUE}"/>'
            + _dot(x - 10, y - 5, 3) + _dot(x + 10, y - 5, 3) + f'<path d="M{x - 5} {y + 4}q5 4 10 0"/>'
            f'<path d="M{x - 17} {y + 14}v12h34v-12" fill="{BLUE}"/>')


def _document(x, y):
    return (f'<path d="M{x - 22} {y - 29}h30l14 14v43h-44z" fill="#fff"/><path d="M{x + 8} {y - 29}v14h14"/>'
            f'<path d="M{x - 12} {y - 5}h24M{x - 12} {y + 5}h24M{x - 12} {y + 15}h15" stroke="{SOFT}"/>')


def _storage(x, y):
    return (f'<path d="M{x - 30} {y - 18}v36c0 13 60 13 60 0v-36" fill="{BLUE}"/>'
            f'<ellipse cx="{x}" cy="{y - 18}" rx="30" ry="10" fill="{BLUE}"/><path d="M{x - 30} {y}c0 13 60 13 60 0"/>')


def _package(x, y):
    return (f'<path d="M{x} {y - 30}l31 14v28l-31 15l-31-15v-28z" fill="#fff"/>'
            f'<path d="M{x - 31} {y - 16}l31 14l31-14M{x} {y - 2}v29M{x - 15} {y - 23}l31 14"/>')


def _lock(x, y):
    return (f'<path d="M{x - 14} {y - 3}v-11c0-19 28-19 28 0v11"/>'
            f'<rect x="{x - 24}" y="{y - 4}" width="48" height="32" rx="6" fill="{GREEN}"/>'
            + _dot(x, y + 9, 3.4) + f'<path d="M{x} {y + 10}v8" stroke-width="2.4"/>')


ICONS = {"person": _person, "browser": _browser, "browser_warn": _browser_warn, "server": _server, "ai": _ai,
         "hacker": _hacker, "hacker_server": _hacker_server, "document": _document, "storage": _storage,
         "package": _package, "lock": _lock}


# ---------------------------------------------------------------- 글자
def text_width(text: str, size: float) -> float:
    """글자 폭 어림 (한글은 크고, 영어·숫자·빈칸은 작다). 조금 넉넉하게 잡는다."""
    return size * sum(0.95 if ord(c) > 0x2E80 else 0.32 if c in " .,!'’“”" else 0.62 for c in text)


def _fit(text: str, size: int, room: float, smallest: int = 17) -> int | None:
    """자리에 들어가는 글자 크기. 가장 작게 해도 넘치면 None."""
    return next((s for s in range(size, smallest - 1, -1) if text_width(text, s) <= room), None)


def _lines(s: dict) -> list[tuple[str, int, float]]:
    """컷 안의 글과 (원하는 크기, 쓸 수 있는 폭)."""
    arrow = END - START + 8
    return ([(s["left"]["name"], 20, 136), (s["right"]["name"], 20, 150), (f"“{s['says']}”", 22, arrow)]
            + [(s[k] if k == "note" or s.get("blocked") else f"“{s[k]}”", 20, arrow) for k in ("reply", "note") if s.get(k)])


def problems(scenes: list[dict]) -> list[str]:
    """그릴 수 없는 까닭. 빈 목록이면 그릴 수 있다."""
    if not 2 <= len(scenes) <= 4:
        return [f"컷이 {len(scenes)}개 (2~4개여야 함)"]
    out = []
    for i, s in enumerate(scenes, 1):
        out += [f"{i}번 컷에 모르는 그림: {s[k]['icon']}" for k in ("left", "right") if s[k]["icon"] not in ICONS]
        if not all((s[k]["name"] or "").strip() for k in ("left", "right")) or not (s["says"] or "").strip():
            out.append(f"{i}번 컷에 빈 글")
        if s.get("reply") and s.get("note"):
            out.append(f"{i}번 컷에 대답과 덧붙이는 말이 함께 있음")
        out += [f"{i}번 컷의 글이 너무 김: {t!r}" for t, size, room in _lines(s) if _fit(t, size, room) is None]
    return out


def _hacker_side(actor: dict) -> bool:
    """해커 쪽인가. AI가 '가짜 사이트'를 보통 서버나 웹 화면으로 적어 올 때가 있어 이름도 본다.
    (경고 화면과 자물쇠는 막는 쪽이라 이름이 '가짜…'로 시작해도 해커 쪽이 아니다)"""
    return actor["icon"] in ("hacker", "hacker_server") or (
        actor["icon"] not in ("browser_warn", "lock") and actor["name"].strip().startswith(("가짜", "해커")))


def _looks(actor: dict) -> dict:
    """해커가 만든 가짜 사이트·서버는 보통 서버나 웹 화면으로 적혀 와도 해커 컴퓨터로 그린다."""
    return {**actor, "icon": "hacker_server"} if actor["icon"] in ("server", "browser") and _hacker_side(actor) else actor


def _voice(actor: dict) -> str:
    """말하는 쪽의 색."""
    return BAD if _hacker_side(actor) else INK


def _cross(x, y, color) -> str:
    """막혔다는 X 표시."""
    return (f'<circle cx="{x}" cy="{y}" r="10" fill="#fff"/><path d="M{x - 6} {y - 6}l12 12m0-12l-12 12" '
            f'stroke="{color}" stroke-width="2.8" stroke-linecap="round"/>')


def describe(scenes: list[dict]) -> str:
    """그림을 볼 수 없는 사람에게 읽어 줄 글."""
    parts = []
    for i, s in enumerate(scenes, 1):
        tail = f" {s['right']['name']}: {s['reply']}" if s.get("reply") else f" ({s['note']})" if s.get("note") else ""
        parts.append(f"{i}. {s['left']['name']} → {s['right']['name']}: {s['says']}{tail}")
    return " / ".join(parts)


# ---------------------------------------------------------------- 그리기
def _text(x, y, text, size, weight=400, color=INK):
    return (f'<text x="{x}" y="{y}" text-anchor="middle" font-size="{size}" font-weight="{weight}" '
            f'fill="{color}">{escape(text)}</text>')


def _actor(actor, x, y, room):
    return (f'<g stroke="{INK}" stroke-width="1.8" fill="none" stroke-linecap="round" stroke-linejoin="round">'
            f'{ICONS[_looks(actor)["icon"]](x, y)}</g>' + _text(x, y + 53, actor["name"], _fit(actor["name"], 20, room), 600))


def _arrow(x1, x2, y, color=INK):
    d = 1 if x2 > x1 else -1
    return (f'<path d="M{x1} {y}H{x2}M{x2 - 9 * d} {y - 6}L{x2} {y}L{x2 - 9 * d} {y + 6}" stroke="{color}" '
            f'stroke-width="2.2" fill="none" stroke-linecap="round" stroke-linejoin="round"/>')


def draw(scenes: list[dict]) -> str:
    """컷 목록을 SVG 글로. 그릴 수 없으면 ValueError (먼저 problems 로 확인한다)."""
    if why := problems(scenes):
        raise ValueError(" · ".join(why))
    height, mid, arrow = ROW * len(scenes), (START + END) / 2, END - START + 8
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {height}" width="{WIDTH}" height="{height}" '
           f'role="img" aria-label="{escape(describe(scenes))}" font-family="{FONT}">',
           f'<rect x=".75" y=".75" width="{WIDTH - 1.5}" height="{height - 1.5}" rx="14" fill="#fff" stroke="{LINE}" stroke-width="1.5"/>']
    for i, s in enumerate(scenes):
        top, blocked = i * ROW, bool(s.get("blocked"))
        y, asks, answers = top + 68, _voice(s["left"]), _voice(s["right"])
        if i:
            out.append(f'<path d="M20 {top}H{WIDTH - 20}" stroke="{LINE}" stroke-width="1.5"/>')
        out.append(f'<circle cx="36" cy="{y}" r="15" fill="{INK}"/>' + _text(36, y + 6, str(i + 1), 17, 700, "#fff"))
        out += [_actor(s["left"], LEFT, y, 136), _actor(s["right"], RIGHT, y, 150)]
        reply, note = s.get("reply"), s.get("note")
        y1 = y - 8 if reply else y
        out.append(_text(mid, y1 - 12, f"“{s['says']}”", _fit(f"“{s['says']}”", 22, arrow), color=asks))
        out.append(_arrow(START, END, y1, asks))
        if blocked and not reply:  # 대답 없이 막힘 → 건넨 말이 가다가 막힌 것으로
            out.append(_cross(mid, y1, asks))
        if reply:
            y2 = y1 + 26
            out.append(_arrow(END, START, y2, answers))
            if blocked:
                out.append(_cross(mid, y2, answers))
                out.append(_text(mid, y2 + 30, reply, _fit(reply, 20, arrow), 600, answers))
            else:
                out.append(_text(mid, y2 + 30, f"“{reply}”", _fit(f"“{reply}”", 22, arrow), color=answers))
        elif note:
            out.append(_text(mid, y1 + 30, note, _fit(note, 20, arrow), 600, asks))
    out.append("</svg>")
    return "\n".join(out) + "\n"
