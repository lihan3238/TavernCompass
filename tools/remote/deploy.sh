#!/bin/bash
# Put the app on the Windows machine $TC_HOST (the copy there is disposable; this repo is the source).
#   tools/remote/deploy.sh            copy files
#   tools/remote/deploy.sh --restart  copy files and restart the overlay in the desktop session
#   tools/remote/deploy.sh ... --now  even while a game is being played
# All of it goes to a folder of its own (.next) first, and is put in place there once it is whole: a link that breaks
# leaves the copy as it was. A slow link is fine: one compressed stream without bytecode caches, and the
# simulator and the network only when they differ from the copies there.
set -euo pipefail
cd "$(dirname "$0")/../.."
HOST=${TC_HOST:?set TC_HOST to the ssh alias of the Windows machine (see tools/remote/README.md)}
restart= now=
for a in "$@"; do case $a in --restart) restart=1 ;; --now) now=1 ;; *) echo "what is $a?" >&2; exit 2 ;; esac; done
quiet() { grep -av -i "post-quantum\|store now\|openssh.com/pq\|CLIXML\|<Objs" || true; }
if [[ $HOST == local ]]; then
    . tools/remote/local.sh
    run() { win_ps "tools/remote/$1" "${2:-}" | quiet; }
else
    there() { ssh -o BatchMode=yes "$HOST" "$@"; }
    run() {  # copied, not sent encoded on the command line: cmd.exe takes 8191 characters at most
        scp -q -o BatchMode=yes "tools/remote/$1" "$HOST:AppData/Local/Temp/tc-$1" 2>&1 | quiet
        there "powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -File \"%TEMP%\\tc-$1\" & del \"%TEMP%\\tc-$1\"" 2>&1 | quiet
    }
fi
if [[ -z $now && $(run playing.ps1) == *playing* ]]; then
    echo "a game is being played on $HOST: between two games, or with --now" >&2; exit 1
fi

# The package. A deployed build is newer than any release so far, so the updater leaves it alone.
stage=$(mktemp -d) && trap 'rm -rf "$stage"' EXIT
tar cf - --exclude=__pycache__ taverncompass guides TavernCompass.pyw run-console.bat README.md LICENSE | tar xf - -C "$stage"
date -u +%Y%m%d.%H%M > "$stage/BUILD"
sim_exe=sim/target/x86_64-pc-windows-gnu/release/bgsim.exe
(cd sim && cargo build --release --target x86_64-pc-windows-gnu 2>&1 | tail -1)  # nothing to do when it is up to date
# The advisor's network (ai/tcai/export.py), when there is one. TC_NET names another file: a network
# on trial in this copy only (tools/release.py ships ai/advisor.safetensors to every player).
net=${TC_NET:-ai/advisor.safetensors}
[[ -z ${TC_NET:-} || -f $net ]] || { echo "no network at $net" >&2; exit 1; }
sum() { sha256sum "$1" | cut -c1-64; }
if [[ $HOST == local ]]; then
    dest="$(win_env USERPROFILE)/TavernCompass"
    has() { [[ -f "$dest/$1" ]] && sum "$dest/$1" || true; }
else
    has() { there "certutil -hashfile \"%USERPROFILE%\\TavernCompass\\$1\" SHA256" 2>/dev/null | tr -d '\r ' | grep -E '^[0-9a-fA-F]{64}$' | tr 'A-F' 'a-f' || true; }
fi
if [[ -f $sim_exe && $(has bgsim.exe) != $(sum "$sim_exe") ]]; then cp "$sim_exe" sim/NOTICE.txt "$stage/"; fi
if [[ -f $net && $(has advisor.safetensors) != $(sum "$net") ]]; then cp "$net" "$stage/advisor.safetensors"; fi  # the name the overlay loads
n=$(find "$stage" -type f | wc -l) && echo "$n" > "$stage/.count"

if [[ $HOST == local ]]; then
    mkdir -p "$dest" && rm -rf "$dest/.next" && cp -r "$stage" "$dest/.next"
else
    tar czf - -C "$stage" . | there 'cd /d "%USERPROFILE%" & (if not exist TavernCompass mkdir TavernCompass) & cd TavernCompass & (if exist .next rmdir /s /q .next) & mkdir .next & tar -xzf - -C .next' 2>&1 | quiet
fi
[[ $(run swap.ps1) == *swapped* ]] || { echo "the package did not arrive whole on $HOST: the copy there is as it was" >&2; exit 1; }
echo "deployed to $HOST:%USERPROFILE%\\TavernCompass"
if [[ -n $restart ]]; then
    if [[ $HOST == local ]]; then run restart.ps1 '$local = $true'; else run restart.ps1; fi
fi
