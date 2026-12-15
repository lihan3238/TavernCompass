#!/bin/bash
# Dev check after a game on $TC_HOST: fetch the newest log's GameState lines, HDT's results and
# the overlay trace; compare tracker vs hslog vs HDT. Work files go to $OUT (default: a temp dir).
set -euo pipefail
cd "$(dirname "$0")/../.."
HOST=${TC_HOST:?set TC_HOST to the ssh alias of the Windows machine (see tools/remote/README.md)}
OUT=${OUT:-$(mktemp -d)}
VENV=${VENV:-.venv-oracle}  # uv venv .venv-oracle && uv pip install --python .venv-oracle/bin/python hslog==1.20.0 hearthstone==9.24.0
q() { grep -av -i "post-quantum\|store now\|openssh.com/pq" || true; }
if [[ $HOST == local ]]; then  # the Windows this WSL runs on
    . tools/remote/local.sh
    python3 tools/remote/extract.py "$OUT/log.gz" "/mnt/c/Program Files (x86)/Hearthstone/Logs"
    appdata=$(win_env APPDATA)
    cp "$appdata/HearthstoneDeckTracker/BgsLastGames.xml" "$OUT/hdt.xml" 2>/dev/null || true
    cp "$appdata/TavernCompass/trace.jsonl" "$appdata/TavernCompass/error.log" "$OUT/" 2>/dev/null || true
else
    scp -q -o BatchMode=yes tools/remote/extract.py "$HOST":TavernCompass/extract.py 2>&1 | q
    ssh -o BatchMode=yes "$HOST" 'cd /d %USERPROFILE%\TavernCompass && python -X utf8 extract.py %TEMP%\bgx.gz' 2>&1 | q
    scp -q -o BatchMode=yes "$HOST":AppData/Local/Temp/bgx.gz "$OUT/log.gz" 2>&1 | q
    scp -q -o BatchMode=yes "$HOST":AppData/Roaming/HearthstoneDeckTracker/BgsLastGames.xml "$OUT/hdt.xml" 2>&1 | q
    scp -q -o BatchMode=yes "$HOST":AppData/Roaming/TavernCompass/trace.jsonl "$OUT/trace.jsonl" 2>&1 | q || true
    scp -q -o BatchMode=yes "$HOST":AppData/Roaming/TavernCompass/error.log "$OUT/error.log" 2>&1 | q || true
fi
zcat "$OUT/log.gz" | tail -n +2 > "$OUT/Power.log"
"$VENV/bin/python" tools/oracle_hslog.py "$OUT/Power.log" > "$OUT/oracle.json" 2> "$OUT/oracle.err" || { echo "hslog failed:"; tail -3 "$OUT/oracle.err"; echo '[]' > "$OUT/oracle.json"; }
rm -f "$OUT/Power.log"
python3 tools/compare.py "$OUT/log.gz" "$OUT/oracle.json" "$OUT/hdt.xml" "$OUT/trace.jsonl" || true
echo "--- overlay behaviour (tools/review.py)"
python3 tools/review.py "$OUT/trace.jsonl" || true
if [[ -x sim/target/release/bgsim ]]; then  # cd sim && cargo build --release
    echo "--- simulator vs the real combats of this log (tools/simeval.py)"
    python3 tools/simeval.py --exe sim/target/release/bgsim "$OUT/log.gz" 2>&1 | grep -E "miss|fights:" || true
fi
# Refresh odds (taverncompass/pool.py) against every shop seen so far: draws pile up outside the repo.
DRAWS=${DRAWS:-$HOME/.local/share/taverncompass/pool-draws.jsonl}
mkdir -p "$(dirname "$DRAWS")"
echo "--- refresh odds vs the shops of every game so far (tools/pooleval.py, $DRAWS)"
python3 tools/pooleval.py "$OUT/log.gz" --append "$DRAWS" --report "$DRAWS" 2>&1 | grep -vE "^  (1|2|8|12|20)%-" || true
if [[ -s "$OUT/error.log" ]]; then echo "--- error.log (last 20 lines)"; tail -20 "$OUT/error.log"; fi
echo "work files: $OUT"
