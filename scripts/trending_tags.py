#!/usr/bin/env python3
"""Daily viral hashtags: what is trending on YouTube India today, filtered for a family cartoon channel, mixed with
the channel's evergreen niche tags so every upload gets a fresh, rotating set.

  python scripts/trending_tags.py refresh [--out data/trending_tags.json] [--if-stale]   # ~4 quota units
  python scripts/trending_tags.py pick short "#shorts #ballrace #marblerace" "ball race"   # print a hashtag line
  python scripts/trending_tags.py show

Data: videos.list chart=mostPopular regionCode=IN (all + Film & Animation 1, Gaming 20, Entertainment 24; 1 unit each,
50 videos each). Hashtags come from titles, descriptions and video tags; score = frequency x log10(views), boosted
for niche words and for the kid-friendly categories, and only tags used by >= 2 different channels survive (that drops
one channel's own brand tags). Politics / religion-conflict / adult / gambling / spam tags are dropped.

Uploads call hashtag_line() / pick(): 2-3 evergreen + 3-5 trending, rotated by the number of uploads in
data/history.json so two consecutive uploads never get the same mix. The file is refreshed when older than 24 h
(stats.yml keeps it fresh on the `data` branch; an uploader with YouTube creds refetches when it is stale).
If the local LLM server is already running, it picks the trending tags that fit the video topic; otherwise rules.
"""
import datetime as dt, json, math, os, re, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DATA = os.path.join(ROOT, "data", "trending_tags.json")
HIST = os.path.join(ROOT, "data", "history.json")
MAX_AGE_H = 24
CATEGORIES = {"": "all", "1": "Film & Animation", "20": "Gaming", "24": "Entertainment"}
SKIP_CATEGORIES = {"25", "29"}   # News & Politics, Nonprofits & Activism: never borrow their tags
CAT_BOOST = {"1": 1.6, "20": 1.3, "24": 1.1, "": 1.0}

EVERGREEN = {
    "short": ["#shorts", "#ballrace", "#marblerace", "#satisfying", "#physics", "#simulation", "#guessthewinner",
              "#animation", "#bouncebhai"],
    "te": ["#moralstory", "#telugustories", "#telugukathalu", "#cartoon", "#bouncebhai", "#telugucartoon"],
    "hi": ["#moralstory", "#hindikahani", "#hindistories", "#cartoon", "#bouncebhai", "#kahaniya"],
    "en": ["#moralstory", "#englishstories", "#kidsstories", "#cartoon", "#bouncebhai", "#bedtimestories"],
}
# words that make a trending tag fit this channel (cartoons, stories, physics races, casual games, family fun)
NICHE = re.compile(r"(cartoon|animat|story|stories|kahani|katha|kids|moral|satisf|physics|simulat|race|marble|ball|game|"
                   r"gaming|puzzle|funny|comedy|fun|cute|magic|challenge|telugu|hindi|india|desi|family|toon|anime|"
                   r"minecraft|roblox|asmr|artist|drawing|diy|science|facts|festival|diwali|holi|"
                   r"christmas|newyear|sankranti|pongal|cricket|ipl)", re.I)
# brand-unsafe / off-niche: politics, communal, adult, gambling/betting, crime, violence, drugs, crypto spam.
# Long words match anywhere in the tag; short words only as the whole tag or its start (so #photography, #award,
# #alphabet, #trip survive while #hotgirl, #warnews, #betting, #ripsir do not).
UNSAFE = re.compile(r"(congress|kejriwal|election|politic|protest|hindu|muslim|islam|christian|jihad|pakistan|"
                    r"attack|terror|murder|crime|police|accident|death|sexy|nsfw|adult|bikini|romance|romantic|"
                    r"girlfriend|boyfriend|bhabhi|aunty|betting|casino|rummy|teenpatti|satta|gambl|lottery|crypto|"
                    r"bitcoin|forex|trading|giveaway|drunk|alcohol|smoking|horror|ghost|bhoot|scary|exposed|"
                    r"breaking|viralvideo|leaked|abuse|fight|prank)", re.I)
