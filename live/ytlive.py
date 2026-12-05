"""YouTube side of Bounce Bhai Live: OAuth, the RTMP stream key, the broadcast, and live-chat votes.

Quota (default 10,000 units/day, shared with stats/comments; videos.insert has its own bucket now):
  * chat is read with liveChatMessages.streamList (gRPC, one long-lived connection = 5 units) instead of
    polling list() every few seconds (5 units per poll would burn the whole day in ~3 hours);
  * the REST list() fallback is rate-capped by LIVE_CHAT_BUDGET (units/day);
  * broadcast checks cost 1 unit and run every few minutes.
"""
import datetime as dt
import json
import os
import re
import sys
import threading
import time

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, HERE)

STATE = os.path.join(HERE, "state")


def log(*a):
    print(time.strftime("%H:%M:%S"), "[yt]", *a, flush=True)


def client():
    from yt_client import youtube   # same auth rules as the Shorts uploader (refresh token / encrypted token)
    return youtube(check_channel=bool(os.environ.get("YT_CHANNEL_ID")))


def access_token(yt):
    from google.auth.transport.requests import Request
    creds = yt._http.credentials
    if not creds.valid:
        creds.refresh(Request())
    return creds.token


def _state(name, default=None):
    try:
        return json.load(open(os.path.join(STATE, name), encoding="utf-8"))
    except Exception:
        return default


