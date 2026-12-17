#!/usr/bin/env python3
"""AI-assisted, self-improving LOOK for Bounce Bhai (long-form cast + Shorts races). Parameters only, never code.

Daily loop (.github/workflows/style.yml), per kind (long_cast, shorts):
  1. PERFORMANCE  views of past uploads joined by the style_version stored in data/history.json; log-views relative to
                  the format's recent median (so a race vs. multiply mix never decides), per genome version.
  2. MUTATE       the local LLM (Gemma 4 12B, llama.cpp) proposes N partial genomes (JSON-schema constrained) from the
                  current champion, the last results and the audience brief; plus small random mutations.
                  Everything is clamped to the safe ranges in engine/style.py.
  3. RENDER       one contact-sheet still per candidate (and the champion): long-form = a scene still + the 6-archetype
                  lineup; Shorts = a sim_race frame + (Godot available) an elimination-race frame.
  4. CRITIQUE     the same LLM with its VISION projector (--mmproj) scores each sheet 1-10 on appeal, clarity on a
                  phone, colour harmony, readability and lists defects.
  5. GUARDRAILS   hard checks in code: ball hues stay RED / BLUE / GREEN and far apart, balls stand out from the
                  background (or carry a white ring), accent text bright enough, frame not blank / blown out, ...
  6. SELECT       best passing candidate (clearly better AI score than the current challenger) becomes the CHALLENGER;
                  the explore share of uploads (~20 %) render with it. The challenger replaces the champion only when
                  its real views are clearly better (P(better) >= 0.8 over >= 4 uploads), or - before any view data
                  exists for it - when the critic rates it far better (+1.5). Conservative: otherwise keep the champion.
  7. LOG          data/style/log.json (changelog), data/style/<kind>.json, plains backdrop plates in data/style/plates/.

usage:
  python scripts/style_evolve.py evolve [--kinds long_cast,shorts] [--n 4] [--out /tmp/style_run]
                                        [--no-llm] [--no-vision] [--no-godot] [--dry-run]
  python scripts/style_evolve.py sheet shorts|long_cast champion|challenger|default|<genome.json> out.png
  python scripts/style_evolve.py perf
"""
import argparse, colorsys, copy, datetime, json, math, os, random, shutil, statistics, sys, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "engine"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import style  # noqa: E402

LOG_KEEP = 120
AUDIENCE = ("Channel: Bounce Bhai (@bouncebhaiofficial), YouTube. Audience: Indian kids and families watching on "
            "phones, Telugu and Hindi speakers. Long-form = cartoon moral stories set in an Indian village "
            "(cut-out puppet characters: man, woman, old man, old woman, boy, girl in lungi / saree / kurta ...). "
            "Shorts = ball races (2D parkour race + 3D elimination race) where viewers vote in chat by ball colour "
            "RED / BLUE / GREEN, so those three must always stay obviously red, blue and green.")
GOALS = {
    "long_cast": "warm, friendly, expressive characters that read instantly on a small phone screen; festive Indian "
                 "colours without clashing; clear silhouettes; faces kids love.",
    "shorts": "maximum thumb-stopping appeal and instant readability on a phone: the three balls must pop from the "
              "background, the track must be clear, the backdrop must feel like a real 3D world (plains theme) or "
              "a stylish neon arena, nothing muddy or washed out.",
}
SEV = {"long_cast": "L", "shorts": "S"}


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


# ================================================================================================ performance
def _load_json(p, d):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return d