UNSAFE_START = re.compile(r"^#(bjp|modi|rahul|aap|vote|riot|sikh|caste|war|army|rip|sex|hot|xxx|18|kiss|nude|bet|"
                          r"loan|earn|money|drug|beer|daru|gun|leak|mms|roast|gali|news|live|dead)", re.I)


def unsafe(tag):
    return bool(UNSAFE.search(tag) or UNSAFE_START.search(tag))


# tags that say nothing (YouTube ignores them anyway) or are already in our evergreen set
GENERIC = {"#shorts", "#short", "#youtubeshorts", "#ytshorts", "#shortsfeed", "#shortvideo", "#shortsvideo", "#viral",
           "#trending", "#trend", "#fyp", "#foryou", "#foryoupage", "#explore", "#explorepage", "#reels", "#reel",
           "#instagram", "#instareels", "#youtube", "#subscribe", "#like", "#likes", "#follow", "#tiktok", "#video",
           "#new", "#newvideo", "#latest", "#official", "#officialvideo", "#hd", "#4k", "#1million", "#1m",
           "#viralshorts", "#trendingshorts", "#shortsviral", "#feed", "#public", "#india", "#love"}
TAG_RE = re.compile(r"#([0-9A-Za-z_\u0900-\u097F\u0C00-\u0C7F]{3,30})")


# ------------------------------------------------------------------------------------------------ fetch + score
def _norm(tag):
    t = "#" + re.sub(r"[^0-9A-Za-z_\u0900-\u097F\u0C00-\u0C7F]", "", str(tag).lstrip("#")).lower()
    return t if 4 <= len(t) <= 31 and not t[1:].isdigit() and not t[1:].replace("_", "").isdigit() else ""


def _tags_of(video):
    sn = video.get("snippet", {})
    found = set(_norm("#" + m) for m in TAG_RE.findall(sn.get("title", "") + "\n" + sn.get("description", "")[:2500]))
    for t in sn.get("tags", [])[:25]:   # plain video tags count too, when they are one word / short phrase
        if len(t) <= 24 and len(t.split()) <= 3:
            found.add(_norm(t.replace(" ", "")))
    found.discard("")
    return found


def fetch(yt, region="IN"):
    """Raw mostPopular videos per category (dedupe by id). One videos.list call (1 unit) per category."""
    videos = {}
    for cat in CATEGORIES:
        kw = {"part": "snippet,statistics", "chart": "mostPopular", "regionCode": region, "maxResults": 50}
        if cat:
            kw["videoCategoryId"] = cat
        try:
            items = yt.videos().list(**kw).execute().get("items", [])
        except Exception as e:   # some categories have no chart in some regions
            print(f"trending: category {cat or 'all'} failed: {str(e)[:160]}", flush=True)
            continue
        for v in items:
            v.setdefault("_cats", set()).add(cat)
            if v["id"] in videos:
                videos[v["id"]]["_cats"].add(cat)
            else:
                videos[v["id"]] = v
        print(f"trending: {CATEGORIES[cat]}: {len(items)} videos", flush=True)
    return list(videos.values())


def score(videos):
    """-> ranked list of {tag, score, freq, views, channels, cats} with unsafe / generic / single-channel tags dropped."""
    agg = {}
    brands = set()
    for v in videos:
        sn = v.get("snippet", {})
        if sn.get("categoryId") in SKIP_CATEGORIES:
            continue
        ch = sn.get("channelTitle", "")
        brands.add(_norm(ch.replace(" ", "")))
        views = int(float((v.get("statistics") or {}).get("viewCount", 0) or 0))
        for t in _tags_of(v):
            a = agg.setdefault(t, {"tag": t, "freq": 0, "views": 0, "channels": set(), "cats": set()})
            a["freq"] += 1
            a["views"] += views
            a["channels"].add(ch)
            a["cats"] |= set(v.get("_cats") or {""}) | ({sn.get("categoryId")} if sn.get("categoryId") else set())
    out = []
    for t, a in agg.items():
        if t in GENERIC or t in brands or unsafe(t) or len(a["channels"]) < 2:
            continue
        s = a["freq"] * math.log10(1 + a["views"])
        s *= max(CAT_BOOST.get(c, 1.0) for c in a["cats"]) if a["cats"] else 1.0
        if NICHE.search(t):
            s *= 2.0
        out.append({"tag": t, "score": round(s, 1), "freq": a["freq"], "views": a["views"],
                    "channels": len(a["channels"]), "cats": sorted(c or "all" for c in a["cats"]),
                    "niche": bool(NICHE.search(t))})
    out.sort(key=lambda x: -x["score"])
    return out[:80]


