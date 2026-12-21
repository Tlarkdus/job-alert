"""공모전·인턴·채용 공고 → 텔레그램 알림. GitHub Actions에서 아침(05:07+예비)·저녁(18:07) 실행."""
import calendar, json, os, re, sys, time, urllib.parse, urllib.request
from pathlib import Path

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131 Safari/537.36"
SEEN = Path(__file__).with_name("seen.json")
PING = Path(__file__).with_name("ping.txt")  # 마지막으로 알림 보낸 슬롯
PAGES = {"contest": 3, "recruit": 5}  # 페이지당 20건. 하루 신규가 이보다 많으면 늘릴 것

CONTEST_IN = ["데이터", "분석", "빅데이터", "AI", "인공지능", "머신러닝", "딥러닝", "LLM", "에이전트", "알고리즘", "해커톤"]
CONTEST_OUT = ["영상", "숏폼", "UCC", "사진", "디자인", "포스터", "웹툰", "수기", "문학", "슬로건", "음악", "콩쿠르", "콩쿨", "필름", "광고", "캐릭터", "작곡", "창작", "등단", "게임잼"]

JOB_IN = ["데이터", "분석", "사이언티스트", "머신러닝", "딥러닝", "모델링", "컴퓨터비전", "비전", "NLP", "AI Research",
          "리서치 인턴", "연구소", "학생연구원", "연수생", "인턴연구원", "위촉연구원", "ML"]
JOB_OUT = ["백엔드", "프론트", "풀스택", "서버", "앱 개발", "웹 개발", "DevOps", "MLOps", "인프라", "서빙", "플랫폼 개발",
           "서비스 기획", "서비스기획", "PM", "PO", "영업", "세일즈", "마케팅", "디자이너", "경력직"]


def hit(title, words):
    t = title.lower()
    return any(re.search(r"(?<![a-z])" + re.escape(w.lower()) + r"(?![a-z])", t) if w.isascii() else w.lower() in t
               for w in words)


def wanted(title, inc, exc):
    return hit(title, inc) and not hit(title, exc)


# 공모전 참가 대상: 링커리어 대상 태그 중 하나는 있어야 하고(청소년 전용 등 제외), 본문에 지역·학교 한정 문구가 없어야 함
OK_TARGETS = {"대학생", "직장인/일반인", "대상 제한 없음"}
LIMITED = ["공유대학", "참여대학", "소재 대학", "도내 대학", "재학생에 한", "재학생만"]


def apollo(path):
    req = urllib.request.Request(f"https://linkareer.com{path}", headers={"User-Agent": UA})
    for wait in (60, 180, None):  # Actions 러너 IP가 가끔 403 받음(12/21) → 기다렸다 재시도
        try:
            html = urllib.request.urlopen(req, timeout=30).read().decode("utf-8")
            break
        except urllib.error.HTTPError as e:
            if e.code not in (403, 429, 503) or wait is None:
                raise
            print(f"{e.code} {path}, {wait}s 후 재시도")
            time.sleep(wait)
    data = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S).group(1)
    return json.loads(data)["props"]["pageProps"]["__APOLLO_STATE__"]


def open_to_me(x):
    """공모전 상세 페이지의 참가 대상·본문으로 지원 가능 여부 판단."""
    aid = x["id"][2:]
    st = apollo(f"/activity/{aid}")
    a = st[f"Activity:{aid}"]
    targets = {st[t["__ref"]].get("name") for t in a.get("targets") or []}
    text = st[a["detailText"]["__ref"]]["text"] if a.get("detailText") else ""
    time.sleep(1)
    return (not targets or targets & OK_TARGETS) and not any(w in text for w in LIMITED)


def linkareer(kind):
    """kind: contest | recruit(인턴+신입). 최신순 PAGES페이지."""
    out = []
    for p in range(1, PAGES[kind] + 1):
        state = apollo(f"/list/{kind}?page={p}")
        for k, a in state.items():
            if k.startswith("Activity:") and a.get("title"):
                out.append({"id": f"lk{a['id']}", "title": a["title"], "org": a.get("organizationName") or "",
                            "close": a.get("recruitCloseAt"), "url": f"https://linkareer.com/activity/{a['id']}"})
        time.sleep(1)
    print(kind, len(out), max((int(x["id"][2:]) for x in out), default=None))  # 수집이 멈췄는지 Actions 로그로 확인
    return out


