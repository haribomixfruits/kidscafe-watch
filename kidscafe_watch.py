#!/usr/bin/env python3
"""서울형 키즈카페(후암동점) 취소표 감시 스크립트 - 표준 라이브러리만 사용

달력 칸의 "1회 공용 0 / 2회 공용 6" 같은 숫자를 읽어서,
  - 0이던 회차가 1 이상으로 바뀌면 "취소표"
  - 새로 생긴 날짜/회차에 자리가 있으면 "신규 오픈"
알림을 보냅니다.

명령
  python3 kidscafe_watch.py --dump   # 현재 읽힌 달력을 화면에 출력 (처음에 꼭 확인)
  python3 kidscafe_watch.py --test   # 알림 테스트
  python3 kidscafe_watch.py --once   # 한 번만 확인하고 종료 (클라우드/예약실행용)
  python3 kidscafe_watch.py          # 계속 감시 (기본 5분 간격)

환경변수(모두 선택, NTFY_TOPIC 또는 TG_*는 알림용으로 필요)
  KC_URL       달력 주소 (기본: 후암동점 12월)
  KC_DAYS      볼 날짜만 지정. 예: "3,5,12"  (비우면 전체)
  KC_SESS      볼 회차만 지정. 예: "1,2"     (비우면 전체)
  KC_INTERVAL  확인 주기(초), 기본 300
  KC_STATE     이전 상태 저장 파일, 기본 state.json
  NTFY_TOPIC   ntfy 토픽 이름
  TG_TOKEN, TG_CHAT  텔레그램 봇 토큰, 채팅 ID
"""
import os
import re
import sys
import json
import time
import html
import urllib.request
import urllib.parse
from datetime import datetime

URL = os.environ.get(
    "KC_URL",
    "https://umppa.seoul.go.kr/icare/user/kidsCafeResve/BD_selectKidsCafeResveCal.do?q_fcltyId=YS241201&q_fcltyStle=",
)
DAYS = {int(x) for x in re.findall(r"\d+", os.environ.get("KC_DAYS", ""))}
SESS = {int(x) for x in re.findall(r"\d+", os.environ.get("KC_SESS", ""))}
INTERVAL = max(60, int(os.environ.get("KC_INTERVAL", "300")))
STATE = os.environ.get("KC_STATE", "state.json")
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "")
TG_TOKEN = os.environ.get("TG_TOKEN", "")
TG_CHAT = os.environ.get("TG_CHAT", "")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36"


def log(msg):
    print(f"[{datetime.now():%m-%d %H:%M:%S}] {msg}", flush=True)


def fetch():
    req = urllib.request.Request(URL, headers={"User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read().decode(r.headers.get_content_charset() or "utf-8", "replace")


def to_text(raw):
    raw = re.sub(r"(?is)<(script|style).*?</\1>", " ", raw)
    raw = re.sub(r"(?s)<[^>]+>", " ", raw)
    return re.sub(r"\s+", " ", html.unescape(raw))


TOKEN = re.compile(r"(\d+)\s*회\s*([^\d\s]+)\s*(\d+)|(\d+)")


def parse(raw):
    """returns {"2026-12-02 2회": 6, ...}"""
    text = to_text(raw)
    m = re.search(r"(20\d\d)\s*[.\-년]\s*(\d{1,2})", text)
    ym = f"{m.group(1)}-{int(m.group(2)):02d}" if m else "?"
    out, day = {}, None
    for t in TOKEN.finditer(text):
        if t.group(1):
            if day is None:
                continue
            sess, count = int(t.group(1)), int(t.group(3))
            out[f"{ym}-{day:02d} {sess}회"] = count
        else:
            n = int(t.group(4))
            if 1 <= n <= 31:
                day = n
    return out


def wanted(key):
    day = int(key[8:10]) if key[0] != "?" else int(key.split("-")[1][:2])
    sess = int(key.split(" ")[1].rstrip("회"))
    return (not DAYS or day in DAYS) and (not SESS or sess in SESS)


def notify(message):
    sent = False
    if NTFY_TOPIC:
        try:
            req = urllib.request.Request(
                f"https://ntfy.sh/{NTFY_TOPIC}", data=message.encode("utf-8"), headers={"Priority": "high"}
            )
            urllib.request.urlopen(req, timeout=15).read()
            sent = True
        except Exception as e:
            log(f"ntfy 전송 실패: {e}")
    if TG_TOKEN and TG_CHAT:
        try:
            data = urllib.parse.urlencode({"chat_id": TG_CHAT, "text": message}).encode()
            urllib.request.urlopen(
                f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage", data=data, timeout=15
            ).read()
            sent = True
        except Exception as e:
            log(f"텔레그램 전송 실패: {e}")
    if not sent:
        log("(알림 미설정 또는 실패) " + message)


def load_state():
    try:
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def save_state(cur):
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(cur, f, ensure_ascii=False)


def check_once():
    cur = parse(fetch())
    if not cur:
        log("달력 숫자를 하나도 못 읽었습니다(접속 차단/구조 변경 가능). 이전 상태는 유지합니다.")
        return
    cur = {k: v for k, v in cur.items() if wanted(k)}
    prev = load_state()
    if prev is None:
        log(f"기준값 저장: {len(cur)}개 회차 중 자리 있음 {sum(1 for v in cur.values() if v > 0)}개")
    else:
        alerts = []
        for k, v in sorted(cur.items()):
            if v <= 0:
                continue
            if k in prev and prev[k] == 0:
                alerts.append(f"취소표! {k} 잔여 {v}")
            elif k not in prev:
                alerts.append(f"신규 오픈 {k} 잔여 {v}")
        if alerts:
            notify("후암동 키즈카페\n" + "\n".join(alerts) + f"\n{URL}")
            log("알림 전송: " + " / ".join(alerts))
        else:
            log("변화 없음")
    save_state(cur)


def main():
    if "--test" in sys.argv:
        notify("키즈카페 감시 테스트 알림입니다.")
        return
    if "--dump" in sys.argv:
        cur = parse(fetch())
        if not cur:
            log("달력 숫자를 못 읽었습니다. 이 화면 그대로 알려주세요.")
        for k, v in sorted(cur.items()):
            print(f"{k}: {v}{'  <- 자리 있음' if v > 0 else ''}")
        return
    if "--once" in sys.argv:
        try:
            check_once()
        except Exception as e:
            log(f"확인 실패(다음 회차에 다시 시도): {e}")
        return
    log(f"감시 시작: {INTERVAL}초마다 확인 (Ctrl+C로 종료)")
    while True:
        try:
            check_once()
        except Exception as e:
            log(f"확인 실패: {e}")
        time.sleep(INTERVAL)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
