"""Upload the finished Short to YouTube (Data API v3) with Hindi/English/Telugu
subtitles and translated titles/descriptions, then post a comment.

usage: python scripts/upload.py out/story.json
env: YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN  (see README)

Exits 0 without uploading if required secrets are missing.
Validates YT_CHANNEL_ID (if set) to avoid posting to the wrong channel.
"""
import sys as _sys, traceback as _tb


def _gh_error(t, e, tb):
    _tb.print_exception(t, e, tb)
    msg = (type(e).__name__ + ": " + str(e)).replace("\n", " ")[:900]
    print("::error title=upload::" + msg, flush=True)


_sys.excepthook = _gh_error

import json
import os
import subprocess
import sys

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

# A Bounce Bhai token made with the phone-friendly "YouTube sign-in" workflow wins over the repo secret.
_enc = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "secrets", "yt_token.enc")
if os.path.exists(_enc) and os.environ.get("MY_VOICE_KEY"):
    _r = subprocess.run(
        ["openssl", "enc", "-d", "-aes-256-cbc", "-pbkdf2", "-in", _enc, "-pass", "env:MY_VOICE_KEY"],
        capture_output=True,
    )
    if _r.returncode == 0 and _r.stdout.strip():
        os.environ["YT_REFRESH_TOKEN"] = _r.stdout.decode().strip()
        print("YouTube: using secrets/yt_token.enc")

need = ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN")
if not all(os.environ.get(k) for k in need):
    print("YouTube secrets not set: skipping upload (video kept as a workflow artifact).")
    sys.exit(0)

with open(sys.argv[1], encoding="utf-8") as f:
    c = json.load(f)
final = c["out"].replace(".mp4", "_final.mp4")

creds = Credentials(
    None,
    refresh_token=os.environ["YT_REFRESH_TOKEN"],
    token_uri="https://oauth2.googleapis.com/token",
    client_id=os.environ["YT_CLIENT_ID"],
    client_secret=os.environ["YT_CLIENT_SECRET"],
    scopes=["https://www.googleapis.com/auth/youtube.force-ssl"],
)
yt = build("youtube", "v3", credentials=creds, cache_discovery=False)

# Check accessible channels for this credential
try:
    ch_resp = yt.channels().list(part="id,snippet", mine=True).execute()
    channels = [(ch["id"], ch["snippet"].get("title", "")) for ch in ch_resp.get("items", [])]
    print("YouTube API: accessible channels:")
    for cid, title in channels:
        print("  ", cid, "-", title)
except Exception as e:
    print("Warning: couldn't list channels for this credential:", e)
    channels = []

# If a target channel ID is provided, validate that the credentials have access to it.
expected = os.environ.get("YT_CHANNEL_ID")
if expected:
    if not any(cid == expected for cid, _ in channels):
        print("ERROR: The provided credentials do not appear to have access to the expected channel ID:", expected)
        print("Accessible channels (if any):")
        for cid, title in channels:
            print(" ", cid, "-", title)
        print("How to fix: re-run scripts/get_refresh_token.py locally and choose the correct channel/brand account, then update YT_REFRESH_TOKEN.")
        sys.exit(2)

FOOT = {"hi_roman": "2D cartoon animation, code se banaya. No AI visuals.",
        "hi": "कोड से बना 2D कार्टून एनिमेशन। कोई AI विज़ुअल नहीं।",
        "en": "2D cartoon animation made with code. No AI visuals.",
        "te": "కోడ్‌తో తయారైన 2D కార్టూన్ యానిమేషన్. AI విజువల్స్ లేవు."}
if c.get("format") in ("sim", "race", "multiply"):
    FOOT = {"hi_roman": "Physics simulation, code se banaya. Asli physics, koi AI nahi.",
            "hi": "कोड से बना फिज़िक्स सिमुलेशन। असली फिज़िक्स, कोई AI नहीं।",
            "en": "Physics simulation made with code. Real physics, no AI.",
            "te": "కోడ్‌తో తయారైన ఫిజిక్స్ సిమ్యులేషన్. నిజమైన ఫిజిక్స్, AI లేదు."}
if c.get("format") == "elim":
    FOOT = {"hi_roman": "3D physics race, code se banaya (Godot engine). Koi AI nahi.",
            "hi": "कोड से बनी 3D फिज़िक्स रेस (Godot इंजन)। कोई AI नहीं।",
            "en": "3D physics race made with code (Godot engine). No AI.",
            "te": "కోడ్‌తో తయారైన 3D ఫిజిక్స్ రేస్ (Godot ఇంజిన్). AI లేదు."}
if c.get("format") == "promo":
    FOOT = {"hi_roman": "Bhai Drive: Bounce Bhai ka apna FREE car parking game. Android + browser, offline, no ads.",
            "hi": "भाई ड्राइव: बाउंस भाई का अपना फ्री कार पार्किंग गेम। एंड्रॉइड + ब्राउज़र, ऑफलाइन, कोई ऐड नहीं।",
            "en": "Bhai Drive: Bounce Bhai's own FREE car parking game. Android + browser, offline, no ads.",
            "te": "భాయ్ డ్రైవ్: బౌన్స్ భాయ్ సొంత ఫ్రీ కార్ పార్కింగ్ గేమ్. ఆండ్రాయిడ్ + బ్రౌజర్, ఆఫ్‌లైన్, యాడ్స్ లేవు."}