def refresh(path=DATA, yt=None, region="IN"):
    if yt is None:
        sys.path.insert(0, HERE)
        from yt_client import youtube
        yt = youtube(check_channel=False)
    ranked = score(fetch(yt, region))
    now = dt.datetime.now(dt.timezone.utc)
    data = {"date": now.astimezone(dt.timezone(dt.timedelta(hours=5, minutes=30))).strftime("%Y-%m-%d"),
            "fetched_at": now.isoformat(timespec="seconds"), "region": region, "trending": ranked,
            "evergreen": EVERGREEN}
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    json.dump(data, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"trending: saved {len(ranked)} tags to {path}: {' '.join(x['tag'] for x in ranked[:15])}", flush=True)
    return data


# ------------------------------------------------------------------------------------------------ load
def age_hours(data):
    try:
        t = dt.datetime.fromisoformat(data["fetched_at"])
        return (dt.datetime.now(dt.timezone.utc) - t).total_seconds() / 3600
    except Exception:
        return 1e9


def _read(path):
    try:
        return json.load(open(path, encoding="utf-8"))
    except Exception:
        return None


def load(path=DATA, max_age_h=MAX_AGE_H, allow_fetch=True):
    """Freshest copy of the trending file: local file, then the `data` branch (stats.yml refreshes it there daily),
    then a live fetch when both are older than max_age_h and YouTube creds are available. Never raises."""
    best = _read(path)
    if best is None or age_hours(best) > max_age_h:
        try:
            raw = subprocess.run(["git", "-C", ROOT, "show", "origin/data:trending_tags.json"], capture_output=True,
                                 timeout=20).stdout
            other = json.loads(raw) if raw.strip() else None
            if other and (best is None or age_hours(other) < age_hours(best)):
                best = other
        except Exception:
            pass
    if (best is None or age_hours(best) > max_age_h) and allow_fetch and os.environ.get("YT_CLIENT_ID"):
        try:
            best = refresh(path)
        except BaseException as e:   # yt_client raises SystemExit on missing creds
            print(f"trending: live refresh failed ({str(e)[:160]}), using {'stale' if best else 'evergreen-only'} tags",
                  flush=True)
    return best or {"trending": [], "evergreen": EVERGREEN, "fetched_at": ""}


