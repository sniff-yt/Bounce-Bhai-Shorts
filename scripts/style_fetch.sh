#!/usr/bin/env bash
# Copy the newest style genomes (+ plains backdrop plates) from the `data` branch over the repo copy in data/style/.
# The daily AI design loop (.github/workflows/style.yml) publishes them there. Any failure keeps the repo copy, and a
# genome file that is not valid JSON is never copied (engine/style.py also clamps every value it reads).
# usage: bash scripts/style_fetch.sh
set -uo pipefail
cd "$(dirname "$0")/.."
mkdir -p data/style/plates
git fetch -q --depth=1 origin data 2>/dev/null || { echo "style: no data branch, using the repo genomes"; exit 0; }
for f in long_cast.json shorts.json log.json; do
  if git show "origin/data:style/$f" > "/tmp/style_$f" 2>/dev/null && python3 -c "import json,sys;json.load(open(sys.argv[1]))" "/tmp/style_$f" 2>/dev/null; then
    cp "/tmp/style_$f" "data/style/$f"
  fi
done
for p in $(git ls-tree --name-only origin/data style/plates/ 2>/dev/null); do
  git show "origin/data:$p" > "data/style/plates/$(basename "$p")" 2>/dev/null || rm -f "data/style/plates/$(basename "$p")"
done
python3 -c "
import json
for k in ('long_cast', 'shorts'):
    try:
        d = json.load(open(f'data/style/{k}.json'))
        print(f'style {k}: champion', d['champion']['version'], '| challenger', (d.get('challenger') or {}).get('version'), '| explore', d.get('explore'))
    except Exception as e:
        print('style', k, 'unreadable:', e)
"
