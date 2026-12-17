#!/usr/bin/env python3
"""Elimination race Short: 3-6 balls race laps, the last ball each lap is OUT, until one winner
(engine/elim_race.py plans it, Godot 4 renders it in 3D). Falls back to the classic race in make_short.sh.
usage: python scripts/make_elim.py out/short_x.json
"""
import json, os, random, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from make_race import _history

COLS = ["RED", "BLUE", "GREEN", "YELLOW", "PURPLE", "ORANGE"]
EMO = {"RED": "🔴", "BLUE": "🔵", "GREEN": "🟢", "YELLOW": "🟡", "PURPLE": "🟣", "ORANGE": "🟠"}
# (weight, Hinglish, English, Telugu, Devanagari, on-screen sub-hook)
HOOKS = [
    (4, "Har lap last ball OUT! Kaun bachega? 😱", "Last ball OUT every lap! Who survives? 😱", "ప్రతి ల్యాప్ చివరి బాల్ OUT! ఎవరు మిగులుతారు? 😱", "हर लैप लास्ट बॉल OUT! कौन बचेगा? 😱", "Har lap last ball OUT!"),
    (3, "Elimination race! Apna colour chuno {e}", "Elimination race! Pick your colour {e}", "ఎలిమినేషన్ రేస్! మీ రంగు ఎంచుకోండి {e}", "एलिमिनेशन रेस! अपना कलर चुनो {e}", "Apna colour chuno!"),
    (3, "Sirf 1 bachega! Kaun jeetega? 🏆", "Only 1 survives! Who wins? 🏆", "ఒక్కటే మిగులుతుంది! ఎవరు గెలుస్తారు? 🏆", "सिर्फ 1 बचेगा! कौन जीतेगा? 🏆", "Sirf 1 bachega!"),
    (2, "Kaun pehle OUT hoga? Comment karo 👇", "Who goes OUT first? Comment 👇", "ఎవరు ముందు OUT అవుతారు? కామెంట్ చేయండి 👇", "कौन पहले OUT होगा? कमेंट करो 👇", "Kaun pehle OUT?"),
]


def main(out):
    rng = random.Random()
    hist = _history()
    n = rng.choices([3, 4, 5, 6], weights=[3, 4, 3, 1])[0]   # 4 balls ~ 40 s; 6 balls run long (~55 s)
    names = COLS[:n]
    recent = [str(h.get("yt_title") or "") for h in hist if h.get("format") == "elim"][-4:]
    cands = [h for h in HOOKS if not any(r.startswith(h[1].split("{")[0]) for r in recent)] or HOOKS
    hk = rng.choices(cands, weights=[h[0] for h in cands])[0]
    e = "".join(EMO[c] for c in names)
    ep = 1 + sum(1 for h in hist if h.get("format") == "elim" and h.get("video_id") and not h.get("deleted"))
    series = f"Elimination Race #{ep}"
    name = os.path.splitext(os.path.basename(out))[0]
    pick = " / ".join(f"{EMO[c]} {c}" for c in names)
    cfg = {
        "format": "elim", "title": f"Elimination race {name[-13:]}", "topic": "elimination race",
        "out": out.replace(".json", ".mp4"), "seed": random.SystemRandom().randint(1, 10 ** 7),
        "n_balls": n, "names": names, "hook": "KAUN BAHAR HOGA?", "hook_sub": hk[5],
        "cta": "Tumhara colour bacha? Comment karo!", "ab": f"elim-h{HOOKS.index(hk)}-n{n}", "variant": f"elim{n}",
        "pin": "Race se pehle apna colour comment karo!", "race_kind": "fan",
        "desc_hook": {"hi_roman": "Har lap ki last ball OUT! Pehle apna colour comment karo, phir dekho kaun bacha 👀",
                      "en": "The last ball each lap is OUT! Comment your colour first, then see who survives 👀",
                      "te": "ప్రతి ల్యాప్ చివరి బాల్ OUT! ముందు మీ రంగు కామెంట్ చేయండి, తర్వాత ఎవరు మిగిలారో చూడండి 👀",
                      "hi": "हर लैप की लास्ट बॉल OUT! पहले अपना कलर कमेंट करो, फिर देखो कौन बचा 👀"},
        "series": series.upper(), "sub_line": "Roz nayi race!",
        "yt_title": {k: f"{v.format(e=e)} | {series} #shorts" for k, v in zip(("hi_roman", "en", "te", "hi"), hk[1:5])},
        "question": {"hi_roman": f"Tumhara colour kaunsa tha? {pick} 👇", "en": f"Which colour did you pick? {pick} 👇",
                     "te": f"మీరు ఏ రంగు ఎంచుకున్నారు? {pick} 👇", "hi": f"तुम्हारा कलर कौनसा था? {pick} 👇"},
        "comment": f"{series}: race se pehle apna colour comment karo 👇 {pick}?\n"
                   "Tumhara colour bacha? Subscribe karo, roz nayi race aati hai 🔔",
        "tags": ["shorts", "elimination race", "marble race", "ball race", "guess the winner", "who will win",
                 "last one out", "satisfying", "3d animation", "physics simulation", "bounce bhai", "race", "simulation"],
        "hashtags": "#shorts #eliminationrace #marblerace #ballrace #guessthewinner #whowillwin #satisfying #3d",
        "genre_tag": "#eliminationrace",
    }
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=1)
    print("elim:", n, "balls", cfg["yt_title"]["hi_roman"], "seed", cfg["seed"])


if __name__ == "__main__":
    main(sys.argv[1])
