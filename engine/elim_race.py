#!/usr/bin/env python3
"""Bounce Bhai: ELIMINATION RACE (3-6 balls, last ball each lap is OUT, until one winner).
Python plans the race (fair random elimination order, smooth pack racing with overtakes, slow-mo around each
knock-out, audio); Godot 4 renders it in real 3D (PBR glossy balls, shadows, glow, Jolt physics for the knocked-out
balls and confetti, chase camera on the leader) in Movie Maker mode at a fixed 30 fps. No GPU needed: the GL
Compatibility renderer on Mesa llvmpipe under Xvfb.
usage: python3 engine/elim_race.py config.json
config: {"out": "x.mp4", "seed": 1, "n_balls": 4, "names": [...], "hook": "KAUN BAHAR HOGA?", "w": 1080, "h": 1920,
         "max_s": 0 (cap race length for test renders), "crf": 18, "preset": "medium"}
writes x.mp4 and x.mp4.json ({"winners": [idx], "names": [...], "race_end_s": s, "order": [...], ...}, same keys as sim_race)
"""
import glob, json, math, os, random, shutil, subprocess, sys, tempfile, time, wave
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJ = os.path.join(ROOT, "engine", "godot_elim")
FPS = 30
FONT = os.environ.get("BB_FONT", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
COLS = [("RED", (255, 64, 84)), ("BLUE", (60, 170, 255)), ("GREEN", (70, 225, 120)),
        ("YELLOW", (255, 214, 50)), ("PURPLE", (176, 96, 255)), ("ORANGE", (255, 140, 36))]
COUNT = 2.0          # countdown before GO (s)
SLOW = 0.28          # slow-mo speed at a knock-out
SLOW_PRE, SLOW_POST = 0.45, 0.85   # sim seconds of slow-mo before / after each lap end


# ---------------- track ----------------
def track_points(n=240):
    """Closed rounded-triangle loop with two hills (metres, y up). Same polyline goes to Godot as a Curve3D."""
    pts = []
    for k in range(n):
        t = 2 * math.pi * k / n
        r = 34 * (1 + 0.22 * math.cos(3 * t))
        pts.append((r * math.cos(t), 1.8 + 1.6 * math.sin(2 * t + 0.6), r * math.sin(t)))
    return pts


def loop_len(pts):
    return sum(math.dist(pts[i], pts[(i + 1) % len(pts)]) for i in range(len(pts)))


# ---------------- plan ----------------
def elim_order(seed, n):
    """Fair by construction: a uniformly random permutation. order[0] is out first ... order[-1] wins."""
    order = list(range(n))
    random.Random(f"elim-order-{seed}").shuffle(order)
    return order


def _smooth(keys, t):
    """Cosine interpolation through (time, value) keys: no overshoot, so the planned order at a lap end is kept."""
    if t <= keys[0][0]: return keys[0][1]
    for (t0, v0), (t1, v1) in zip(keys, keys[1:]):
        if t <= t1:
            u = (t - t0) / max(1e-6, t1 - t0)
            return v0 + (v1 - v0) * (1 - math.cos(math.pi * u)) / 2
    return keys[-1][1]


def plan(seed, n, max_s=0.0):
    rng = random.Random(seed)
    order = elim_order(seed, n)
    pts = track_points(); L = loop_len(pts)
    laps = n - 1
    lap_t = min(10.0, max(5.5, 27.0 / laps))
    if max_s: lap_t = min(lap_t, max(2.5, (max_s - COUNT - 3.0) / laps))
    v = L / lap_t
    T_end = [COUNT + lap_t * (k + 1) for k in range(laps)]        # pack centre crosses the line -> last ball OUT
    out_at = {order[k]: T_end[k] for k in range(laps)}
    # offsets (m) relative to the pack centre, keyframed ~every 1.1 s; constrained at each lap end
    keys = {i: [(0.0, 0.0), (COUNT, 0.0)] for i in range(n)}
    t = COUNT
    tk = sorted(set([round(COUNT + x, 2) for x in np.arange(1.1, T_end[-1] - COUNT, 1.1)] + T_end))
    for t in tk:
        alive = [i for i in range(n) if out_at.get(i, 1e9) >= t - 1e-6]
        k_end = T_end.index(t) if t in T_end else None
        spread = 2.2 + 0.4 * len(alive)
        vals = {i: rng.uniform(-spread, spread) for i in alive}
        if k_end is not None:
            loser = order[k_end]
            others = [i for i in alive if i != loser]
            lo = min(vals[i] for i in others)
            vals[loser] = lo - rng.uniform(0.7, 1.6)           # close, but clearly last at the line
            if k_end == laps - 1:                              # final lap: the winner leads at the line
                w = order[-1]
                vals[w] = max(vals[i] for i in alive if i != w) + rng.uniform(0.6, 1.4)
        for i in alive:
            keys[i].append((t, vals[i]))
    lanes = [((i + 0.5) / n - 0.5) * 5.6 for i in range(n)]
    rng.shuffle(lanes)
    # time warp: slow-mo around each lap end; output frames sample sim time
    def warp(st):
        w = 1.0
        for te in T_end:
            if te - SLOW_PRE - 0.25 < st < te + SLOW_POST + 0.25:
                d = max(te - SLOW_PRE - st, st - te - SLOW_POST, 0.0)
                w = min(w, SLOW + (1 - SLOW) * min(1.0, d / 0.25))
        return w
    T_tail = T_end[-1] + 3.6           # victory: winner + confetti + end card
    frames, st, f = [], 0.0, 0
    out_frame, race_end_f = {}, None
    while st < T_tail:
        w = warp(st)
        row = {"t": round(st, 4), "w": round(w, 3), "s": [], "x": []}
        for i in range(n):
            ti = min(st, out_at.get(i, 1e9))
            if st > T_end[-1] and i == order[-1]:
                ti = st                                       # winner keeps cruising, slowing down
            base = v * (ti - COUNT) if ti > COUNT else 0.0
            if ti > T_end[-1]:
                e = ti - T_end[-1]; base = v * (T_end[-1] - COUNT) + v * (e - 0.22 * e * e) if e < 2.2 else v * (T_end[-1] - COUNT) + v * (2.2 - 0.22 * 2.2 * 2.2)
            row["s"].append(round(base + _smooth(keys[i], ti), 3))
            row["x"].append(round(lanes[i] + 0.35 * math.sin(1.7 * ti + i * 2.1), 3))
        for k, te in enumerate(T_end):
            if order[k] not in out_frame and st >= te: out_frame[order[k]] = f
        if race_end_f is None and st >= T_end[-1]: race_end_f = f
        frames.append(row)
        st += w / FPS; f += 1
    events = [{"f": int(COUNT * FPS), "type": "go"}]
    for k in range(laps):
        events.append({"f": out_frame[order[k]], "type": "out", "ball": order[k], "lap": k + 1, "left": laps - k})
    events.append({"f": race_end_f, "type": "win", "ball": order[-1]})
    return {"order": order, "laps": laps, "lap_t": lap_t, "track": [list(map(lambda q: round(q, 3), p)) for p in pts],
            "track_len": L, "frames": frames, "events": events, "race_end_f": race_end_f, "out_frame": out_frame}


# ---------------- audio ----------------
SR = 44100
def tone(f, dur, decay, kind="sine"):
    tt = np.arange(int(dur * SR)) / SR
    w = np.sin(2 * np.pi * f * tt) if kind == "sine" else np.sign(np.sin(2 * np.pi * f * tt)) * 0.5
    return w * np.exp(-tt * decay)

def lp(x, n): return np.convolve(x, np.ones(n) / n, mode="same")

def audio(P, path):
    nF = len(P["frames"]); T = nF / FPS; n = int(T * SR) + SR
    buf = np.zeros(n, np.float32); R = np.random.RandomState(11)
    def add(s, t0, g):
        k = int(t0 * SR)
        if 0 <= k < n:
            m = min(len(s), n - k); buf[k:k + m] += g * np.asarray(s[:m], np.float32)
    noise = lambda d: R.randn(int(d * SR))
    def thump(f0, d=0.22):
        tt = np.arange(int(d * SR)) / SR
        return np.sin(2 * np.pi * (f0 * tt - f0 * 0.3 * tt * tt / d)) * np.exp(-tt * 18)
    def boom():
        tt = np.arange(int(1.2 * SR)) / SR
        return np.sin(2 * np.pi * (95 * tt - 30 * tt * tt)) * np.exp(-tt * 3.5) + lp(noise(1.2), 20) * np.exp(-tt * 9) * 2.0
    def whoosh(d=0.5):
        tt = np.arange(int(d * SR)) / SR
        return lp(noise(d), 6) * np.exp(-((tt - d * 0.55) / (d * 0.22)) ** 2) * 2.2
    go = COUNT
    for s in range(int(COUNT)): add(tone(660, 0.18, 10), s, 0.35)
    add(tone(1320, 0.4, 6), go, 0.4); add(whoosh(), go - 0.1, 0.25); add(thump(90, 0.3), 0.0, 0.45)
    end = P["race_end_f"] / FPS
    outs = [e["f"] / FPS for e in P["events"] if e["type"] == "out"]
    step = 60 / 136; kk = tone(55, 0.25, 18); hat = noise(0.04) * np.exp(-np.arange(int(0.04 * SR)) / SR * 90)
    clap = lp(noise(0.09), 2) * np.exp(-np.arange(int(0.09 * SR)) / SR * 38)
    bt, nb = 0.0, 0
    while bt < end:
        if not any(o - 0.5 < bt < o + 1.2 for o in outs):        # the groove drops out for each slow-mo knock-out
            p = bt / max(1, end)
            add(kk, bt, 0.42 + 0.15 * p); add(hat, bt + step / 2, 0.07 + 0.05 * p)
            if nb % 2: add(clap, bt, 0.1 + 0.08 * p)
        bt += step; nb += 1
    for o in outs:
        tt = np.arange(int(0.6 * SR)) / SR                       # riser into the knock-out, then a hit + low drone
        add(np.sin(2 * np.pi * np.cumsum(200 + 900 * (tt / 0.6) ** 2) / SR) * (tt / 0.6) ** 2, o - 0.6, 0.18)
        add(boom(), o, 0.6); add(lp(noise(0.9), 3) * np.exp(-np.arange(int(0.9 * SR)) / SR * 4), o, 0.25)
        add(tone(110, 1.0, 2.5, "sq"), o + 0.05, 0.08)
    for h, fq in enumerate([523.3, 659.3, 784.0, 1046.5]):        # winner fanfare + crowd
        add(tone(fq, 0.5, 4), end + 0.05 + h * 0.11, 0.25)
    cr = lp(noise(3.0), 25) * 6 * np.exp(-np.arange(int(3.0 * SR)) / SR * 0.9)
    add(cr, end, 0.2)
    peak = np.abs(buf).max() or 1
    buf = np.tanh(buf / peak * 1.8) / np.tanh(1.8) * 0.9
    e = int(T * SR); fo = int(0.12 * SR); buf[e - fo:e] *= np.linspace(1, 0, fo)
    with wave.open(path, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((buf[:e] * 32767).astype(np.int16).tobytes())


# ---------------- render ----------------
def godot_bin():
    b = os.environ.get("GODOT_BIN")
    if b and os.path.exists(b): return b
    c = sorted(glob.glob(os.path.expanduser("~/.cache/godot/Godot_v4*_linux.*")))
    c = [x for x in c if not x.endswith(".zip")]
    if c: return c[-1]
    r = subprocess.run(["bash", os.path.join(ROOT, "scripts", "setup_godot.sh")], capture_output=True, text=True, check=True)
    return r.stdout.strip().splitlines()[-1]


def render(cfg, P, names, cols, tmp):
    W, H = int(cfg.get("w", 1080)), int(cfg.get("h", 1920))
    spec = {"w": W, "h": H, "fps": FPS, "font": FONT, "names": names, "cols": cols, "hook": cfg.get("hook", "KAUN BAHAR HOGA?"),
            "hook_sub": cfg.get("hook_sub", "Last ball har lap OUT!"), "cta": cfg.get("cta", "Tumhara colour jeeta? Comment karo!"),
            "count": COUNT, "seed": cfg["seed"], "s3d": float(cfg.get("s3d", os.environ.get("BB_ELIM_S3D", 0.6))), **{k: P[k] for k in ("order", "laps", "track", "track_len", "frames", "events", "race_end_f")}}
    pj = os.path.join(tmp, "plan.json"); json.dump(spec, open(pj, "w"))
    proj = os.path.join(tmp, "proj"); shutil.copytree(PROJ, proj, ignore=shutil.ignore_patterns(".godot"))
    pg = os.path.join(proj, "project.godot")           # Movie Maker records at the viewport size from project settings
    txt = open(pg).read().replace("viewport_width=1080", f"viewport_width={W}").replace("viewport_height=1920", f"viewport_height={H}")
    open(pg, "w").write(txt)
    avi = os.path.join(tmp, "movie.avi")
    cmd = [godot_bin(), "--path", proj, "--rendering-driver", "opengl3", "--write-movie", avi, "--fixed-fps", str(FPS),
           "--resolution", f"{W}x{H}", "--disable-vsync", "--", "--plan", pj]
    if shutil.which("xvfb-run") and not os.environ.get("DISPLAY"):
        cmd = ["xvfb-run", "-a", "-s", f"-screen 0 {W}x{H}x24"] + cmd
    env = dict(os.environ, LIBGL_ALWAYS_SOFTWARE="1", GALLIUM_DRIVER="llvmpipe")
    r = subprocess.run(cmd, capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL, timeout=cfg.get("render_timeout", 1200))
    if r.returncode != 0 or not os.path.exists(avi) or os.path.getsize(avi) < 10000:
        raise RuntimeError("godot render failed: " + (r.stderr or r.stdout)[-1500:])
    for ln in (r.stdout + r.stderr).splitlines():
        if "ERROR" in ln or "SCRIPT" in ln: print("godot:", ln[:200], flush=True)
    return avi


def main(cfg_path):
    cfg = json.load(open(cfg_path))
    seed = int(cfg.get("seed") or random.SystemRandom().randint(1, 10 ** 7)); cfg["seed"] = seed
    n = max(3, min(6, int(cfg.get("n_balls") or 4)))
    names = [str(x)[:12] for x in (cfg.get("names") or [])][:n]
    if len(names) != n: names = [c[0] for c in COLS[:n]]
    cols = [list(c[1]) for c in COLS[:n]]
    t0 = time.time()
    P = plan(seed, n, float(cfg.get("max_s") or 0))
    print(f"elim plan seed {seed}: {n} balls, {P['laps']} laps x {P['lap_t']:.1f}s, order {[names[i] for i in P['order']]}, "
          f"winner {names[P['order'][-1]]}, {len(P['frames'])} frames", flush=True)
    tmp = tempfile.mkdtemp(prefix="elim_", dir=cfg.get("tmp") or "/tmp")
    try:
        avi = render(cfg, P, names, cols, tmp)
        t_r = time.time() - t0
        print(f"godot rendered {len(P['frames'])} frames in {t_r:.0f}s ({len(P['frames']) / max(1, t_r):.1f} fps)", flush=True)
        wav = os.path.join(tmp, "a.wav"); audio(P, wav)
        subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-i", avi, "-i", wav, "-map", "0:v", "-map", "1:a",
                        "-r", str(FPS), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", str(cfg.get("crf", 18)),
                        "-preset", cfg.get("preset", "medium"), "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
                        "-shortest", cfg["out"]], check=True)
    finally:
        if not cfg.get("keep_tmp"): shutil.rmtree(tmp, ignore_errors=True)
    meta = {"seed": seed, "engine": "godot", "fps": FPS, "frames": len(P["frames"]), "n_balls": n, "laps": P["laps"],
            "order": P["order"], "eliminated": [names[i] for i in P["order"][:-1]],
            "winners": [P["order"][-1]], "names": names, "race_end_s": round(P["race_end_f"] / FPS, 2),
            "render_s": round(time.time() - t0, 1)}
    json.dump(meta, open(cfg["out"] + ".json", "w"))
    print("done", cfg["out"], meta, flush=True)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--fairness":
        N = int(sys.argv[2]) if len(sys.argv) > 2 else 300
        for n in (3, 4, 5, 6):
            cnt = [0] * n
            for s in range(1, N + 1):
                cnt[plan(s, n)["order"][-1]] += 1
            print(f"{n} balls over {N} seeds:", {COLS[i][0]: c for i, c in enumerate(cnt)})
        raise SystemExit(0)
    main(sys.argv[1])
