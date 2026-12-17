# AI-assisted look ("style genomes")

The look of the long-form cast and of the Shorts races is **data**, not code: `data/style/long_cast.json` and
`data/style/shorts.json` hold a *champion* genome (used for most uploads) and an optional *challenger* (rendered for
`explore` ≈ 20 % of uploads). `engine/style.py` defines every parameter with its default (= the hand-made look before
genomes; a missing file renders exactly that) and a hard safe range; everything read from disk or proposed by the LLM
is clamped. The AI loop can change parameters only, never code.

| file | read by | what it tunes |
|---|---|---|
| `long_cast.json` | `engine/long_cast.py` (long2d render, long_qc, long_thumb) | outline width, shading, rim light, eye / head size, costume saturation / brightness, blush; per archetype (man, woman, oldman, oldwoman, boy, girl): skin range, costume palette, hair styles / colours, width, accessory odds |
| `shorts.json` | `engine/sim_race.py`, `engine/elim_race.py` + `engine/godot_elim/*.gd` | theme `plains` (3D meadow) / `neon`; ball outline, white ring, hull outline (3D), glow, gloss, rim, pattern, saturation / value (hue is never a parameter), grade, accent text colour, neon colours, plains grass colour / density, trees, flowers, sun height (time of day) / warmth, sky tint, fog, hill layers, wood colour, backdrop blur / dim |

Each render picks its genome once (`style.choose`) and stores `style_version` in the video's cfg / story json;
`make_short.sh` and `upload_long.py` copy it into `data/history.json`, which is how real views flow back per version.

## Daily loop — `.github/workflows/style.yml` → `scripts/style_evolve.py`

1. **Performance**: views per `style_version` (log-views relative to the format's median, uploads 1–60 days old).
2. **Mutate**: Gemma 3 12B proposes N partial genomes (JSON-schema constrained) from the champion, recent results
   and the audience brief; plus a random small mutation.
3. **Render** a contact sheet per candidate: long = scene still + archetype lineup; Shorts = 2D race frame + 3D
   elimination frame (Godot).
4. **Critique** with the vision projector (`mmproj-google_gemma-3-12b-it-f16.gguf`): appeal, phone clarity, colour
   harmony, readability, defects.
5. **Guardrails** (code): RED/BLUE/GREEN hues stay put and far apart, balls stand out from the background (or carry
   a ring), accent text bright, frame not blank or blown out, long-form not garish / dull, skin range kept.
6. **Select**, conservatively: the best passing candidate that clearly beats the current challenger becomes the
   challenger; the challenger replaces the champion only when its views are clearly better (P ≥ 0.8 over ≥ 4
   uploads) or, before it has views, when the critic rates it ≥ 1.5 higher. A challenger whose views are clearly
   worse after 6 uploads is dropped.
7. **Publish** genomes, the changelog (`log.json`) and the plains backdrop plates to the `data` branch (`style/`).
   Shorts / long-form / live fetch them at start (`scripts/style_fetch.sh`; fallback = repo copy).

Manual: `python scripts/style_evolve.py sheet shorts champion /tmp/s.png` renders one contact sheet;
`python scripts/style_evolve.py perf` prints views per version. To pin a look, edit the champion in the JSON and set
`"challenger": null` (or `"explore": 0`).

## Plains biome

`engine/godot_elim/plains.gd` builds the meadow in code: noise heightmap terrain (dirt strip under the track,
infield bowl, rolling hills toward the horizon), MultiMesh grass clumps in 16 m tiles with a wind-sway shader and a
46 m visibility range, flower patches, low-poly broadleaf / pine trees, bushes, rocks, hill + mountain layers,
procedural sky with seamless cloud cover, warm sun with shadows, light fog. The track stands on wooden posts and
cross beams. The 2D race composites a backdrop plate rendered once from the same world (`elim_race.plate()`, cached
per genome in `~/.cache/bb-plates` and published in `data/style/plates/`) with slow parallax, blur and dim.
