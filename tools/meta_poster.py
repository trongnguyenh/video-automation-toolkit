# -*- coding: utf-8 -*-
"""Vida Fe Diario - Facebook + Instagram poster (Meta Graph API).

Runs every ~20 minutes from GitHub Actions. Publishes each post in
posting_schedule_dec2026.json when its time (America/Chicago) has come,
to the Facebook Page and its linked Instagram account, then:
  * Facebook: adds the video link as the first comment (facebook.first_comment)
  * Quizzes: posts the answer (follow_up_comment) about 3 hours later on both
Progress is kept in state/meta_post_state.json so nothing is posted twice.

Environment:
  META_PAGE_TOKEN   Page access token (GitHub secret, never printed)
  META_PAGE_ID      Facebook Page id (default "me" = the Page the token belongs to)
  DRY_RUN=1         check token, accounts and images; publish nothing
  GRAPH_VERSION     default v22.0
"""
import json, os, sys, time, urllib.parse, urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCHEDULE = os.path.join(ROOT, "posting_schedule_dec2026.json")
STATE = os.path.join(ROOT, "state", "meta_post_state.json")
IMG_BASE = "https://raw.githubusercontent.com/trongnguyenh/video-automation-toolkit/0314f3f/cards/"
TZ = ZoneInfo("America/Chicago")
GRAPH = "https://graph.facebook.com/" + os.environ.get("GRAPH_VERSION", "v22.0")
TOKEN = os.environ.get("META_PAGE_TOKEN", "").strip()
PAGE_ID = os.environ.get("META_PAGE_ID", "me").strip()
DRY = os.environ.get("DRY_RUN", "") in ("1", "true", "yes")
LATE_LIMIT = timedelta(hours=6)       # skip (don't post) anything more than 6 h overdue
FOLLOWUP_AFTER = timedelta(hours=3)


def api(method, path, **params):
    params["access_token"] = TOKEN
    data = urllib.parse.urlencode(params).encode()
    url = f"{GRAPH}/{path}"
    if method == "GET":
        req = urllib.request.Request(url + "?" + data.decode())
    else:
        req = urllib.request.Request(url, data=data, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace").replace(TOKEN, "***")
        raise RuntimeError(f"{method} {path} -> HTTP {e.code}: {body[:400]}") from None


def load_state():
    if os.path.exists(STATE):
        return json.load(open(STATE, encoding="utf-8"))
    return {}


def save_state(st):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    json.dump(st, open(STATE, "w", encoding="utf-8"), ensure_ascii=False, indent=1, sort_keys=True)


def when(p):
    d = datetime.fromisoformat(p["date"] + "T" + p["time_local"])
    return d.replace(tzinfo=TZ)


def image_url(p):
    return IMG_BASE + p["image_file"].split("/")[-1]


def ig_account():
    r = api("GET", PAGE_ID, fields="name,instagram_business_account{id,username}")
    ig = r.get("instagram_business_account")
    if not ig:
        raise RuntimeError("No Instagram professional account is linked to this Facebook Page.")
    return r.get("name"), ig["id"], ig.get("username")


def post_facebook(p):
    r = api("POST", f"{PAGE_ID}/photos", url=image_url(p), caption=p["facebook"]["text"], published="true")
    pid = r.get("post_id") or r["id"]
    if p["facebook"].get("first_comment"):
        api("POST", f"{pid}/comments", message=p["facebook"]["first_comment"])
    return pid


def post_instagram(ig_id, p):
    c = api("POST", f"{ig_id}/media", image_url=image_url(p), caption=p["instagram"]["caption"])
    cid = c["id"]
    for _ in range(30):
        s = api("GET", cid, fields="status_code").get("status_code")
        if s == "FINISHED":
            break
        if s == "ERROR":
            raise RuntimeError("Instagram could not process the image")
        time.sleep(4)
    return api("POST", f"{ig_id}/media_publish", creation_id=cid)["id"]


def main():
    if not TOKEN:
        sys.exit("META_PAGE_TOKEN is not set.")
    posts = json.load(open(SCHEDULE, encoding="utf-8"))["posts"]
    page_name, ig_id, ig_user = ig_account()
    print(f"Page: {page_name} | Instagram: @{ig_user}")
    now = datetime.now(TZ)

    if DRY:
        bad = []
        for p in posts:
            if p.get("requires_manual"):
                continue
            try:
                urllib.request.urlopen(urllib.request.Request(image_url(p), method="HEAD"), timeout=30)
            except Exception:
                bad.append(p["post_id"])
        print("DRY RUN: token OK, accounts found.", "Missing images: " + ", ".join(bad) if bad else "All images reachable.")
        due = [p["post_id"] for p in posts if not p.get("requires_manual") and when(p) <= now]
        print("Posts already due now:", due or "none")
        return

    st = load_state()
    errors = []
    for p in posts:
        pid, t = p["post_id"], when(p)
        if p.get("requires_manual") or t > now:
            continue
        s = st.setdefault(pid, {})
        late = now - t > LATE_LIMIT
        for net in ("facebook", "instagram"):
            if s.get(net) or s.get(net + "_skipped"):
                continue
            if late:
                s[net + "_skipped"] = f"more than 6 h overdue at {now:%Y-%m-%d %H:%M}"
                print(f"{pid} {net}: skipped (too late)")
                continue
            try:
                s[net] = post_facebook(p) if net == "facebook" else post_instagram(ig_id, p)
                s[net + "_at"] = now.isoformat(timespec="minutes")
                print(f"{pid} {net}: posted")
            except Exception as e:
                errors.append(f"{pid} {net}: {e}")
                print(errors[-1])
            save_state(st)
        if p.get("follow_up_comment") and now - t >= FOLLOWUP_AFTER:
            for net in ("facebook", "instagram"):
                key = net + "_followup"
                if s.get(net) and not s.get(key):
                    try:
                        api("POST", f"{s[net]}/comments", message=p["follow_up_comment"])
                        s[key] = True
                        print(f"{pid} {net}: answer comment posted")
                    except Exception as e:
                        errors.append(f"{pid} {net} follow-up: {e}")
                        print(errors[-1])
            save_state(st)
    if errors:
        sys.exit("Some posts failed:\n" + "\n".join(errors))


if __name__ == "__main__":
    main()
