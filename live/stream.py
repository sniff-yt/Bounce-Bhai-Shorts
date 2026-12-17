#!/usr/bin/env python3
"""Bounce Bhai Live: a 24/7 vertical YouTube live stream of ball races where chat guesses the winner.

    python live/stream.py            # runs forever (install.sh sets it up as a service that restarts itself)
    python live/stream.py --test     # no YouTube: writes 2 cycles to live/state/test.mp4 with fake chat votes

Loop, per race:  VOTE card (LIVE_VOTE_S, live tallies)  ->  RACE clip (tally bar, votes lock LIVE_LOCK_S in)
                 ->  RESULT card (winner, who guessed right, +1 point each, leaderboard persists).
A background worker keeps rendering fresh races with engine/sim_race.py into live/library/. If a new race is
not ready in time, an older one is replayed (never the last LIVE_NO_REPEAT played), so the stream never stops.
Frames + audio are encoded in-process (PyAV) straight to RTMP; if the connection drops, the process exits and the service restarts it.
"""
import glob
import json
import os
import queue
import random
import signal
import subprocess
import sys
import threading
import time

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, HERE)


def load_env(path=os.path.join(HERE, ".env")):
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


load_env()
import overlay as OV  # noqa: E402
from ytlive import COLOURS, parse_vote  # noqa: E402

W, H = 1080, 1920
FPS = int(os.environ.get("LIVE_FPS", "30"))
SR = 44100
SPF = SR // FPS                                   # audio samples per video frame (1470 @ 30 fps)
VOTE_S = float(os.environ.get("LIVE_VOTE_S", "15"))
LOCK_S = float(os.environ.get("LIVE_LOCK_S", "6"))    # votes still count this long into the race (stream delay)
RESULT_S = float(os.environ.get("LIVE_RESULT_S", "6"))
LIB = os.environ.get("LIVE_LIBRARY") or os.path.join(HERE, "library")
STATE = os.path.join(HERE, "state")
LIB_MAX = int(os.environ.get("LIVE_LIBRARY_MAX", "40"))
ELIM_SHARE = float(os.environ.get("LIVE_ELIM_SHARE", "0.3"))   # share of library races rendered as 3D Godot elimination races
MIN_READY = int(os.environ.get("LIVE_MIN_READY", "5"))   # races rendered before we go live
NO_REPEAT = int(os.environ.get("LIVE_NO_REPEAT", "8"))
STOP = threading.Event()


def log(*a):
    print(time.strftime("%H:%M:%S"), "[live]", *a, flush=True)


