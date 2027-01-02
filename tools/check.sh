#!/bin/bash
# Run the checks that what has changed since a commit (default: HEAD, so what is not committed yet) calls for,
# side by side, and say in one line each how they went:
#   tools/check.sh [COMMIT] [--all]
# The logs of those that failed are printed; what no program can check is in AGENTS.md.
cd "$(dirname "$0")/.." || exit 1
since=HEAD all=
for a in "$@"; do [ "$a" = --all ] && all=1 || since=$a; done
changed=$( { git diff --name-only "$since"; git ls-files --others --exclude-standard; } | sort -u)
touches() { [ -n "$all" ] || grep -qE "$1" <<< "$changed"; }
logs=$(mktemp -d) && trap 'rm -rf "$logs"' EXIT

check() {  # NAME COMMAND...
  local name=$1 t=$SECONDS; shift
  if nice "$@" > "$logs/$name" 2>&1; then
    echo "ok      $name  $((SECONDS - t)) s"
  else
    touch "$logs/failed"
    echo "FAILED  $name  $((SECONDS - t)) s"
    grep -vE '^(\.+|test .* ok|)$' "$logs/$name" | tail -80 | sed 's/^/        /'
  fi
}
cargo_in() { (cd "$1" && shift && cargo "$@"); }
one_test_file() { local o; o=$(python3 -W ignore -m unittest "$1" 2>&1) || { echo "$1"; tail -25 <<< "$o"; return 1; }; }  # silent when it passes
each_test_file() { ls tests/test_*.py | sed 's#/#.#; s/\.py$//' | xargs -P 8 -I{} bash -c 'one_test_file {}'; }
web() { cd node/web && pnpm build && pnpm check && pnpm lint; }  # the build goes to node/compassnode/static: commit it too
export -f cargo_in one_test_file each_test_file web

# The overlay's tests play with bgsim: it comes first.
rules='^(engine/|sim/|taverncompass/data/bg_cards\.json)'
if touches "$rules" || [ ! -x sim/target/release/bgsim ]; then
  check "build-sim" bash -c 'cargo_in sim build --release'
  [ -e "$logs/failed" ] && exit 1
fi
check "python-tests" bash -c each_test_file &
check "pyflakes" python3 -m pyflakes taverncompass tests node/compassnode node/nodetests tools/*.py tools/remote/*.py ai/tcai/*.py &
if touches '^(node/|taverncompass/(share\.py|commons/))'; then
  check "node-tests" env PYTHONPATH=. node/.venv/bin/python -W ignore -m unittest discover -s node/nodetests -t node &
fi
touches '^node/web/' && check "web" bash -c web &
if touches "$rules"; then
  # The tests without optimization: built again in seconds, not a minute, and an overflow is an error.
  (check "engine-tests" bash -c 'cargo_in engine test --no-fail-fast'
   check "random-cards" env HSBG_RULES= bash -c 'cargo_in engine run --release --example fuzz -- 1000 && cargo_in engine run --release --example probe -- 20'
   check "older-rules" bash -c 'for r in $(grep -oE "\"rules\":\"[0-9]+\"" engine/data/history.json | tr -dc "0-9\n"); do HSBG_RULES=$r cargo_in engine run --release --example fuzz -- 200 || exit 1; done'
   check "sim-tests" bash -c 'cargo_in sim test --no-fail-fast') &
  (check "build-meet" bash -c 'cargo_in sim build --release --example meet'
   if [ -d "$HOME/.local/share/taverncompass/games" ]; then
     check "real-options" python3 tools/optioncheck.py
     check "real-fights" python3 tools/enginecheck.py --show 3
     check "real-offers" python3 tools/offercheck.py --show 3
     check "real-random" python3 tools/randomcheck.py
     check "real-seen" python3 tools/seencheck.py
     tail -n 40 "$logs"/real-* 2> /dev/null
   fi) &
fi
touches "$rules|^ai/arena/" && check "build-arena" bash -c 'cargo_in ai/arena build --release' &
wait
[ ! -e "$logs/failed" ]
