#!/usr/bin/env python3
"""Bounce Bhai style genomes: the tunable LOOK of the long-form cast and the Shorts races, as data.

The AI design loop (scripts/style_evolve.py) only ever changes these PARAMETERS, never code. Every parameter has a
schema entry with a default (= the look before genomes existed) and a hard safe range; everything read from disk or
proposed by the LLM goes through clamp(), so a broken / hostile genome can never produce an out-of-range value.

files (repo copy in data/style/, the daily loop publishes newer ones to the `data` branch; workflows copy that over
the repo copy at start, BB_STYLE_DIR overrides the folder):
  data/style/long_cast.json   {"kind": "long_cast", "champion": {"version", "genome"}, "challenger": {...}|null,
                               "explore": 0.2, "updated": iso}
  data/style/shorts.json      same shape, kind "shorts"
  data/style/log.json         changelog written by style_evolve.py

A missing / unreadable file = the defaults, which render exactly the pre-genome look.

    import style
    g = style.active("shorts")                 # genome dict picked for this process (champion or explored challenger)
    style.choose("shorts", cfg_path)           # renderer entry points: pick once, remember it in the cfg json
"""
import colorsys, copy, hashlib, json, os, random

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIR = os.environ.get("BB_STYLE_DIR") or os.path.join(ROOT, "data", "style")
KINDS = ("long_cast", "shorts")

# ------------------------------------------------------------------------------------------------ schema
# ("float", default, lo, hi) | ("int", default, lo, hi) | ("choice", default, [options])
# ("color", default_hex, (h_lo, h_hi) | None, (s_lo, s_hi), (v_lo, v_hi))   hue in degrees, wraps when h_lo > h_hi
# ("subset", default_list, allowed_options, min_len, max_len)   (duplicates allowed = weights)
ARCHETYPES = ("man", "woman", "oldman", "oldwoman", "boy", "girl")
COSTUME_COLOURS = ["red", "orange", "green", "blue", "teal", "purple", "pink", "yellow", "maroon", "sky"]
ALL_COLOURS = COSTUME_COLOURS + ["magenta", "saffron", "parrot", "indigo"]
HAIR_DEFAULT = {"man": ["short", "side_part", "wavy", "curly"], "woman": ["plait", "bun", "plait"],
                "oldman": ["bald_ring", "short", "side_part"], "oldwoman": ["bun"],
                "boy": ["short", "curly", "side_part"], "girl": ["two_plaits", "plait", "bob"]}
HAIR_ALLOWED = {"man": ["short", "side_part", "wavy", "curly"], "woman": ["plait", "bun"],
                "oldman": ["bald_ring", "short", "side_part"], "oldwoman": ["bun"],
                "boy": ["short", "curly", "side_part"], "girl": ["two_plaits", "plait", "bob"]}
FEMALE = ("woman", "oldwoman", "girl")


def _arch_schema(t):
    return {
        "skin_lo": ("int", 0 if t in FEMALE else 1, 0, 3),        # index range into long_cast.SKINS (light..deep)
        "skin_hi": ("int", 5, 2, 5),
        "palette": ("subset", list(COSTUME_COLOURS), ALL_COLOURS, 4, 12),   # costume main colours to draw from
        "hair_styles": ("subset", list(HAIR_DEFAULT[t]), HAIR_ALLOWED[t], 1, 5),
        "hair_cols": ("subset", [0, 1, 2], [0, 1, 2], 1, 3),           # long_cast.HAIRS indices (black..dark brown)
        "width": ("float", 1.0, 0.92, 1.08),                           # body width multiplier
        "accessories": ("float", 1.0, 0.5, 1.5),                       # moustache / beard / nose ring / glasses odds
    }


