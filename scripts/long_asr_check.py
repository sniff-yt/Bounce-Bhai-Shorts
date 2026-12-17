#!/usr/bin/env python3
"""Whisper check of the FINAL voiced track, keyless: transcribe the speech mix locally (faster-whisper, see
scripts/local_asr.py) in <=27 s groups of whole lines and compare each window's transcript with the script
lines voiced in it (script-folded similarity). Writes story["asr_check"] and prints a ::notice (::warning when a
window matches poorly). usage: python scripts/long_asr_check.py out/long_x.json"""
import json, os, sys, time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import local_asr as LA

WARN = {"te": 0.4, "hi": 0.6, "en": 0.7}   # local whisper-small is weak on Telugu (0.3-0.7 on clean speech)

p = sys.argv[1]
s = json.load(open(p, encoding="utf-8"))
lang = s.get("lang", "te")
if not s.get("speech_wav") or os.environ.get("BB_ASR_CHECK", "1") == "0":
    print("asr check: skipped (no speech / disabled)")
    sys.exit(0)
lines = [ln for sc in s["scenes"] for ln in sc["lines"]]
audio = LA.load(s["speech_wav"])
gap = np.zeros(int(0.3 * LA.SR), np.float32)
res, t0 = [], time.time()
# groups of consecutive lines, <= 27 s of speech each, joined with short pauses: every group is ONE Whisper window
# (no 30 s seeking across long silences, which is where Whisper loops / hallucinates)
k = 0
while k < len(lines):
    grp, tot = [], 0.0
    while k < len(lines) and (not grp or tot + lines[k]["end"] - lines[k]["start"] <= 27.0):
        grp.append(lines[k]); tot += lines[k]["end"] - lines[k]["start"]; k += 1
    clip = np.concatenate([x for ln in grp for x in (audio[int(ln["start"] * LA.SR):int(ln["end"] * LA.SR) + 1600], gap)])
    heard, _ = LA.transcribe(clip, lang)
    script = " ".join(ln["text"] for ln in grp)
    sim = LA.similarity(script, heard)
    res.append({"from": round(grp[0]["start"], 1), "to": round(grp[-1]["end"], 1), "lines": len(grp), "sim": round(sim, 3),
                "heard_head": heard[:120]})
sims = [r["sim"] for r in res]
s["asr_check"] = {"engine": f"faster-whisper {os.environ.get('BB_WHISPER_MODEL', 'small')} int8",
                  "windows": res, "mean": round(sum(sims) / len(sims), 3) if sims else None,
                  "seconds": round(time.time() - t0)}
json.dump(s, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
bad = [r for r in res if r["sim"] < WARN.get(lang, 0.6)]
print(f"::{'warning' if bad else 'notice'} title=whisper check::final speech track vs script (local whisper, "
      f"{time.time() - t0:.0f}s): mean match {s['asr_check']['mean']} over {len(res)} windows " +
      " ".join(f"{r['from']:.0f}s={r['sim']}" for r in res))