def fmt(x):
    close = time.strftime("%m/%d", time.localtime(x["close"] / 1000)) if x["close"] else "상시"
    return f"• <a href=\"{x['url']}\">{esc(x['title'])}</a>\n  {esc(x['org'])} · 마감 {close}"


def esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def send(text):
    token, chat = os.environ["TELEGRAM_TOKEN"], os.environ["TELEGRAM_CHAT_ID"]
    body = urllib.parse.urlencode({"chat_id": chat, "text": text, "parse_mode": "HTML",
                                   "disable_web_page_preview": "true"}).encode()
    urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", body, timeout=30)


def main():
    seen = set(json.loads(SEEN.read_text())) if SEEN.exists() else set()
    first_run = not seen
    now_ms = time.time() * 1000
    sections = [("🏆 공모전", linkareer("contest"), CONTEST_IN, CONTEST_OUT, open_to_me),
                ("💼 인턴·채용", linkareer("recruit"), JOB_IN, JOB_OUT, None)]
    msgs, n_new = [], 0
    for name, items, inc, exc, check in sections:
        n_new += sum(x["id"] not in seen for x in items)
        new = [x for x in items if x["id"] not in seen and wanted(x["title"], inc, exc)
               and not (x["close"] and x["close"] < now_ms + 3 * 86400_000)]  # 3일 내 마감 제외
        if check:
            new = [x for x in new if check(x)]  # 제목 필터 통과분만 상세 페이지 확인
        seen.update(x["id"] for x in items)
        if new:
            msgs.append(f"<b>{name} {len(new)}건</b>\n" + "\n".join(fmt(x) for x in new))
    if "--dry" not in sys.argv:
        SEEN.write_text(json.dumps(sorted(seen)))
    text = "\n\n".join(msgs)
    # 아침(예비 포함 3회)·저녁 슬롯마다 최소 1통 → 조용한 날과 고장 난 날 구분
    slot = slot_of(time.time())
    pinged = PING.exists() and PING.read_text().strip() == slot
    if "--dry" in sys.argv:
        print(text or f"(새 공고 없음, 새로 확인 {n_new}건)")
        return
    if text:
        for i in range(0, len(text), 3800):  # 텔레그램 4096자 제한
            send(text[i:i + 3800])
    elif first_run:
        send("공고 알리미 연결 완료. 조건에 맞는 새 공고가 생기면 알려줄게요.")
    elif not pinged:
        send(f"🔕 새 공고 없음 (새로 확인 {n_new}건, 조건 통과 0건)")
    PING.write_text(slot)


def slot_of(ts):
    """KST 기준 '날짜 am/pm'. 아침 실행이 지연돼도 15시 전이면 am."""
    kst = time.gmtime(ts + 9 * 3600)
    return time.strftime("%Y-%m-%d ", kst) + ("am" if kst.tm_hour < 15 else "pm")


def _check():
    assert wanted("2027 AI 아이디어 경진대회", CONTEST_IN, CONTEST_OUT)
    assert not wanted("무신사 대학생 AI 브랜드 필름 공모전", CONTEST_IN, CONTEST_OUT)
    assert not wanted("PAID 체험단 모집", CONTEST_IN, CONTEST_OUT)          # 'AI' in 'PAID'는 무시
    assert wanted("[네이버] AI Research 인턴", JOB_IN, JOB_OUT)
    assert not wanted("백엔드 개발 인턴 (데이터 플랫폼)", JOB_IN, JOB_OUT)
    assert not wanted("HTML 퍼블리셔", JOB_IN, JOB_OUT)                     # 'ML' in 'HTML'은 무시
    utc = lambda *t: calendar.timegm((2025, 12, *t, 0, 0))
    assert slot_of(utc(22, 1)) == "2025-12-22 am"    # KST 10시(지연된 아침 실행)
    assert slot_of(utc(22, 9)) == "2025-12-22 pm"    # KST 18시
    assert slot_of(utc(21, 16)) == "2025-12-22 am"   # KST 자정 넘김


if __name__ == "__main__":
    _check()
    main()