SCHEMA = {
    "long_cast": {
        "outline": ("float", 1.0, 0.75, 1.35),        # ink outline width multiplier
        "shading": ("float", 1.0, 0.5, 1.4),          # soft shadow / key light strength
        "rim": ("float", 1.0, 0.0, 1.6),              # rim light strength
        "eye_scale": ("float", 1.0, 0.9, 1.2),
        "head_scale": ("float", 1.0, 0.94, 1.12),
        "saturation": ("float", 1.0, 0.8, 1.25),      # costume colours
        "brightness": ("float", 1.0, 0.9, 1.1),
        "blush": ("float", 1.0, 0.4, 1.6),
        "archetypes": {t: _arch_schema(t) for t in ARCHETYPES},
    },
    "shorts": {
        "theme": ("choice", "neon", ["neon", "plains"]),      # code default = the old neon void
        # balls (both engines). Hue is never a parameter: RED / BLUE / GREEN stay those colours (chat votes use them)
        "ball_outline": ("float", 4.5, 3.0, 7.0),             # ink outline px (sim_race)
        "ball_ring": ("float", 0.0, 0.0, 5.0),                # white ring px outside the ink (pops on busy / green bg)
        "ball_glow": ("float", 1.0, 0.3, 1.4),
        "ball_gloss": ("float", 1.0, 0.5, 1.2),
        "ball_rim": ("float", 1.0, 0.4, 1.3),
        "ball_pattern": ("choice", "none", ["none", "stripe", "ring", "dots"]),
        "ball_sat": ("float", 1.0, 0.88, 1.12),
        "ball_val": ("float", 1.0, 0.92, 1.08),
        "ball_hull": ("float", 0.0, 0.0, 0.12),               # elim (Godot): inverted-hull ink outline thickness
        "grade_contrast": ("float", 1.16, 1.0, 1.3),
        "grade_sat": ("float", 1.22, 1.0, 1.35),
        "accent": ("color", "ffe246", (30, 65), (0.5, 1.0), (0.85, 1.0)),      # FINISH / sub-hook / countdown text
        # neon theme
        "neon_bg_top": ("color", "1e0a3a", None, (0.3, 1.0), (0.08, 0.3)),
        "neon_bg_bottom": ("color", "041028", None, (0.3, 1.0), (0.05, 0.25)),
        "track_glow": ("color", "8c6eff", None, (0.4, 1.0), (0.6, 1.0)),
        "track_core": ("color", "ecf0ff", None, (0.0, 0.3), (0.85, 1.0)),
        # plains theme (3D world in Godot; the 2D race composites a plate rendered from the same world)
        "grass": ("color", "5c9e3c", (75, 135), (0.35, 0.8), (0.35, 0.75)),
        "grass_density": ("float", 0.7, 0.3, 1.0),
        "tree_count": ("int", 18, 4, 40),
        "flower_rate": ("float", 0.4, 0.0, 1.0),
        "sun_height": ("float", 42.0, 15.0, 70.0),           # time of day: sun elevation in degrees
        "sun_warmth": ("float", 0.35, 0.0, 1.0),
        "sky_tint": ("color", "6fb4ff", (190, 225), (0.3, 0.8), (0.75, 1.0)),
        "fog": ("float", 0.008, 0.0, 0.025),
        "hills": ("int", 3, 1, 3),
        "wood": ("color", "8a5a34", (15, 40), (0.35, 0.75), (0.3, 0.65)),   # track supports / rails
        "plate_blur": ("float", 2.0, 0.0, 6.0),              # 2D race: depth-of-field on the backdrop plate
        "plate_dim": ("float", 0.12, 0.0, 0.35),
    },
}


# ------------------------------------------------------------------------------------------------ colours
def hex2rgb(h):
    h = str(h).lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def rgb2hex(c):
    return "".join(f"{max(0, min(255, int(round(v)))):02x}" for v in c)


def _clamp_color(v, spec):
    _, dflt, hr, sr, vr = spec
    try:
        r, g, b = hex2rgb(v)
    except Exception:
        return dflt
    h, s, vv = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
    hd = h * 360
    hue_ok = (not hr) or s < 1e-6 or ((hr[0] <= hd <= hr[1]) if hr[0] <= hr[1] else (hd >= hr[0] or hd <= hr[1]))
    if hue_ok and sr[0] <= s <= sr[1] and vr[0] <= vv <= vr[1]:
        return rgb2hex((r, g, b))           # already inside: unchanged (no HSV round-trip drift)
    if hr:
        lo, hi = hr
        inside = (lo <= hd <= hi) if lo <= hi else (hd >= lo or hd <= hi)
        if not inside:   # snap to the nearer end (circular distance)
            d = lambda a, b_: min(abs(a - b_), 360 - abs(a - b_))
            hd = lo if d(hd, lo) <= d(hd, hi) else hi
    s = min(max(s, sr[0]), sr[1])
    vv = min(max(vv, vr[0]), vr[1])
    r, g, b = colorsys.hsv_to_rgb((hd % 360) / 360, s, vv)
    return rgb2hex((r * 255, g * 255, b * 255))