GAME_URL = os.environ.get("BB_GAME_URL", "https://sniff-yt.github.io/Bounce-Bhai-Shorts/game/")
FOOT = {k: f"{v}\n🎮 Bhai Drive FREE game: {GAME_URL}" for k, v in FOOT.items()}
_base_tags = c.get("hashtags") or f"#shorts #animation #story {c.get('genre_tag', '#facts')}"
try:   # daily viral mix: 3 evergreen (#shorts first) + 4 trending-in-India tags, rotated per upload
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import trending_tags as _TT
    tags_line = _TT.hashtag_line("short", _base_tags, c.get("topic") or (c.get("yt_title") or {}).get("en", "") or
                                 c.get("title", ""), n_evergreen=3, n_trending=4)
except Exception as _e:   # tagging never blocks an upload
    print("trending tags unavailable:", _e)
    tags_line = _base_tags
_trend_words = [t.lstrip("#") for t in tags_line.split() if t.lower() not in _base_tags.lower()]
SUB = {"hi_roman": "🔔 Subscribe karo: roz naye physics races & challenges 👉 https://www.youtube.com/@bouncebhaiofficial?sub_confirmation=1",
       "hi": "🔔 सब्सक्राइब करो: रोज़ नई फिज़िक्स रेस और चैलेंज 👉 https://www.youtube.com/@bouncebhaiofficial?sub_confirmation=1",
       "en": "🔔 Subscribe for a new physics race & challenge every day 👉 https://www.youtube.com/@bouncebhaiofficial?sub_confirmation=1",
       "te": "🔔 సబ్‌స్క్రైబ్ చేయండి: రోజూ కొత్త ఫిజిక్స్ రేస్ & ఛాలెంజ్ 👉 https://www.youtube.com/@bouncebhaiofficial?sub_confirmation=1"}


def _q(k):
    text = c["question"][k]
    return text if text.rstrip().endswith("👇") else f"{text} 👇"


def _dh(k):
    return ((c.get("desc_hook") or {}).get(k) or "").strip()


LIVE_URL = os.environ.get("BB_LIVE_URL", "https://www.youtube.com/@bouncebhaiofficial/live")
LIVE = {"hi_roman": f"🔴 24/7 LIVE race: chat mein winner guess karo 👉 {LIVE_URL}",
        "hi": f"🔴 24/7 लाइव रेस: चैट में विनर गेस करो 👉 {LIVE_URL}",
        "en": f"🔴 24/7 LIVE race: guess the winner in chat 👉 {LIVE_URL}",
        "te": f"🔴 24/7 లైవ్ రేస్: చాట్‌లో విజేతను ఊహించండి 👉 {LIVE_URL}"}
SHOW_LIVE = c.get("format") in ("sim", "race", "multiply", "elim") and os.environ.get("BB_LIVE_PROMO", "1") != "0"


def desc(k):
    hook = f"{_dh(k)}\n" if _dh(k) else ""
    live = f"{LIVE[k]}\n" if SHOW_LIVE else ""
    return hook + f"{_q(k)}\n{live}{SUB[k]}\n{FOOT[k]}\n{tags_line}"


yt_t = c["yt_title"]

body = {
    "snippet": {
        "title": yt_t["hi_roman"][:95],
        "description": desc("hi_roman"),
        "tags": list(dict.fromkeys(c.get("tags", [])[:12] + _trend_words))[:16],
        "categoryId": "24",
        "defaultLanguage": "hi",
        "defaultAudioLanguage": "hi",
    },
    "status": {
        "privacyStatus": os.environ.get("YT_PRIVACY", "public"),
        "selfDeclaredMadeForKids": False,
        "containsSyntheticMedia": False,  # own-voice clone is exempt from AI disclosure
    },
    "localizations": {
        "en": {"title": yt_t["en"][:95], "description": desc("en")},
        "te": {"title": yt_t["te"][:95], "description": desc("te")},
    },
}
try:  # studio desktop (dashboard live view): show what is being posted
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import live as _live
    _live.update(upload={
        "title": body["snippet"]["title"],
        "description": body["snippet"]["description"],
        "tags": body["snippet"].get("tags", []),
        "privacy": body["status"].get("privacyStatus", ""),
        "pct": 0,
    })
except Exception:
    _live = None

req = yt.videos().insert(
    part="snippet,status,localizations",
    body=body,
    media_body=MediaFileUpload(final, mimetype="video/mp4", resumable=True, chunksize=1024 * 1024),
)
resp = None
while resp is None:
    try:
        _st, resp = req.next_chunk()
    except Exception as _e:
        if "uploadLimitExceeded" in str(_e):
            print("::warning title=upload::YouTube's daily upload limit for this channel is reached; "
                  "video kept as a workflow artifact, next run will post.", flush=True)
            c["upload_skipped"] = "uploadLimitExceeded"
            with open(sys.argv[1], "w", encoding="utf-8") as f:
                json.dump(c, f, ensure_ascii=False, indent=1)
            sys.exit(0)
        raise
    if _live and _st is not None:
        try:
            u = _live._load().get("upload") or {}
            u["pct"] = round(_st.progress() * 100)
            _live.update(upload=u)
        except Exception:
            pass

if _live:
    try:
        u = _live._load().get("upload") or {}
        u["pct"] = 100
        u["id"] = resp.get("id")
        _live.update(upload=u)
    except Exception:
        pass

# Optionally post a comment (if credentials allow)
try:
    comment = c.get("comment") or c.get("question", {}).get("hi_roman", "")
    if comment:
        yt.commentThreads().insert(part="snippet", body={
            "snippet": {"videoId": resp["id"], "topLevelComment": {"snippet": {"textOriginal": comment}}}
        }).execute()
except Exception as e:
    print("Could not post comment:", e)

print("Uploaded video id:", resp.get("id"))
c["video_id"] = resp.get("id")
with open(sys.argv[1], "w", encoding="utf-8") as f:
    json.dump(c, f, ensure_ascii=False, indent=1)
print("Done.")
