# -*- coding: utf-8 -*-
"""국립해양조사원 바다낚시지수·갯벌체험지수를 받아 docs/ 에 작은 JSON 으로 둔다.

GitHub Actions 가 하루 두 번 돌린다. 인증키는 저장소 비밀값 DATA_GO_KR_KEY.
출처: 해양수산부 국립해양조사원 (공공누리 제1유형)
"""
import json, os, sys, time, urllib.parse, urllib.request, datetime as dt

KEY = os.environ.get("DATA_GO_KR_KEY", "").strip()
BASE = "https://apis.data.go.kr/1192136"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs")


def get_all(path, extra):
    rows, page = [], 1
    while page < 20:
        q = {"serviceKey": KEY, "type": "json", "pageNo": page, "numOfRows": 300}
        q.update(extra)
        url = "%s/%s?%s" % (BASE, path, urllib.parse.urlencode(q))
        for attempt in range(3):
            try:
                with urllib.request.urlopen(url, timeout=40) as r:
                    j = json.loads(r.read().decode("utf-8"))
                break
            except Exception as e:  # noqa: BLE001
                if attempt == 2:
                    raise
                time.sleep(5)
        head = j.get("header") or {}
        if head.get("resultCode") != "00":
            raise SystemExit("%s 실패: %s" % (path, head))
        items = ((j.get("body") or {}).get("items") or {}).get("item") or []
        rows += items
        if len(items) < 300:
            break
        page += 1
    return rows


def fishing():
    rows = get_all("fcstFishingv2/GetFcstFishingApiServicev2", {"gubun": "갯바위"})
    pts = {}
    for x in rows:
        name = x["seafsPstnNm"]
        p = pts.setdefault(name, {"name": name, "lat": x["lat"], "lon": x["lot"], "days": {}})
        half = "am" if x["predcNoonSeCd"] == "오전" else "pm"
        slot = p["days"].setdefault(x["predcYmd"], {}).setdefault(half, {
            "tide": x.get("tdlvHrCn"),
            "wave": [x.get("minWvhgt"), x.get("maxWvhgt")],
            "wtemp": [x.get("minWtem"), x.get("maxWtem")],
            "air": [x.get("minArtmp"), x.get("maxArtmp")],
            "wind": [x.get("minWspd"), x.get("maxWspd")],
            "fish": [],
        })
        fish = x.get("seafsTgfshNm")
        if fish and fish != "-":
            slot["fish"].append([fish, x.get("totalIndex")])
        else:
            slot.setdefault("index", x.get("totalIndex"))
    return sorted(pts.values(), key=lambda p: p["name"])


def mudflat():
    rows = get_all("fcstMudflatv2/GetFcstMudflatApiServicev2", {})
    pts = {}
    for x in rows:
        name = x["mdftExpcnVlgNm"]
        p = pts.setdefault(name, {"name": name, "lat": x["lat"], "lon": x["lot"], "days": {}})
        p["days"][x["predcYmd"]] = {
            "from": x.get("mdftExprnBgngTm"), "to": x.get("mdftExprnEndTm"),
            "air": [x.get("minArtmp"), x.get("maxArtmp")],
            "wind": [x.get("minWspd"), x.get("maxWspd")],
            "weather": x.get("weather"), "index": x.get("totalIndex"),
        }
    return sorted(pts.values(), key=lambda p: p["name"])


def seasplit():
    """바다 갈라짐(바닷길) 열리는 시각. 한 날에 두 번 열리기도 한다."""
    rows = get_all("fcstSeaSplitv2/GetFcstSeaSplitApiServicev2", {})
    pts = {}
    for x in rows:
        name = x["splocPstnNm"]
        p = pts.setdefault(name, {"name": name, "lat": x["lat"], "lon": x["lot"], "days": {}})
        p["days"].setdefault(x["predcYmd"], []).append({
            "from": x.get("splocBgngDt"), "to": x.get("splocEndDt"),
            "wind": [x.get("minWspd"), x.get("maxWspd")],
            "weather": x.get("weather"), "index": x.get("totalIndex"),
        })
    for p in pts.values():
        for d in p["days"].values():
            d.sort(key=lambda w: w["from"] or "")
    return sorted(pts.values(), key=lambda p: p["name"])


def warn():
    """기상청 기상특보 현황(getPwnStatus)에서 지금 발효 중인 특보와 구역만 뽑는다.
    t6 글은 'o 풍랑주의보 : 서해중부먼바다, ...' 처럼 줄마다 특보 하나씩 온다."""
    import re
    q = {"serviceKey": KEY, "dataType": "JSON", "pageNo": 1, "numOfRows": 10}
    url = "https://apis.data.go.kr/1360000/WthrWrnInfoService/getPwnStatus?" + urllib.parse.urlencode(q)
    with urllib.request.urlopen(url, timeout=40) as r:
        j = json.loads(r.read().decode("utf-8"))
    head = (j.get("response") or {}).get("header") or {}
    if head.get("resultCode") not in ("00", "03"):  # 03 = 자료 없음(특보 없음)
        raise SystemExit("특보 실패: %s" % head)
    items = (((j.get("response") or {}).get("body") or {}).get("items") or {}).get("item") or []
    out = []
    for it in items[:1]:
        for line in re.split(r"[\r\n]+", it.get("t6") or ""):
            m = re.match(r"\s*o\s*(\S+(?:주의보|경보))\s*:\s*(.+)", line)
            if m:
                out.append({"kind": m.group(1), "areas": m.group(2).strip(), "tm": it.get("tmFc")})
    return out


def save(name, points):
    kst = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=9)
    body = {"updated": kst.strftime("%Y-%m-%d %H:%M"), "source": "국립해양조사원", "points": points}
    with open(os.path.join(OUT, name), "w", encoding="utf-8") as f:
        json.dump(body, f, ensure_ascii=False, separators=(",", ":"))
    print(name, len(points), "곳")


if __name__ == "__main__":
    if not KEY:
        sys.exit("DATA_GO_KR_KEY 가 없습니다")
    os.makedirs(OUT, exist_ok=True)
    if "--warn" in sys.argv:  # 특보만 (매시간)
        save("warn.json", warn())
        sys.exit(0)
    save("fishing.json", fishing())
    try:
        save("mudflat.json", mudflat())
    except Exception as e:  # noqa: BLE001  갯벌은 없어도 낚시는 올린다
        print("갯벌 실패:", e)
    try:
        save("seasplit.json", seasplit())
    except Exception as e:  # noqa: BLE001
        print("바닷길 실패:", e)