# ------------------------------------------------------------------------------------------------ pick
def upload_counter():
    """Number of uploads so far: grows by one per upload, so consecutive uploads rotate to a different mix."""
    try:
        return len(json.load(open(HIST, encoding="utf-8")))
    except Exception:
        return int(dt.datetime.now(dt.timezone.utc).timestamp() // 3600)


def _llm_rank(cands, topic, kind):
    """Ask the local model (only if its server is ALREADY running) which candidates fit the video. [] on any issue."""
    if not topic:
        return []
    try:
        sys.path.insert(0, HERE)
        import local_llm as L
        if not L.healthy():
            return []
        pool = [c["tag"] for c in cands[:30]]
        prompt = (f"A family-friendly YouTube {'Short' if kind == 'short' else 'cartoon moral story'} is about: {topic}\n"
                  f"Trending hashtags in India today: {' '.join(pool)}\n"
                  "Pick up to 8 of THESE hashtags that a viewer of this video would plausibly search or enjoy. Skip "
                  "anything about a specific film, celebrity, brand, politics, religion or adult content. "
                  'Return JSON {"tags": ["#tag", ...]} using only hashtags from the list, best first.')
        r = L.chat_json([{"role": "user", "content": prompt}], temperature=0.2, max_tokens=150, timeout=240,
                        retries=0, label="trending tags")
        ok = set(pool)
        return [t for t in (_norm(x) for x in (r.get("tags") or []) if isinstance(x, str)) if t in ok][:8]
    except Exception as e:
        print("trending: llm pick skipped:", str(e)[:120], flush=True)
        return []


def _rotate(seq, n, counter):
    if not seq:
        return []
    k = (counter * n) % len(seq) if len(seq) > n else 0
    return (seq[k:] + seq[:k])[:n]


def pick(kind="short", base=None, topic="", n_evergreen=3, n_trending=4, counter=None, data=None, use_llm=True):
    """kind: 'short' or a long-form language ('te', 'hi', 'en'). base: the video's own evergreen hashtags (string or
    list, first one is kept in place, e.g. #shorts). Returns a de-duplicated list of hashtags."""
    data = data or load()
    counter = upload_counter() if counter is None else counter
    if isinstance(base, str):
        base = base.split()
    base = [t for t in (_norm(x) for x in (base or [])) if t]
    pool = list(dict.fromkeys(base + [_norm(t) for t in (data.get("evergreen") or EVERGREEN).get(kind, EVERGREEN.get(
        kind, EVERGREEN["short"]))]))
    pool = [t for t in pool if t]
    head = pool[:1]   # #shorts / #moralstory always stays first
    ever = head + _rotate([t for t in pool if t not in head], max(0, n_evergreen - len(head)), counter)
    # trending: drop ones already in the evergreen pool; niche-relevant first, then the rest of the top by score
    cands = [c for c in (data.get("trending") or []) if c.get("tag") and c["tag"] not in pool]
    cands = sorted(cands, key=lambda c: (not c.get("niche"), -c.get("score", 0)))[:20]
    preferred = _llm_rank(cands, topic, kind) if use_llm else []
    # relevant = LLM picks + niche-word tags; a non-niche trending tag (a film, a song) only fills empty slots
    relevant = list(dict.fromkeys(preferred + [c["tag"] for c in cands if c.get("niche")]))
    others = [c["tag"] for c in cands if c["tag"] not in relevant]
    top = relevant[:max(n_trending * 3, len(preferred))]   # rotate inside the best few so quality stays high
    if len(top) >= n_trending:
        trend = _rotate(top, n_trending, counter)
    else:
        trend = top + _rotate(others, n_trending - len(top), counter)
    if len(trend) < n_trending:   # no / stale trending data: fill the gap with more evergreen tags
        rest = [t for t in pool if t not in ever]
        ever += _rotate(rest, n_trending - len(trend), counter)
    return list(dict.fromkeys(ever + trend))


def hashtag_line(kind="short", base=None, topic="", **kw):
    try:
        tags = pick(kind, base, topic, **kw)
    except Exception as e:   # tagging must never break an upload
        print("trending: pick failed:", str(e)[:160], flush=True)
        tags = (base.split() if isinstance(base, str) else list(base or [])) or EVERGREEN.get(kind, [])[:4]
    line = " ".join(tags)
    print(f"hashtags ({kind}): {line}", flush=True)
    return line


if __name__ == "__main__":
    a = sys.argv[1:] or ["show"]
    if a[0] == "refresh":
        out = a[a.index("--out") + 1] if "--out" in a else DATA
        cur = _read(out)
        if "--if-stale" in a and cur and age_hours(cur) < MAX_AGE_H - 1:
            print(f"trending: {out} is {age_hours(cur):.1f} h old, still fresh")
        else:
            refresh(out)
    elif a[0] == "pick":
        print(hashtag_line(a[1] if len(a) > 1 else "short", a[2] if len(a) > 2 else None, a[3] if len(a) > 3 else ""))
    else:
        d = load(allow_fetch=False)
        print(f"fetched {d.get('fetched_at') or 'never'}: " + " ".join(x["tag"] for x in d.get("trending", [])[:25]))
