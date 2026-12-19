"""물때노트 '내일 물때' 알림 보내기. 매일 저녁 GitHub 자동 작업이 돌린다.

1. 알림 신청 목록을 Cloudflare(ALERT_URL/list)에서 받는다. 익명 키와 항구 번호뿐이다.
2. 신청된 항구마다 내일 만조·간조 시각을 tide/ 물때표(앱과 같은 것)에서 읽는다. 없으면 공공데이터 조석예보(15156018).
3. 앱인토스 대량 발송 API 로 보낸다 (mTLS 인증서 필요, 밤 9시~아침 8시는 토스가 보류한다).

환경변수: ALERT_URL, LIST_TOKEN, DATA_GO_KR_KEY, MTLS_CERT, MTLS_KEY (PEM 글자 그대로), TEMPLATE_CODE
  python notify.py --dry    보내지 않고 보낼 내용만 찍는다
  python notify.py --check  인증서가 토스 서버에 먹는지만 본다 (메시지 안 보냄)
"""
import datetime as dt
import json
import os
import sys
import tempfile
import time
from urllib.parse import quote

import requests

TIDE_API = "https://apis.data.go.kr/1192136/tideFcstHghLw/GetTideFcstHghLwApiService"
SEND_API = "https://apps-in-toss-api.toss.im/api-partner/v1/apps-in-toss/messenger/send-bulk-message"
NAMES = json.load(open(os.path.join(os.path.dirname(__file__), "stations.json"), encoding="utf-8"))
DRY = "--dry" in sys.argv or "--check" in sys.argv
CHECK = "--check" in sys.argv
VERIFY_API = "https://apps-in-toss-api.toss.im/api-partner/v1/apps-in-toss/users/anon-key/verify"


STATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "state", "sent.json")


def sent():
    """마지막으로 알림을 보낸 내일 날짜. PC 예약과 GitHub 예비 예약이 겹쳐도 두 번 보내지 않는다."""
    try:
        return json.load(open(STATE, encoding="utf-8"))["last"]
    except (OSError, ValueError, KeyError):
        return None


def mark(v):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    json.dump({"last": v}, open(STATE, "w", encoding="utf-8"))


def now_kst():
    return dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=9)


def subs():
    r = requests.get(os.environ["ALERT_URL"].rstrip("/") + "/list",
                     headers={"Authorization": "Bearer " + os.environ["LIST_TOKEN"]}, timeout=30)
    r.raise_for_status()
    return r.json()["subs"]


def tide(st, day):
    # 앱에 든 것과 같은 물때표(tide/DT_xxxx.json, 2027-12-31 까지)를 먼저 본다. 앱 화면과 시각이 꼭 같아진다.
    f = os.path.join(os.path.dirname(__file__), "tide", st + ".json")
    if os.path.exists(f):
        ev = json.load(open(f, encoding="utf-8")).get(day.strftime("%Y-%m-%d"))
        if ev and 2 <= len(ev) <= 4:
            return [(t, k) for t, k in ev]
    return tide_api(st, day)


def tide_api(st, day):
    key = os.environ["DATA_GO_KR_KEY"]
    key = key if "%" in key else quote(key, safe="")
    url = "%s?serviceKey=%s&type=json&numOfRows=20&pageNo=1&obsCode=%s&reqDate=%s" % (TIDE_API, key, st, day.strftime("%Y%m%d"))
    for wait in (0, 5, 20):
        time.sleep(wait)
        try:
            j = requests.get(url, timeout=30).json()
            items = j.get("body", {}).get("items", {})
            it = items.get("item", items) if isinstance(items, dict) else items
            it = it if isinstance(it, list) else [it]
            want = day.strftime("%Y-%m-%d")
            ev = sorted((x["predcDt"][11:16], "H" if int(x["extrSe"]) % 2 else "L") for x in it if x and x["predcDt"].startswith(want))
            if 2 <= len(ev) <= 4:
                return ev
            return None  # 이상한 날은 보내지 않는다 (틀린 시각을 보내느니 안 보낸다)
        except Exception as e:  # noqa: BLE001
            print("  다시 시도", st, e)
    return None


def cert_files(d):
    cf, kf = os.path.join(d, "c.pem"), os.path.join(d, "k.pem")
    open(cf, "w").write(os.environ["MTLS_CERT"].strip() + "\n")
    open(kf, "w").write(os.environ["MTLS_KEY"].strip() + "\n")
    return cf, kf


def check():
    """가짜 키로 검증 API 를 불러 본다. 인증서가 틀리면 TLS 단계에서 끊기거나 401/403 이 온다."""
    with tempfile.TemporaryDirectory() as d:
        try:
            r = requests.post(VERIFY_API, json={"anonKey": "check-only"}, headers={"x-anon-key": "check-only"},
                              cert=cert_files(d), timeout=30)
        except requests.exceptions.SSLError as e:
            print("인증서 실패(TLS):", str(e)[:200])
            sys.exit(1)
        print("토스 서버 응답 HTTP", r.status_code, r.text[:300])
        if r.status_code in (401, 403):
            sys.exit(1)


def main():
    if CHECK:
        check()
    tomorrow = (dt.datetime.utcnow() + dt.timedelta(hours=9)).date() + dt.timedelta(days=1)
    if not DRY:
        if sent() == str(tomorrow):
            print(tomorrow, "물때는 이미 보냄")
            return
        if os.environ.get("GITHUB_EVENT_NAME") != "workflow_dispatch" and not 17 <= now_kst().hour < 21:
            print("저녁(17~21시)이 아니라 건너뜀. 자정을 넘기면 '내일' 이 하루 밀린다", now_kst())
            return
    people = subs()
    print("신청", len(people), "명, 내일", tomorrow)
    if not people:
        if not DRY:
            mark(str(tomorrow))  # 보낼 사람이 없으면 오늘 일은 끝
        return
    by = {}
    for p in people:
        by.setdefault(p["st"], []).append(p["anonKey"])
    ctx = []
    for st, keys in by.items():
        ev = tide(st, tomorrow)
        if not ev or st not in NAMES:
            print("  건너뜀", st, NAMES.get(st), ev)
            continue
        low = "·".join(t for t, k in ev if k == "L") or "-"
        high = "·".join(t for t, k in ev if k == "H") or "-"
        c = {"port": NAMES[st], "low": low, "high": high, "st": st}
        print("  %s %d명: 간조 %s, 만조 %s" % (NAMES[st], len(keys), low, high))
        ctx += [{"anonKey": k, "context": c} for k in keys]
    if DRY or not ctx:
        return
    with tempfile.TemporaryDirectory() as d:
        cf, kf = cert_files(d)
        code = os.environ.get("TEMPLATE_CODE", "mulddae-note-mulddae-note-tomorrow")
        for i in range(0, len(ctx), 2500):
            r = requests.post(SEND_API, json={"templateSetCode": code, "contextList": ctx[i:i + 2500]},
                              cert=(cf, kf), timeout=60)
            j = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
            s = j.get("success") or {}
            print("  보냄 HTTP", r.status_code, j.get("resultType"), "메시지", s.get("msgCount"), "푸시", s.get("sentPushCount"),
                  (j.get("error") or ""))
            if r.status_code >= 400 or j.get("resultType") != "SUCCESS":
                sys.exit(1)
            mark(str(tomorrow))  # 한 묶음이라도 나갔으면 다시 보내지 않는다


if __name__ == "__main__":
    main()