def _save_state(name, data):
    os.makedirs(STATE, exist_ok=True)
    tmp = os.path.join(STATE, name + ".tmp")
    json.dump(data, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    os.replace(tmp, os.path.join(STATE, name))


# ---------------------------------------------------------------- stream key + broadcast
def ensure_stream(yt):
    """Reuse (or create once) a reusable RTMP ingest stream and return (stream_id, rtmp_url_with_key)."""
    st = _state("stream.json", {})
    if st.get("id"):
        r = yt.liveStreams().list(part="id,cdn", id=st["id"]).execute().get("items", [])
        if r:
            ing = r[0]["cdn"]["ingestionInfo"]
            return st["id"], f'{ing["ingestionAddress"]}/{ing["streamName"]}'
    body = {"snippet": {"title": "Bounce Bhai 24/7 (auto)"},
            "cdn": {"ingestionType": "rtmp", "resolution": "variable", "frameRate": "variable"},
            "contentDetails": {"isReusable": True}}
    s = yt.liveStreams().insert(part="snippet,cdn,contentDetails", body=body).execute()
    _save_state("stream.json", {"id": s["id"]})
    ing = s["cdn"]["ingestionInfo"]
    log("created ingest stream", s["id"])
    return s["id"], f'{ing["ingestionAddress"]}/{ing["streamName"]}'


def active_broadcast(yt):
    items = yt.liveBroadcasts().list(part="id,snippet,status", broadcastStatus="active",
                                     broadcastType="all", maxResults=5).execute().get("items", [])
    return items[0] if items else None


def reuse_upcoming(yt, stream_id):
    """An earlier run may have left our broadcast sitting in 'Upcoming' (e.g. it was cancelled before video
    flowed). Rebind that one to today's stream instead of piling up empty Upcoming posts on the channel."""
    items = yt.liveBroadcasts().list(part="id,snippet,status,contentDetails", broadcastStatus="upcoming",
                                     broadcastType="all", maxResults=20).execute().get("items", [])
    mine = [b for b in items if "Ball Race LIVE" in b["snippet"].get("title", "")]
    if not mine:
        return None
    b = mine[0]
    if b.get("contentDetails", {}).get("boundStreamId") != stream_id:
        yt.liveBroadcasts().bind(part="id,contentDetails", id=b["id"], streamId=stream_id).execute()
        log("reusing upcoming broadcast", b["id"])
    for extra in mine[1:]:
        try:
            yt.liveBroadcasts().delete(id=extra["id"]).execute()
            log("deleted stale upcoming broadcast", extra["id"])
        except Exception as e:
            log("could not delete", extra["id"], str(e)[:120])
    return b


def stream_health(yt, stream_id):
    items = yt.liveStreams().list(part="id,status", id=stream_id).execute().get("items", [])
    if not items:
        return None, None
    st = items[0]["status"]
    return st.get("streamStatus"), (st.get("healthStatus") or {}).get("status")


def go_live(yt, broadcast_id):
    """Flip the broadcast to LIVE ourselves (auto-start sometimes never fires)."""
    yt.liveBroadcasts().transition(broadcastStatus="live", id=broadcast_id, part="id,status").execute()
    log("transitioned", broadcast_id, "to live")


def broadcast_status(yt, broadcast_id):
    """lifeCycleStatus of one broadcast ('live', 'testing', 'complete', 'revoked', ...) or None if it is gone."""
    items = yt.liveBroadcasts().list(part="id,status", id=broadcast_id).execute().get("items", [])
    return items[0]["status"].get("lifeCycleStatus") if items else None


def upcoming_bound(yt, stream_id):
    items = yt.liveBroadcasts().list(part="id,snippet,status,contentDetails", broadcastStatus="upcoming",
                                     broadcastType="all", maxResults=20).execute().get("items", [])
    for b in items:
        if b.get("contentDetails", {}).get("boundStreamId") == stream_id:
            return b
    return None


def create_broadcast(yt, stream_id):
    title = os.environ.get("LIVE_TITLE", "🔴 Ball Race LIVE | Comment RED, BLUE ya GREEN? 🏁 #shorts #live")
    desc = os.environ.get("LIVE_DESC", (
        "Non-stop physics ball races, 24/7. Comment RED, BLUE or GREEN before each race to guess the winner. "
        "Right guesses get points on the live leaderboard!\n"
        "Physics simulation made with code. Real physics, no AI.\n"
        "🔔 Subscribe 👉 https://www.youtube.com/@bouncebhaiofficial?sub_confirmation=1\n"
        "#live #ballrace #shorts #physics"))
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    body = {"snippet": {"title": title[:100], "description": desc[:4900], "scheduledStartTime": now},
            "status": {"privacyStatus": os.environ.get("LIVE_PRIVACY", "public"), "selfDeclaredMadeForKids": False},
            "contentDetails": {"enableAutoStart": True, "enableAutoStop": False, "enableDvr": True,
                               "latencyPreference": os.environ.get("LIVE_LATENCY", "low"),
                               "monitorStream": {"enableMonitorStream": False}}}
    b = yt.liveBroadcasts().insert(part="snippet,status,contentDetails", body=body).execute()
    yt.liveBroadcasts().bind(part="id,contentDetails", id=b["id"], streamId=stream_id).execute()
    log("created broadcast", b["id"], "https://youtu.be/" + b["id"])
    return b


# ---------------------------------------------------------------- votes
COLOURS = ("RED", "BLUE", "GREEN")
_WORDS = {
    "RED": ["red", "redd", "lal", "laal", "laal", "erupu", "erra", "yerra", "r", "1", "🔴", "❤", "♥", "लाल", "ఎరుపు", "ఎర్ర"],
    "BLUE": ["blue", "blu", "neela", "nila", "neeli", "neelam", "b", "2", "🔵", "💙", "नीला", "नीली", "నీలం", "నీలి"],
    "GREEN": ["green", "grn", "hara", "hari", "pacha", "pachha", "g", "3", "🟢", "💚", "हरा", "हरी", "ఆకుపచ్చ", "పచ్చ"],
}
_TOK = re.compile(r"[a-z]+|\d|[^\sa-z\d]", re.I)


def parse_vote(text):
    """First colour named in a chat message ("red!!", "BLUE jeetega", "🔴", "laal", "2"), else None.
    A bare letter/number only counts when it is the whole message."""
    t = (text or "").strip().lower()
    if not t:
        return None
    for emo in ("🔴", "🔵", "🟢", "❤", "💙", "💚"):
        if emo in t:
            return next(c for c, w in _WORDS.items() if emo in w)
    toks = _TOK.findall(t)
    for tok in toks:
        for c, words in _WORDS.items():
            if len(tok) == 1 and len(toks) > 1:
                continue
            if tok in words:
                return c
    for c, words in _WORDS.items():          # Devanagari / Telugu words (not split by the ASCII tokeniser)
        if any(len(w) > 2 and w in t for w in words if not w.isascii()):
            return c
    return None


class Chat(threading.Thread):
    """Finds the live chat of the running broadcast and hands every text message to on_message(uid, name, text)."""

    def __init__(self, yt, on_message, stream_id=None, on_owner=None):
        super().__init__(daemon=True)
        self.yt, self.on_message, self.stream_id = yt, on_message, stream_id
        self.on_owner = on_owner      # on_owner(text): messages from the channel owner (e.g. "!stop")
        self.chat_id = None
        self.video_id = None
        self.ok = False
        self.budget = int(os.environ.get("LIVE_CHAT_BUDGET", "6000"))   # units/day for REST fallback

    def _find_chat(self):
        b = active_broadcast(self.yt)
        if b:
            self.video_id = b["id"]
            return b["snippet"].get("liveChatId")
        return None

    def run(self):
        while True:
            try:
                self.chat_id = self._find_chat()
                if not self.chat_id:
                    self.ok = False
                    time.sleep(60)
                    continue
                log("reading live chat of https://youtu.be/" + str(self.video_id))
                self.ok = True
                try:
                    self._stream_grpc()
                except ImportError:
                    log("grpc not installed: using REST polling (costs more quota)")
                    self._poll_rest()
            except Exception as e:  # never let chat kill the stream
                self.ok = False
                log("chat error:", type(e).__name__, str(e)[:200])
                time.sleep(20)

    def _emit(self, uid, name, text, owner=False):
        try:
            if owner and self.on_owner and (text or "").strip().startswith("!"):
                self.on_owner(text.strip())
                return
            self.on_message(uid or name, name or "viewer", text or "")
        except Exception as e:
            log("vote handler error:", e)

    def _stream_grpc(self):
        import grpc
        sys.path.insert(0, os.path.join(HERE, "gen"))
        import stream_list_pb2 as pb
        import stream_list_pb2_grpc as pbg
        token, page = None, None
        with grpc.secure_channel("dns:///youtube.googleapis.com:443", grpc.ssl_channel_credentials()) as ch:
            stub = pbg.V3DataLiveChatMessageServiceStub(ch)
            first = True
            while True:
                token = access_token(self.yt)
                req = pb.LiveChatMessageListRequest(part=["snippet", "authorDetails"], live_chat_id=self.chat_id,
                                                    max_results=200, page_token=page)
                for resp in stub.StreamList(req, metadata=(("authorization", "Bearer " + token),)):
                    if resp.offline_at:
                        log("chat went offline")
                        return
                    if not first:           # skip the history burst on connect
                        for m in resp.items:
                            if m.snippet.type == 1:
                                self._emit(m.author_details.channel_id, m.author_details.display_name,
                                           m.snippet.text_message_details.message_text or m.snippet.display_message,
                                           owner=m.author_details.is_chat_owner)
                    first = False
                    page = resp.next_page_token or page
                time.sleep(2)               # server closed the stream (token expiry etc.): resume from page

    def _poll_rest(self):
        page, first = None, True
        min_gap = max(2.0, 86400 * 5 / max(1, self.budget))
        while True:
            r = self.yt.liveChatMessages().list(liveChatId=self.chat_id, part="snippet,authorDetails",
                                                maxResults=200, pageToken=page).execute()
            if not first:
                for m in r.get("items", []):
                    sn, au = m.get("snippet", {}), m.get("authorDetails", {})
                    if sn.get("type") == "textMessageEvent":
                        self._emit(au.get("channelId"), au.get("displayName"),
                                   (sn.get("textMessageDetails") or {}).get("messageText") or sn.get("displayMessage"),
                                   owner=bool(au.get("isChatOwner")))
            first = False
            page = r.get("nextPageToken")
            if r.get("offlineAt"):
                return
            time.sleep(max(min_gap, r.get("pollingIntervalMillis", 5000) / 1000))