def perf(kind, history=None, stats=None, min_age_h=None):
    """{version: {"n", "mean", "sd"}} of log-views relative to the format's median (last 60 days)."""
    import insights
    hist = history if history is not None else _load_json(os.path.join(ROOT, "data", "history.json"), [])
    try:
        st = stats if stats is not None else insights._load_stats()
    except Exception:
        st = {}
    vids = {v["id"]: v for v in (st.get("videos") or st.get("recent") or [])}
    min_age_h = min_age_h or (72 if kind == "long_cast" else 24)
    rows = []
    for h in hist:
        v = vids.get(h.get("video_id"))
        if not v:
            continue
        is_long = h.get("format") == "long_story"
        if is_long != (kind == "long_cast"):
            continue
        age_h = (time.time() - insights._ts(v.get("published") or h.get("date"))) / 3600
        if age_h < min_age_h or age_h > 60 * 24:
            continue
        rows.append((h.get("format") or "?", h.get("style_version"), math.log1p(v.get("views", 0))))
    med = {}
    for f in {r[0] for r in rows}:
        med[f] = statistics.median([r[2] for r in rows if r[0] == f])
    out = {}
    for f, ver, lv in rows:
        if not ver:
            continue
        out.setdefault(ver, []).append(lv - med[f])
    res = {}
    for ver, xs in out.items():
        res[ver] = {"n": len(xs), "mean": round(sum(xs) / len(xs), 3),
                    "sd": round(statistics.pstdev(xs) if len(xs) > 1 else 1.0, 3)}
    return res


def p_better(a, b, prior_n=2.0, sigma=0.9):
    """P(version a's true mean relative log-views > b's): normal posteriors with a shrink-to-0 prior (Thompson-style
    comparison, closed form)."""
    if not a or not b:
        return 0.5
    ma = a["mean"] * a["n"] / (a["n"] + prior_n)
    mb = b["mean"] * b["n"] / (b["n"] + prior_n)
    sa = sigma / math.sqrt(a["n"] + prior_n)
    sb = sigma / math.sqrt(b["n"] + prior_n)
    z = (ma - mb) / math.sqrt(sa * sa + sb * sb)
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


# ================================================================================================ contact sheets
_STORY = os.path.join(ROOT, "data", "dev", "sample_story_te.json")


def sheet_long(genome, out, t=20.0):
    import numpy as np, skia
    from PIL import Image
    import long_cast as LC
    import long2d
    LC.set_style(genome)
    try:
        story = json.load(open(_STORY, encoding="utf-8"))
        r = long2d.Renderer(story, subs=False)
        r.load_env()
        arr = np.zeros((1080, 1920, 4), np.uint8)
        surf = skia.Surface(arr, colorType=skia.kRGBA_8888_ColorType, alphaType=skia.kPremul_AlphaType)
        r.frame(surf.getCanvas(), t)
        scene = Image.fromarray(arr[:, :, :3].copy())
        # lineup: the six archetypes on a soft neutral backdrop
        arr2 = np.zeros((1080, 1920, 4), np.uint8)
        s2 = skia.Surface(arr2, colorType=skia.kRGBA_8888_ColorType, alphaType=skia.kPremul_AlphaType)
        cv = s2.getCanvas()
        cv.drawPaint(skia.Paint(Shader=skia.GradientShader.MakeLinear([(0, 0), (0, 1080)],
                                                                      [skia.Color(236, 226, 205), skia.Color(205, 190, 165)])))
        specs = [{"type": "man"}, {"type": "woman"}, {"type": "oldman"}, {"type": "oldwoman"}, {"type": "boy"}, {"type": "girl"}]
        for k, sp in enumerate(specs):
            look = LC.make_look(sp, 1000 + k)
            P = LC.rest_pose()
            P.update(x=170 + k * 316, y=1062, scale=1.25, smile=0.8, facing=1 if k % 2 == 0 else -1)
            LC.draw_character(cv, look, P, 0.0)
        lineup = Image.fromarray(arr2[:, :, :3].copy())
    finally:
        LC.set_style(None)
    sheet = Image.new("RGB", (1920, 2160))
    sheet.paste(scene, (0, 0)); sheet.paste(lineup, (0, 1080))
    sheet.save(out)
    return out


def sheet_shorts(genome, out, godot=True, tmp="/tmp"):
    from PIL import Image
    import sim_race
    race = os.path.join(tmp, os.path.basename(out) + ".race.png")
    sim_race.render_still(genome, race, seed=7)
    ims = [Image.open(race).convert("RGB")]
    if godot:
        try:
            import elim_race
            el = os.path.join(tmp, os.path.basename(out) + ".elim.png")
            elim_race.render_still(genome, el)
            ims.append(Image.open(el).convert("RGB"))
        except Exception as e:
            print("elim still skipped:", str(e)[:300], flush=True)
    sheet = Image.new("RGB", (1080 * len(ims), 1920))
    for k, im in enumerate(ims):
        sheet.paste(im.resize((1080, 1920)), (1080 * k, 0))
    sheet.save(out)
    return out, race