def _clamp_val(v, spec):
    kind = spec[0]
    try:
        if kind == "float":
            return round(min(max(float(v), spec[2]), spec[3]), 4)
        if kind == "int":
            return int(min(max(int(round(float(v))), spec[2]), spec[3]))
        if kind == "choice":
            return v if v in spec[2] else spec[1]
        if kind == "color":
            return _clamp_color(v, spec)
        if kind == "subset":
            xs = [x for x in (v or []) if x in spec[2]][:spec[4]]
            return xs if len(xs) >= spec[3] else list(spec[1])
    except Exception:
        pass
    return copy.deepcopy(spec[1])


def defaults(kind, schema=None):
    schema = schema or SCHEMA[kind]
    return {k: (defaults(kind, s) if isinstance(s, dict) else copy.deepcopy(s[1])) for k, s in schema.items()}


def clamp(kind, g, schema=None):
    """Every key present, every value inside its safe range; unknown keys dropped."""
    schema = schema or SCHEMA[kind]
    g = g if isinstance(g, dict) else {}
    out = {}
    for k, s in schema.items():
        if isinstance(s, dict):
            out[k] = clamp(kind, g.get(k), s)
        else:
            out[k] = _clamp_val(g[k], s) if k in g else copy.deepcopy(s[1])
    if kind == "long_cast" and schema is SCHEMA[kind]:
        for t, a in out["archetypes"].items():
            if a["skin_hi"] < a["skin_lo"] + 1:
                a["skin_hi"] = min(5, a["skin_lo"] + 2)
    return out


def ghash(g):
    return hashlib.sha1(json.dumps(g, sort_keys=True).encode()).hexdigest()[:8]


def describe(kind, schema=None, pre=""):
    """Plain-text parameter list for the LLM prompt."""
    schema = schema or SCHEMA[kind]
    lines = []
    for k, s in schema.items():
        if isinstance(s, dict):
            if kind == "long_cast" and k == "archetypes":
                lines.append(f"{pre}archetypes: object with keys {list(s)}; each has:")
                lines += describe(kind, s["man"], pre + "    ").splitlines()
                lines.append(f"{pre}    (hair_styles allowed per archetype: {json.dumps(HAIR_ALLOWED)})")
            continue
        if s[0] in ("float", "int"):
            lines.append(f"{pre}{k}: {s[0]} {s[2]}..{s[3]}")
        elif s[0] == "choice":
            lines.append(f"{pre}{k}: one of {s[2]}")
        elif s[0] == "color":
            lines.append(f"{pre}{k}: hex colour 'rrggbb'" + (f" (hue {s[2][0]}-{s[2][1]} deg)" if s[2] else ""))
        elif s[0] == "subset":
            lines.append(f"{pre}{k}: list of {s[3]}-{s[4]} items from {s[2]} (repeats = more likely)")
    return "\n".join(lines)


def mutate(kind, g, rng, rate=0.25, scale=0.15, schema=None):
    """Small random mutation (used next to the LLM's proposals, and as its fallback)."""
    schema = schema or SCHEMA[kind]
    g = copy.deepcopy(g)
    for k, s in schema.items():
        if isinstance(s, dict):
            g[k] = mutate(kind, g.get(k, {}), rng, rate, scale, s)
            continue
        if rng.random() > rate:
            continue
        t = s[0]
        if t == "float":
            g[k] = g.get(k, s[1]) + rng.gauss(0, (s[3] - s[2]) * scale)
        elif t == "int":
            g[k] = g.get(k, s[1]) + rng.choice([-1, 1]) * max(1, int((s[3] - s[2]) * scale))
        elif t == "choice":
            if rng.random() < 0.3:
                g[k] = rng.choice(s[2])
        elif t == "color":
            r, gg, b = hex2rgb(g.get(k, s[1]))
            h, sat, v = colorsys.rgb_to_hsv(r / 255, gg / 255, b / 255)
            h = (h + rng.gauss(0, 0.03)) % 1
            sat = min(1, max(0, sat + rng.gauss(0, 0.06)))
            v = min(1, max(0, v + rng.gauss(0, 0.05)))
            rr, g2, b2 = colorsys.hsv_to_rgb(h, sat, v)
            g[k] = rgb2hex((rr * 255, g2 * 255, b2 * 255))
        elif t == "subset":
            xs = list(g.get(k, s[1]))
            if rng.random() < 0.5 and len(xs) < s[4]:
                xs.append(rng.choice(s[2]))
            elif len(xs) > s[3]:
                xs.pop(rng.randrange(len(xs)))
            g[k] = xs
    return clamp(kind, g, schema) if schema is SCHEMA[kind] else g