# ------------------------------------------------------------------ race factory
class Factory(threading.Thread):
    """Keeps a library of rendered races. Runs sim_race.py niced so the encoder always wins the CPU."""

    def __init__(self):
        super().__init__(daemon=True)
        os.makedirs(LIB, exist_ok=True)
        self.fresh = queue.Queue()
        for p in sorted(glob.glob(os.path.join(LIB, "race_*.mp4")))[-3:]:
            if os.path.exists(p + ".json"):
                self.fresh.put(p)

    def library(self):
        return [p for p in sorted(glob.glob(os.path.join(LIB, "race_*.mp4"))) if os.path.exists(p + ".json")]

    def _prune(self):
        lib = self.library()
        for p in lib[:-LIB_MAX]:
            for f in (p, p + ".json"):
                try:
                    os.remove(f)
                except OSError:
                    pass

    def render_one(self):
        name = time.strftime("race_%Y%m%d_%H%M%S")
        out = os.path.join(LIB, name + ".mp4")
        if random.random() < ELIM_SHARE:      # 3D Godot elimination race (3 balls: votes stay RED / BLUE / GREEN)
            p = self._render_elim(out, name)
            if p:
                return p
        cfg = {"out": out, "seed": random.randint(1, 10 ** 7), "tries": int(os.environ.get("LIVE_TRIES", "80")),
               "budget": int(os.environ.get("LIVE_SEARCH_S", "40")), "min_search": 15,
               "hook": "KAUN JEETEGA?", "hook_sub": "Comment your colour!", "cta": "Next race: comment karo!",
               "intense": random.random() < 0.3, "jelly": random.random() < 0.15,
               "preset": os.environ.get("LIVE_CLIP_PRESET", "veryfast"), "crf": 18}
        cpath = out + ".cfg.json"
        json.dump(cfg, open(cpath, "w"))
        t = time.time()
        r = subprocess.run(["nice", "-n", "15", sys.executable, os.path.join(ROOT, "engine", "sim_race.py"), cpath],
                           cwd=ROOT, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        os.remove(cpath)
        if r.returncode != 0 or not os.path.exists(out + ".json"):
            log("race render failed:", (r.stderr or r.stdout)[-400:])
            return None
        log(f"new race {name} in {time.time() - t:.0f}s")
        return out

    def _render_elim(self, out, name):
        """Elimination race (engine/elim_race.py, Godot 4 on software GL). None on any failure -> classic race."""
        cfg = {"out": out, "seed": random.randint(1, 10 ** 7), "n_balls": 3, "names": list(COLOURS),
               "hook": "KAUN BAHAR HOGA?", "hook_sub": "Last ball har lap OUT!", "cta": "Next race: comment karo!",
               "preset": os.environ.get("LIVE_CLIP_PRESET", "veryfast"), "crf": 18,
               "s3d": float(os.environ.get("LIVE_ELIM_S3D", "0.5")), "render_timeout": 1500}
        cpath = out + ".cfg.json"
        json.dump(cfg, open(cpath, "w"))
        t = time.time()
        try:
            r = subprocess.run(["nice", "-n", "15", sys.executable, os.path.join(ROOT, "engine", "elim_race.py"), cpath],
                               cwd=ROOT, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=1800)
            ok = r.returncode == 0 and os.path.exists(out + ".json")
            err = (r.stderr or r.stdout)[-400:]
        except Exception as e:
            ok, err = False, str(e)
        finally:
            if os.path.exists(cpath):
                os.remove(cpath)
        if not ok:
            log("elim render failed (falling back to classic race):", err)
            for f in (out, out + ".json"):
                if os.path.exists(f):
                    os.remove(f)
            return None
        log(f"new elimination race {name} in {time.time() - t:.0f}s")
        return out

    def run(self):
        while not STOP.is_set():
            if self.fresh.qsize() >= 3 and len(self.library()) >= MIN_READY:
                time.sleep(5)
                continue
            p = self.render_one()
            if p:
                self.fresh.put(p)
                self._prune()
            else:
                time.sleep(10)


# ------------------------------------------------------------------ game state
class Game:
    def __init__(self):
        os.makedirs(STATE, exist_ok=True)
        self.lock = threading.Lock()
        self.votes = {}            # uid -> (name, colour)
        self.open = True
        try:
            self.points = json.load(open(os.path.join(STATE, "leaderboard.json"), encoding="utf-8"))
        except Exception:
            self.points = {}       # uid -> [name, pts]
        self.last = ""

    def on_message(self, uid, name, text):
        c = parse_vote(text)
        if not c:
            return
        with self.lock:
            if self.open:
                self.votes[uid] = (name, c)    # last vote before the lock counts

    def tally(self):
        with self.lock:
            t = {c: 0 for c in COLOURS}
            for _, c in self.votes.values():
                t[c] += 1
            return t

    def board(self, n=5):
        top = sorted(self.points.values(), key=lambda x: -x[1])[:n]
        return [(a, b) for a, b in top]

    def settle(self, winners):
        with self.lock:
            right = [(uid, nm) for uid, (nm, c) in self.votes.items() if c in winners]
            for uid, nm in right:
                cur = self.points.get(uid, [nm, 0])
                self.points[uid] = [nm, cur[1] + 1]
            votes = dict(self.votes)
            self.votes = {}
        tmp = os.path.join(STATE, "leaderboard.json.tmp")
        json.dump(self.points, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
        os.replace(tmp, os.path.join(STATE, "leaderboard.json"))
        w = " & ".join(winners)
        self.last = f"Last race: {w} won · {len(right)}/{len(votes)} guessed right" if votes else f"Last race: {w} won"
        return [nm for _, nm in right], len(right), votes


# ------------------------------------------------------------------ media helpers
def decode_video(path):
    p = subprocess.Popen(["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-vf", f"fps={FPS},scale={W}:{H}",
                          "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)
    n = W * H * 3
    try:
        while True:
            b = p.stdout.read(n)
            if len(b) < n:
                break
            yield np.frombuffer(b, np.uint8).reshape(H, W, 3)
    finally:
        p.stdout.close()
        p.wait()


def decode_audio(path):
    r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-f", "s16le", "-ac", "2", "-ar", str(SR), "-"],
                       capture_output=True)
    return np.frombuffer(r.stdout, np.int16).reshape(-1, 2) if r.stdout else np.zeros((0, 2), np.int16)


def first_frame(path):
    r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-frames:v", "1", "-vf", f"scale={W}:{H}",
                        "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True)
    if len(r.stdout) >= W * H * 3:
        return Image.fromarray(np.frombuffer(r.stdout[:W * H * 3], np.uint8).reshape(H, W, 3))
    return Image.new("RGB", (W, H), (10, 10, 20))


def tick_audio(seconds, beep_every=1.0, start_pitch=660):
    n = int(seconds * SR)
    a = np.zeros(n, np.float32)
    bed = 0.025 * np.sin(2 * np.pi * 110 * np.arange(n) / SR) * (0.6 + 0.4 * np.sin(2 * np.pi * 0.25 * np.arange(n) / SR))
    a += bed
    k = 0.0
    while k < seconds:
        i = int(k * SR)
        m = min(n - i, int(0.08 * SR))
        left = seconds - k
        f = 990 if left <= 3.01 else start_pitch
        env = np.exp(-np.arange(m) / (0.02 * SR))
        a[i:i + m] += 0.22 * np.sin(2 * np.pi * f * np.arange(m) / SR) * env
        k += beep_every
    st = (np.clip(a, -1, 1) * 32767).astype(np.int16)
    return np.stack([st, st], 1)


def chime(seconds):
    n = int(seconds * SR)
    t = np.arange(n) / SR
    a = np.zeros(n, np.float32)
    for j, f in enumerate((523, 659, 784, 1047)):
        s = int(j * 0.12 * SR)
        a[s:] += 0.18 * np.sin(2 * np.pi * f * t[: n - s]) * np.exp(-t[: n - s] / 0.5)
    st = (np.clip(a, -1, 1) * 32767).astype(np.int16)
    return np.stack([st, st], 1)


# ------------------------------------------------------------------ output
class Output:
    """In-process encoder (PyAV = FFmpeg's libraries): H.264 + AAC muxed straight to RTMP/FLV.
    No ffmpeg subprocess and no pipes, so there is nothing to deadlock or desync. One writer thread
    drains a 2-second queue and paces it to the wall clock."""

    def __init__(self, target, test=False):
        import av
        os.makedirs(STATE, exist_ok=True)
        kbps = int(os.environ.get("LIVE_KBPS", "6800"))
        out_h = int(os.environ.get("LIVE_HEIGHT", "1920"))
        out_w = int(round(W * out_h / H / 2)) * 2
        opts = {"rtmp_live": "live"} if not test else {}
        self.c = av.open(target, mode="w", format=None if test else "flv", options=opts)
        v = self.c.add_stream("libx264", rate=FPS)
        v.width, v.height, v.pix_fmt = out_w, out_h, "yuv420p"
        v.bit_rate = kbps * 1000
        v.codec_context.gop_size = FPS * 2
        v.options = {"preset": os.environ.get("LIVE_PRESET", "veryfast"), "tune": "animation",
                     "maxrate": f"{kbps}k", "bufsize": f"{kbps * 2}k", "sc_threshold": "0",
                     "keyint_min": str(FPS * 2), "bf": "2"}
        a = self.c.add_stream("aac", rate=SR)
        a.bit_rate = 160000
        a.layout = "stereo"
        self.v, self.a = v, a
        self.out_size = (out_w, out_h)
        self.q = queue.Queue(maxsize=FPS * 2)
        self.t0 = None
        self.sent = 0
        self.paced = not test
        self.done = threading.Event()
        threading.Thread(target=self._writer, daemon=True).start()

    def _pace(self, i):
        if not self.paced:
            return
        if self.t0 is None:
            self.t0 = time.time() + 0.5
        d = self.t0 + i / FPS - time.time()
        if d > 0:
            time.sleep(d)
        elif d < -3:               # fell far behind (CPU spike): re-anchor instead of bursting
            self.t0 = time.time() - i / FPS

    def _writer(self):
        import av
        i, samples = 0, 0
        try:
            while True:
                item = self.q.get()
                if item is None:
                    break
                frame, audio = item
                vf = av.VideoFrame.from_ndarray(frame, format="rgb24")
                if self.out_size != (W, H):
                    vf = vf.reformat(width=self.out_size[0], height=self.out_size[1])
                vf.pts = i
                af = av.AudioFrame.from_ndarray(np.ascontiguousarray(audio.reshape(1, -1)), format="s16", layout="stereo")
                af.sample_rate = SR
                af.pts = samples
                self._pace(i)
                for pk in self.v.encode(vf):
                    self.c.mux(pk)
                for pk in self.a.encode(af):
                    self.c.mux(pk)
                i += 1
                self.sent = i
                samples += len(audio)
            for st in (self.v, self.a):
                for pk in st.encode(None):
                    self.c.mux(pk)
        except Exception as e:
            log("encoder stopped:", type(e).__name__, str(e)[:200])
        finally:
            try:
                self.c.close()
            except Exception:
                pass
            self.done.set()
            STOP.set()

    def push(self, frame_rgb, audio_chunk):
        if STOP.is_set():
            raise SystemExit("encoder stopped")
        self.q.put((np.ascontiguousarray(frame_rgb, np.uint8), np.ascontiguousarray(audio_chunk, np.int16)))

    def close(self):
        self.q.put(None)
        self.done.wait(120)


def audio_chunks(a, n_frames):
    need = n_frames * SPF
    if len(a) < need:
        a = np.concatenate([a, np.zeros((need - len(a), 2), np.int16)])
    for i in range(n_frames):
        yield a[i * SPF:(i + 1) * SPF]


# ------------------------------------------------------------------ show
class Show:
    def __init__(self, out, game, factory, fake_chat=False):
        self.out, self.game, self.factory, self.fake = out, game, factory, fake_chat
        self.recent = []

    def _hold_frames(self):
        """'Starting soon' card while the very first race renders, so YouTube gets video at once and the
        broadcast flips from Upcoming to LIVE in about a minute instead of waiting for the render."""
        from PIL import ImageDraw
        import overlay
        img = Image.new("RGB", (W, H), (10, 10, 20))
        d = ImageDraw.Draw(img)
        overlay.text(d, (W // 2, H // 2 - 260), "BOUNCE BHAI", 120)
        overlay.text(d, (W // 2, H // 2 - 80), "LIVE BALL RACES", 90)
        y = H // 2 + 120
        for c in overlay.ORDER:
            overlay.text(d, (W // 2, y), c, 110, fill=overlay.COL[c]); y += 140
        overlay.text(d, (W // 2, H - 360), "First race loading...", 64)
        overlay.text(d, (W // 2, H - 260), "Comment your colour!", 64)
        frame = np.asarray(img)
        return frame, tick_audio(1.0, beep_every=2.0)

    def next_clip(self):
        hold = None
        if not self.factory.library() and self.out is not None and not self.fake:
            hold = self._hold_frames()
            log("first race rendering - streaming the 'starting soon' card meanwhile")
        deadline = time.time() + (2 if self.factory.library() else 1800)   # first start waits for the first render
        while time.time() < deadline and not STOP.is_set():
            if hold is not None:                       # keep YouTube fed: 1 s of the holding card per loop
                frame, a = hold
                for ch in audio_chunks(a, FPS):
                    self.out.push(frame, ch)
                try:
                    p = self.factory.fresh.get_nowait()
                except queue.Empty:
                    continue
                if os.path.exists(p) and os.path.exists(p + ".json"):
                    return p
                continue
            try:
                p = self.factory.fresh.get(timeout=1)
                if os.path.exists(p) and os.path.exists(p + ".json"):
                    return p
            except queue.Empty:
                pass
        lib = self.factory.library()
        if not lib:
            raise SystemExit("no races rendered")
        fresh = [p for p in lib if p not in self.recent[-NO_REPEAT:]]
        if fresh:
            return random.choice(fresh)
        # tiny library (start of a run): play the race seen longest ago, never the one that just played
        last_seen = {p: max((i for i, r in enumerate(self.recent) if r == p), default=-1) for p in lib}
        return min(lib, key=lambda p: last_seen[p])

    def _fake_votes(self, k):
        if self.fake and random.random() < 0.25:
            self.game.on_message(f"u{random.randint(1, 60)}", f"Viewer{random.randint(1, 60)}",
                                 random.choice(["red", "BLUE!!", "green jeetega", "🔴", "laal", "2", "hello"]))

    def vote(self, clip, meta):
        bg = first_frame(clip)
        n = int(VOTE_S * FPS)
        aud = tick_audio(VOTE_S)
        cached, key = None, None
        self.game.open = True
        for i, a in zip(range(n), audio_chunks(aud, n)):
            self._fake_votes(i)
            left = VOTE_S - i / FPS
            k = (int(left + 0.999), tuple(self.game.tally().values()))
            if k != key:          # redraw only when the countdown or the votes change
                key = k
                cached = np.asarray(OV.vote_card(bg, self.game.tally(), left, self.game.board(), self.game.last))
            self.out.push(cached, a)

    def race(self, clip, meta):
        aud = decode_audio(clip)
        bar_key, bar = None, None
        lock_at = int(LOCK_S * FPS)
        i = 0
        last = None
        end_i = int((meta.get("race_end_s") or 1e9) * FPS) + FPS // 2
        frames = decode_video(clip)
        n_est = int(meta.get("frames", 0) / max(1, meta.get("fps", 60)) * FPS) + FPS
        chunks = audio_chunks(aud, n_est)
        for f in frames:
            if i == lock_at:
                self.game.open = False
            if i < lock_at:
                self._fake_votes(i)
            t = self.game.tally()
            k = (tuple(t.values()), self.game.open)
            if k != bar_key:
                bar_key = k
                bar = OV.tally_bar(t, not self.game.open)
                bar_np = np.asarray(bar).astype(np.float32)
                alpha = bar_np[..., 3:4] / 255.0
            # hide the bar during the end card (last ~1.4 s) so the winner shot stays clean
            show_bar = i < n_est - FPS * 2.6 and sum(t.values()) > 0
            if show_bar:
                y0 = H - bar.size[1] - 40
                fr = f.copy()
                reg = fr[y0:y0 + bar.size[1]].astype(np.float32)
                fr[y0:y0 + bar.size[1]] = (reg * (1 - alpha) + bar_np[..., :3] * alpha).astype(np.uint8)
                f = fr
            try:
                a = next(chunks)
            except StopIteration:
                a = np.zeros((SPF, 2), np.int16)
            self.out.push(f, a)
            if last is None or i <= end_i:
                last = f              # keep the finish-line moment, not the loop-back frame
            i += 1
        self.game.open = False
        return Image.fromarray(last) if last is not None else first_frame(clip)

    def result(self, last_frame, meta):
        names = meta.get("names") or list(COLOURS)
        winners = [COLOURS[i] if i < 3 else names[i] for i in meta.get("winners", [])] or ["?"]
        right_names, n_right, votes = self.game.settle(winners)
        self.game.open = True          # guesses for the next race are already welcome during the result card
        t = {c: 0 for c in COLOURS}
        for _, c in votes.values():
            t[c] += 1
        card = np.asarray(OV.result_card(last_frame, winners, t, right_names, n_right))
        n = int(RESULT_S * FPS)
        for a in audio_chunks(chime(RESULT_S), n):
            self.out.push(card, a)

    def run(self, cycles=None):
        c = 0
        while not STOP.is_set() and (cycles is None or c < cycles):
            clip = self.next_clip()
            self.recent.append(clip)
            meta = json.load(open(clip + ".json"))
            log("race:", os.path.basename(clip), "winner", meta.get("winners"))
            self.vote(clip, meta)
            last = self.race(clip, meta)
            self.result(last, meta)
            c += 1


def main():
    test = "--test" in sys.argv
    factory = Factory()
    if os.environ.get("LIVE_NO_RENDER") != "1":
        factory.start()
    game = Game()
    if test:
        target = os.path.join(STATE, "test.mp4")
        out = Output(target, test=True)
        Show(out, game, factory, fake_chat=True).run(cycles=int(os.environ.get("LIVE_TEST_CYCLES", "2")))
        out.close()
        log("test video:", target)
        os._exit(0)

    if factory.is_alive() and len(factory.library()) < MIN_READY:     # go live only once enough different races are ready
        log(f"rendering races before going live: {len(factory.library())}/{MIN_READY}")
        while len(factory.library()) < MIN_READY and not STOP.is_set():
            n = len(factory.library())
            time.sleep(10)
            if len(factory.library()) != n:
                log(f"ready: {len(factory.library())}/{MIN_READY}")
    while not factory.fresh.empty():          # library already holds them; start fresh picks from it
        try:
            factory.fresh.get_nowait()
        except queue.Empty:
            break

    import ytlive
    yt = ytlive.client()
    key = os.environ.get("YT_STREAM_KEY", "").strip()
    stream_id = None
    if key:
        target = os.environ.get("YT_RTMP_URL", "rtmp://a.rtmp.youtube.com/live2").rstrip("/") + "/" + key
    else:
        stream_id, target = ytlive.ensure_stream(yt)

    stopped_flag = os.path.join(STATE, "STOPPED")
    if os.path.exists(stopped_flag) and os.environ.get("LIVE_FORCE") != "1":
        log("stream was stopped from YouTube; delete live/state/STOPPED (or set LIVE_FORCE=1) to go live again")
        os._exit(0)

    def stop(why):
        """Clean stop: exit code 0, so the service manager does NOT restart us."""
        log("STOP:", why)
        try:
            os.makedirs(STATE, exist_ok=True)
            open(stopped_flag, "w").write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {why}\n")
        except Exception:
            pass
        STOP.set()
        os._exit(0)

    def owner_command(text):
        if text.lower().split()[0] in ("!stop", "!end", "!band"):
            stop("owner typed " + text.split()[0] + " in live chat")

    max_h = float(os.environ.get("LIVE_MAX_HOURS", "0") or 0)   # 0 = no limit
    t0 = time.time()

    def keep_broadcast():
        """Creates the public broadcast once, reads chat, and watches YouTube: when you press END STREAM in
        YouTube Studio (or the broadcast is deleted), or type !stop in chat, the whole stream shuts down."""
        chat = ytlive.Chat(ytlive.client(), game.on_message, on_owner=owner_command)   # own client: httplib2 not thread-safe
        chat.start()
        ours, st = None, None
        while not STOP.is_set():
            try:
                if max_h and time.time() - t0 > max_h * 3600:
                    STOP.set(); log("STOP: reached LIVE_MAX_HOURS =", max_h); os._exit(0)
                if ours:
                    st = ytlive.broadcast_status(yt, ours)
                    if st in (None, "complete", "revoked"):
                        stop(f"broadcast {ours} is {st or 'deleted'} on YouTube")
                    if st != "live" and stream_id:
                        ss, health = ytlive.stream_health(yt, stream_id)
                        log(f"broadcast {st}, ingest {ss}/{health}, frames sent {out.sent}")
                        if ss == "active" and st in ("ready", "testStarting", "testing", "created"):
                            try:
                                ytlive.go_live(yt, ours)
                            except Exception as e:
                                log("transition failed:", str(e)[:200])
                elif stream_id:
                    b = ytlive.active_broadcast(yt) or ytlive.reuse_upcoming(yt, stream_id) \
                        or ytlive.create_broadcast(yt, stream_id)
                    ours = b["id"]
                    log("watching broadcast", ours, "- end it in YouTube Studio to stop everything")
                else:
                    b = ytlive.active_broadcast(yt)      # own stream key: watch whatever is live once it starts
                    if b:
                        ours = b["id"]
            except Exception as e:
                log("broadcast check failed:", type(e).__name__, str(e)[:200])
            STOP.wait(int(os.environ.get("LIVE_WATCH_S", "60")) if ours and st == "live" else 15)   # liveBroadcasts.list = 1 unit -> ~1.4k units/day

    signal.signal(signal.SIGTERM, lambda *a: (STOP.set(), os._exit(0)))
    out = Output(target)
    threading.Thread(target=keep_broadcast, daemon=True).start()
    log("streaming to YouTube", "(auto stream)" if stream_id else "(your stream key)")
    try:
        Show(out, game, factory).run()
    finally:
        STOP.set()
        os._exit(1)            # crash -> service manager restarts us (a YouTube stop exits 0 instead)


if __name__ == "__main__":
    main()