def make_sheet(kind, genome, out, godot=True, tmp="/tmp"):
    if kind == "long_cast":
        return sheet_long(genome, out), None
    return sheet_shorts(genome, out, godot, tmp)


# ================================================================================================ guardrails
def _lab(c):
    def f(u):
        u /= 255.0
        return ((u + 0.055) / 1.055) ** 2.4 if u > 0.04045 else u / 12.92
    r, g, b = (f(x) for x in c)
    X, Y, Z = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.9505, 0.2126 * r + 0.7152 * g + 0.0722 * b, \
              (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.089
    h = lambda t: t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116
    return (116 * h(Y) - 16, 500 * (h(X) - h(Y)), 200 * (h(Y) - h(Z)))


def _de(a, b):
    return math.dist(_lab(a), _lab(b))


def _dominant(img, k=6, iters=8):
    import numpy as np
    a = np.asarray(img.convert("RGB").resize((90, 160))).reshape(-1, 3).astype(float)
    rng = np.random.RandomState(0)
    c = a[rng.choice(len(a), k, replace=False)]
    for _ in range(iters):
        lab = ((a[:, None, :] - c[None]) ** 2).sum(-1).argmin(1)
        for j in range(k):
            if (lab == j).any():
                c[j] = a[lab == j].mean(0)
    share = [(lab == j).mean() for j in range(k)]
    return [(tuple(c[j]), share[j]) for j in range(k)]


def _stats_ok(img):
    import numpy as np
    a = np.asarray(img.convert("L"), dtype=float)
    return 25 <= a.mean() <= 225 and a.std() >= 18, f"brightness {a.mean():.0f} contrast {a.std():.0f}"


def guard(kind, genome, sheet, race_png=None):
    """[] when every hard rule passes, else the list of failures."""
    from PIL import Image
    fails = []
    g = style.clamp(kind, genome)
    ok, why = _stats_ok(Image.open(sheet))
    if not ok:
        fails.append("frame looks blank or blown out (" + why + ")")
    if kind == "shorts":
        import sim_race
        names = ("RED", "BLUE", "GREEN")
        hue_ref = (350, 207, 140)
        cols = [style.ball_tone(c, g) for c in sim_race.PAL0]
        for nm, c, href in zip(names, cols, hue_ref):
            h, s, v = colorsys.rgb_to_hsv(*(x / 255 for x in c))
            dh = min(abs(h * 360 - href), 360 - abs(h * 360 - href))
            if dh > 22 or s < 0.55 or v < 0.7:
                fails.append(f"{nm} ball no longer clearly {nm.lower()} (hue off {dh:.0f}, sat {s:.2f}, val {v:.2f})")
        for i in range(3):
            for j in range(i + 1, 3):
                if _de(cols[i], cols[j]) < 45:
                    fails.append(f"{names[i]} and {names[j]} balls too similar")
        if race_png:
            dom = [d for d in _dominant(Image.open(race_png)) if d[1] >= 0.06]
            ring = g["ball_ring"]
            for nm, c in zip(names, cols):
                worst = min(_de(c, d[0]) for d in dom) if dom else 99
                eff = worst + 10.0 * min(ring, 3.0)
                if eff < 32:
                    fails.append(f"{nm} ball blends into the background (dE {worst:.0f}, ring {ring:.1f})")
        acc = style.hex2rgb(g["accent"])
        lum = (0.2126 * acc[0] + 0.7152 * acc[1] + 0.0722 * acc[2]) / 255
        if lum < 0.55:
            fails.append(f"accent text too dark on its black outline (luma {lum:.2f})")
        if g["theme"] == "plains" and g["ball_ring"] < 1.5 and g["ball_hull"] < 0.03:
            fails.append("plains theme needs a ball ring (2D) or hull outline (3D) against the grass")
    else:
        import numpy as np
        a = np.asarray(Image.open(sheet).convert("RGB"), dtype=float)
        rg, yb = a[..., 0] - a[..., 1], 0.5 * (a[..., 0] + a[..., 1]) - a[..., 2]
        colourful = math.sqrt(rg.std() ** 2 + yb.std() ** 2) + 0.3 * math.sqrt(rg.mean() ** 2 + yb.mean() ** 2)
        if colourful > 115:
            fails.append(f"garish: colourfulness {colourful:.0f} > 115")
        if colourful < 25:
            fails.append(f"dull: colourfulness {colourful:.0f} < 25")
        for t, A in g["archetypes"].items():
            if A["skin_hi"] - A["skin_lo"] < 1:
                fails.append(f"{t}: skin range too narrow (representation)")
    return fails


# ================================================================================================ LLM: mutate + critique
def _prop(spec):
    t = spec[0]
    if t == "float":
        return {"type": "number"}
    if t == "int":
        return {"type": "integer"}
    if t == "choice":
        return {"enum": list(spec[2])}
    if t == "color":
        return {"type": "string", "pattern": "^[0-9a-f]{6}$"}
    if t == "subset":
        it = {"enum": list(dict.fromkeys(spec[2]))}
        return {"type": "array", "items": it, "minItems": spec[3], "maxItems": spec[4]}
    return {}


def changes_schema(kind, n):
    S = style.SCHEMA[kind]
    props = {}
    for k, s in S.items():
        if isinstance(s, dict):    # long_cast archetypes: partial per archetype
            props[k] = {"type": "object", "properties": {
                t: {"type": "object", "properties": {kk: _prop(ss) for kk, ss in sub.items()}, "additionalProperties": False}
                for t, sub in s.items()}, "additionalProperties": False}
        else:
            props[k] = _prop(s)
    return {"type": "object", "properties": {"variants": {"type": "array", "minItems": n, "maxItems": n, "items": {
        "type": "object", "properties": {"idea": {"type": "string", "maxLength": 140},
                                         "changes": {"type": "object", "properties": props, "additionalProperties": False}},
        "required": ["idea", "changes"]}}}, "required": ["variants"]}


def _merge(base, ch):
    g = copy.deepcopy(base)
    for k, v in (ch or {}).items():
        if isinstance(v, dict) and isinstance(g.get(k), dict):
            g[k] = _merge(g[k], v)
        else:
            g[k] = v
    return g


def _compact(g):
    return json.dumps(g, separators=(",", ":"))


def llm_variants(kind, champ, log, n, perf_rows):
    import local_llm as L
    recent = [e for e in log if e.get("kind") == kind][-3:]
    hist = []
    for e in recent:
        cs = sorted(e.get("candidates", []), key=lambda c: -(c.get("ai") or 0))[:3]
        hist.append({"date": e.get("date", "")[:10], "decision": e.get("decision"),
                     "top": [{"idea": c.get("idea"), "ai": c.get("ai"), "defects": c.get("defects", [])[:2],
                              "guard": c.get("guard", [])[:1]} for c in cs]})
    prompt = (f"{AUDIENCE}\n\nGOAL for this {kind} look: {GOALS[kind]}\n\n"
              f"PARAMETERS (you may only set these; values outside the ranges are clamped):\n{style.describe(kind)}\n\n"
              f"CURRENT CHAMPION genome:\n{_compact(champ)}\n\n"
              f"RECENT RESULTS (AI critic scores 1-10, hard-rule failures):\n{json.dumps(hist, ensure_ascii=False)}\n\n"
              f"REAL VIEWS by genome version (mean log-views vs. the format median, n uploads):\n{json.dumps(perf_rows)}\n\n"
              f"Propose exactly {n} DIFFERENT variants of the champion. Each variant changes 3-8 parameters (give only the "
              f"changed ones in 'changes'), with a one-line 'idea'. Mix safe refinements with one bolder idea. Never make "
              f"the RED/BLUE/GREEN balls harder to tell apart or harder to see.")
    if kind == "shorts":
        prompt += " Prefer theme 'plains' (a sunny 3D meadow) unless results say neon wins; you may tune its grass, trees, sun, sky and fog."
    obj = L.chat_json([{"role": "system", "content": "You are an art director for a kids' YouTube channel. Reply with JSON only."},
                       {"role": "user", "content": prompt}], temperature=0.9, max_tokens=320 * n + 200,
                      schema=changes_schema(kind, n), label=f"style mutate {kind}")
    out = []
    for v in (obj.get("variants") or [])[:n]:
        out.append({"idea": str(v.get("idea", ""))[:140], "genome": style.clamp(kind, _merge(champ, v.get("changes") or {})),
                    "source": "llm"})
    return out


CRIT_SCHEMA = {"type": "object", "properties": {
    "appeal": {"type": "integer", "minimum": 1, "maximum": 10},
    "phone_clarity": {"type": "integer", "minimum": 1, "maximum": 10},
    "colour_harmony": {"type": "integer", "minimum": 1, "maximum": 10},
    "readability": {"type": "integer", "minimum": 1, "maximum": 10},
    "defects": {"type": "array", "items": {"type": "string", "maxLength": 90}, "maxItems": 4},
    "severe": {"type": "boolean"},
    "note": {"type": "string", "maxLength": 160}},
    "required": ["appeal", "phone_clarity", "colour_harmony", "readability", "defects", "severe", "note"]}

CRIT_PROMPT = {
    "long_cast": "TOP: a still from a long-form cartoon moral story (Indian village). BOTTOM: the six character "
                 "archetypes (man, woman, old man, old woman, boy, girl).",
    "shorts": "LEFT: a frame of the 2D ball parkour race. RIGHT (if present): a frame of the 3D elimination race. "
              "Viewers vote by ball colour RED / BLUE / GREEN.",
}


def critique(kind, sheet):
    import local_llm as L
    prompt = (f"{AUDIENCE}\n\nYou are judging the visual style of this contact sheet. {CRIT_PROMPT[kind]}\n"
              "Score 1-10 (10 = best on YouTube for this audience, judge as seen on a small phone): appeal, "
              "phone_clarity, colour_harmony, readability (text, balls / faces). List concrete visual defects (clipped "
              "or unreadable text, muddy or clashing colours, balls hard to see, broken or glitched shapes, odd faces). "
              "severe = true only for something clearly broken. Be strict and consistent. JSON only.")
    r = L.see_json(prompt, [sheet], schema=CRIT_SCHEMA, max_tokens=260, label=f"style critique {kind}")
    clip = lambda x: max(1, min(10, int(x or 1)))
    r = {k: clip(r.get(k)) for k in ("appeal", "phone_clarity", "colour_harmony", "readability")} | {
        "defects": [str(d)[:90] for d in (r.get("defects") or [])][:4], "severe": bool(r.get("severe")),
        "note": str(r.get("note", ""))[:160]}
    r["ai"] = round(0.35 * r["appeal"] + 0.25 * r["phone_clarity"] + 0.2 * r["colour_harmony"] + 0.2 * r["readability"]
                    - 2.0 * r["severe"] - 0.25 * len(r["defects"]), 2)
    return r


# ================================================================================================ selection
def decide(d, cands, champ_ai, perf_rows, log_ch_ai):
    """Returns (new_file_dict, decision text). cands: scored candidates (incl. guard results)."""
    champ, chall = d["champion"], d["challenger"]
    pc = perf_rows.get(champ["version"])
    msgs = []
    # (a) promote the current challenger on real views (or a big critic margin before it has views)
    if chall:
        ph = perf_rows.get(chall["version"])
        pb = p_better(ph, pc) if (ph and pc) else 0.5
        ai_gap = (log_ch_ai or 0) - (champ_ai or 0)
        n_ch = ph["n"] if ph else 0
        if (n_ch >= 4 and pb >= 0.8) or (ai_gap >= 1.5 and (n_ch < 3 or pb >= 0.5)):
            msgs.append(f"PROMOTE challenger {chall['version']} (P(better views) {pb:.2f} over {n_ch} uploads, "
                        f"critic {ai_gap:+.1f})")
            d["champion"], d["challenger"] = chall, None
            champ, chall, champ_ai = chall, None, log_ch_ai
        elif n_ch >= 6 and pb < 0.3:
            msgs.append(f"DROP challenger {chall['version']} (views worse: P {pb:.2f} over {n_ch})")
            d["challenger"] = chall = None
    # (b) best new candidate that passes the guardrails becomes the challenger if it clearly beats what we have
    ok = sorted([c for c in cands if not c["guard"] and c.get("ai") is not None], key=lambda c: -c["ai"])
    if ok:
        best = ok[0]
        bar = max(champ_ai or 0, (log_ch_ai or 0) if chall else 0) + 0.3
        if best["ai"] >= bar:
            d["challenger"] = {"version": best["version"], "genome": best["genome"]}
            msgs.append(f"new challenger {best['version']} (critic {best['ai']:.2f} vs bar {bar:.2f}): {best['idea']}")
        else:
            msgs.append(f"no candidate clearly better (best {best['ai']:.2f} < bar {bar:.2f})")
    elif any(c.get("ai") is not None for c in cands):
        msgs.append("no candidate passed the guardrails")
    else:
        msgs.append("no candidate could be scored (critic unavailable): nothing changes")
    return d, "; ".join(msgs)


# ================================================================================================ main loop
def evolve_kind(kind, args, log):
    t0 = time.time()
    out = os.path.join(args.out, kind)
    os.makedirs(out, exist_ok=True)
    d = style.load_file(kind)
    champ = d["champion"]
    rows = perf(kind) if not args.no_perf else {}
    print(f"== {kind}: champion {champ['version']}, challenger {(d['challenger'] or {}).get('version')}, perf {rows}", flush=True)
    rng = random.Random(f"{kind}-{datetime.date.today()}")
    cands = []
    if not args.no_llm:
        try:
            cands += llm_variants(kind, champ["genome"], log, args.n, rows)
        except Exception as e:
            print(f"::warning title=style::LLM mutate failed ({kind}): {str(e)[:300]}", flush=True)
    n_rand = 1 if cands else args.n
    for k in range(n_rand):
        cands.append({"idea": "random small mutation", "genome": style.mutate(kind, champ["genome"], rng), "source": "random"})
    seen = {style.ghash(champ["genome"])}
    uniq = []
    for c in cands:
        h = style.ghash(c["genome"])
        if h in seen:
            continue
        seen.add(h)
        c["version"] = f"{SEV[kind]}{datetime.date.today():%Y%m%d}-{h[:6]}"
        uniq.append(c)
    cands = uniq
    entries = [{"version": champ["version"], "genome": champ["genome"], "idea": "current champion", "source": "champion"}]
    if d["challenger"]:
        entries.append({"version": d["challenger"]["version"], "genome": d["challenger"]["genome"],
                        "idea": "current challenger", "source": "challenger"})
    entries += cands
    godot = not args.no_godot
    llm_dead = False
    for e in entries:
        p = os.path.join(out, f"{e['version']}.png")
        try:
            e["sheet"], race = make_sheet(kind, e["genome"], p, godot, out)
            e["guard"] = guard(kind, e["genome"], e["sheet"], race)
        except Exception as ex:
            e["sheet"], e["guard"] = None, [f"render failed: {str(ex)[:200]}"]
        e["ai"] = None
        if e["sheet"] and not args.no_vision and not llm_dead:
            try:
                e.update(critique(kind, e["sheet"]))
            except Exception as ex:
                print(f"::warning title=style::critique failed ({e['version']}): {str(ex)[:300]}", flush=True)
                llm_dead = "exited" in str(ex) or "not installed" in str(ex) or "did not become ready" in str(ex)
        if e["ai"] is None and e["sheet"] and args.no_vision:
            e["ai"] = 5.0 + (0.01 if e["source"] == "champion" else 0)   # no critic: nothing new can win
        print(f"  {e['version']:<22} ai {e['ai']}  guard {e['guard'] or 'ok'}  {e['idea']}", flush=True)
    champ_ai = entries[0]["ai"]
    ch_ai = next((e["ai"] for e in entries if e["source"] == "challenger"), None)
    before = (d["champion"]["version"], (d["challenger"] or {}).get("version"))
    d, decision = decide(d, [e for e in entries if e["source"] in ("llm", "random")], champ_ai, rows, ch_ai)
    print(f"  -> {decision}", flush=True)
    d["updated"] = now()
    entry = {"date": now(), "kind": kind, "champion_before": before[0], "challenger_before": before[1],
             "champion": d["champion"]["version"], "challenger": (d["challenger"] or {}).get("version"),
             "decision": decision, "perf": rows, "seconds": round(time.time() - t0),
             "candidates": [{k: e.get(k) for k in ("version", "source", "idea", "ai", "appeal", "phone_clarity",
                                                   "colour_harmony", "readability", "defects", "severe", "note", "guard")}
                            | {"genome": e["genome"] if e["source"] in ("llm", "random") else None} for e in entries]}
    if not args.dry_run:
        style.save_file(kind, d)
        if kind == "shorts":
            _publish_plates(d)
    return entry, entries


def _publish_plates(d):
    """Keep the plains backdrop plates of the live genomes next to the genome files (the data branch serves them)."""
    try:
        import elim_race
    except Exception:
        return
    pdir = os.path.join(style.DIR, "plates")
    keep = set()
    for c in (d["champion"], d["challenger"]):
        if c and c["genome"].get("theme") == "plains":
            try:
                p = elim_race.plate(c["genome"])
                os.makedirs(pdir, exist_ok=True)
                if os.path.dirname(os.path.abspath(p)) != os.path.abspath(pdir):
                    shutil.copy(p, pdir)
                keep.add(os.path.basename(p))
            except Exception as e:
                print("plate publish failed:", str(e)[:200], flush=True)
    if os.path.isdir(pdir):
        for f in os.listdir(pdir):
            if f not in keep:
                os.remove(os.path.join(pdir, f))


def summary_md(entries_by_kind, log_entries):
    lines = ["## Style evolve", ""]
    for e in log_entries:
        lines.append(f"**{e['kind']}**: {e['decision']}  (champion {e['champion']}, challenger {e['challenger']}, {e['seconds']} s)")
        lines.append("")
        lines.append("| version | source | AI | guardrails | idea |")
        lines.append("|---|---|---|---|---|")
        for c in e["candidates"]:
            lines.append(f"| {c['version']} | {c['source']} | {c['ai']} | {'; '.join(c['guard'] or []) or 'ok'} | {c['idea']} |")
        lines.append("")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["evolve", "sheet", "perf"])
    ap.add_argument("rest", nargs="*")
    ap.add_argument("--kinds", default="long_cast,shorts")
    ap.add_argument("--n", type=int, default=4)
    ap.add_argument("--out", default="/tmp/style_run")
    ap.add_argument("--no-llm", action="store_true")
    ap.add_argument("--no-vision", action="store_true")
    ap.add_argument("--no-godot", action="store_true")
    ap.add_argument("--no-perf", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    if a.cmd == "perf":
        for k in style.KINDS:
            print(k, json.dumps(perf(k), indent=1))
        return
    if a.cmd == "sheet":
        kind, which, out = a.rest
        d = style.load_file(kind)
        g = (style.defaults(kind) if which == "default" else d["champion"]["genome"] if which == "champion" else
             (d["challenger"] or d["champion"])["genome"] if which == "challenger" else
             style.clamp(kind, json.load(open(which))))
        s, race = make_sheet(kind, g, out, not a.no_godot, os.path.dirname(os.path.abspath(out)))
        print(out, "guardrails:", guard(kind, g, s, race) or "ok")
        return
    os.makedirs(a.out, exist_ok=True)
    logp = os.path.join(style.DIR, "log.json")
    log = _load_json(logp, [])
    news, allents = [], {}
    for kind in [k for k in a.kinds.split(",") if k in style.KINDS]:
        e, ents = evolve_kind(kind, a, log)
        news.append(e); allents[kind] = ents
    if not a.dry_run:
        log = (log + news)[-LOG_KEEP:]
        os.makedirs(style.DIR, exist_ok=True)
        json.dump(log, open(logp, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    md = summary_md(allents, news)
    open(os.path.join(a.out, "summary.md"), "w").write(md)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        open(os.environ["GITHUB_STEP_SUMMARY"], "a").write(md + "\n")
    try:
        import local_llm as L
        if L.STATS["calls"]:
            print(L.summary())
    except Exception:
        pass


if __name__ == "__main__":
    main()