def ball_tone(col, g):
    """Saturation / value tweak of a ball colour; the hue never moves (RED / BLUE / GREEN are what chat votes with)."""
    ks, kv = g.get("ball_sat", 1.0), g.get("ball_val", 1.0)
    if ks == 1.0 and kv == 1.0:
        return tuple(int(x) for x in col)
    h, s_, v = colorsys.rgb_to_hsv(*(x / 255 for x in col))
    r, gg, b = colorsys.hsv_to_rgb(h, min(1.0, s_ * ks), min(1.0, v * kv))
    return (int(r * 255 + .5), int(gg * 255 + .5), int(b * 255 + .5))


PLATE_KEYS = ("theme", "grass", "grass_density", "tree_count", "flower_rate", "sun_height", "sun_warmth", "sky_tint",
              "fog", "hills", "wood")


# ------------------------------------------------------------------------------------------------ files
def path(kind):
    return os.path.join(DIR, f"{kind}.json")


def load_file(kind):
    try:
        d = json.load(open(path(kind), encoding="utf-8"))
        if not isinstance(d, dict):
            raise ValueError
    except Exception:
        d = {}
    ch = d.get("champion") or {}
    d["champion"] = {"version": ch.get("version") or f"{kind}-default", "genome": clamp(kind, ch.get("genome"))}
    if d.get("challenger") and isinstance(d["challenger"], dict) and d["challenger"].get("version"):
        d["challenger"] = {"version": d["challenger"]["version"], "genome": clamp(kind, d["challenger"].get("genome"))}
    else:
        d["challenger"] = None
    d["explore"] = min(0.35, max(0.0, float(d.get("explore", 0.2) or 0)))
    d["kind"] = kind
    return d


def save_file(kind, d):
    os.makedirs(DIR, exist_ok=True)
    tmp = path(kind) + ".tmp"
    json.dump(d, open(tmp, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    os.replace(tmp, path(kind))


def _env_key(kind):
    return "BB_STYLE_PICK_" + kind.upper()


def by_version(kind, version):
    d = load_file(kind)
    for c in (d["champion"], d["challenger"]):
        if c and c["version"] == version:
            return c
    return None


def pick(kind, rng=None):
    """Champion, or (explore share of uploads) the challenger. Returns {"version", "genome"}."""
    d = load_file(kind)
    rng = rng or random.SystemRandom()
    if d["challenger"] and rng.random() < d["explore"]:
        return d["challenger"]
    return d["champion"]


def active(kind):
    """The genome this process renders with: the version an entry point chose (env), else the champion."""
    v = os.environ.get(_env_key(kind))
    if v:
        c = by_version(kind, v)
        if c:
            return c["genome"]
    return load_file(kind)["champion"]["genome"]


def active_version(kind):
    return os.environ.get(_env_key(kind)) or load_file(kind)["champion"]["version"]


def choose(kind, cfg_path=None):
    """Renderer entry point: reuse cfg["style_version"] when present (re-render / fallback), else pick (explore), then
    remember the version in the cfg json (-> history entry) and the env (-> forked workers). Returns the genome."""
    cfg = {}
    if cfg_path:
        try:
            cfg = json.load(open(cfg_path, encoding="utf-8"))
        except Exception:
            cfg = {}
    key = "style_version"          # cfg files are per video and per kind (Short cfg / long story json)
    c = by_version(kind, cfg.get(key)) if cfg.get(key) else None
    c = c or pick(kind)
    os.environ[_env_key(kind)] = c["version"]
    if cfg_path and cfg and cfg.get(key) != c["version"]:
        cfg[key] = c["version"]
        try:
            json.dump(cfg, open(cfg_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        except Exception:
            pass
    print(f"style {kind}: {c['version']}", flush=True)
    return c["genome"]


if __name__ == "__main__":
    import sys
    k = sys.argv[1] if len(sys.argv) > 1 else "shorts"
    print(json.dumps(load_file(k), indent=1))
