#!/bin/bash
# Copy the app to the Windows machine $TC_HOST (the copy there is disposable; this repo is the source).
#   tools/remote/deploy.sh            copy files
#   tools/remote/deploy.sh --restart  copy files and restart the overlay in the desktop session
# A slow link is fine: the package goes as one compressed stream without bytecode caches, and the
# simulator only when it differs from the copy there.
set -euo pipefail
cd "$(dirname "$0")/../.."
HOST=${TC_HOST:?set TC_HOST to the ssh alias of the Windows machine (see tools/remote/README.md)}
quiet() { grep -av -i "post-quantum\|store now\|openssh.com/pq" || true; }
FILES=(taverncompass guides TavernCompass.pyw run-console.bat README.md LICENSE)
# A deployed build is newer than any release so far, so the updater leaves it alone; what it had
# staged or on trial (.update) is dropped, or the launcher would put it back over this copy.
build=$(mktemp -d) && trap 'rm -rf "$build"' EXIT
date -u +%Y%m%d.%H%M > "$build/BUILD"
sim_exe=sim/target/x86_64-pc-windows-gnu/release/bgsim.exe
# The advisor's network (ai/tcai/export.py), when there is one. TC_NET names another file: a network
# on trial in this copy only (tools/release.py ships ai/advisor.safetensors to every player).
net=${TC_NET:-ai/advisor.safetensors}
if [[ $HOST == local ]]; then  # the Windows this WSL runs on: copy directly, start in this desktop session
    . tools/remote/local.sh
    dest="$(win_env USERPROFILE)/TavernCompass"
    mkdir -p "$dest" && rm -rf "$dest/taverncompass" "$dest/guides" "$dest/.update"
    tar cf - --exclude=__pycache__ "${FILES[@]}" -C "$build" BUILD | tar xf - -C "$dest"
    if [[ -f "$sim_exe" ]] && ! cmp -s "$sim_exe" "$dest/bgsim.exe"; then
        (cd /mnt/c && "$WIN/taskkill.exe" /im bgsim.exe /f) >/dev/null 2>&1 || true
        cp "$sim_exe" sim/NOTICE.txt "$dest/"
    fi
    if [[ -f "$net" ]] && ! cmp -s "$net" "$dest/advisor.safetensors"; then
        cp "$net" "$dest/advisor.safetensors"  # the name the overlay loads, whatever TC_NET names
    fi
    echo "deployed to local:%USERPROFILE%\\TavernCompass"
    [[ "${1:-}" == "--restart" ]] && win_ps tools/remote/restart.ps1 '$local = $true' | grep -av "CLIXML\|<Objs"
    exit 0
fi
tar czf - --exclude=__pycache__ "${FILES[@]}" -C "$build" BUILD \
    | ssh -o BatchMode=yes "$HOST" 'cd /d "%USERPROFILE%" & (if not exist TavernCompass mkdir TavernCompass) & (if exist TavernCompass\taverncompass rmdir /s /q TavernCompass\taverncompass) & (if exist TavernCompass\guides rmdir /s /q TavernCompass\guides) & (if exist TavernCompass\.update rmdir /s /q TavernCompass\.update) & tar -xzf - -C TavernCompass' 2>&1 | quiet
ssh -o BatchMode=yes "$HOST" 'if not exist "%USERPROFILE%\TavernCompass\taverncompass\app.py" exit 1' >/dev/null 2>&1 \
    || { echo "package did not arrive on $HOST" >&2; exit 1; }
# The combat simulator (sim/, built with: cd sim && cargo build --release --target x86_64-pc-windows-gnu)
# and the advisor's network, each only when it differs from the copy there.
# A running copy locks the file: stop it (only bgsim.exe); the overlay starts it again when needed.
differs() {
    there=$(ssh -o BatchMode=yes "$HOST" "certutil -hashfile \"%USERPROFILE%\\TavernCompass\\$2\" SHA256" 2>/dev/null \
            | tr -d '\r ' | grep -E '^[0-9a-fA-F]{64}$' | tr 'A-F' 'a-f' || true)
    [[ "$there" != "$(sha256sum "$1" | cut -c1-64)" ]]
}
if [[ -f "$sim_exe" ]] && differs "$sim_exe" bgsim.exe; then
    ssh -o BatchMode=yes "$HOST" 'taskkill /im bgsim.exe /f' >/dev/null 2>&1 || true
    scp -q -o BatchMode=yes "$sim_exe" sim/NOTICE.txt "$HOST:TavernCompass/" 2>&1 | quiet
fi
if [[ -f "$net" ]] && differs "$net" advisor.safetensors; then
    scp -q -o BatchMode=yes "$net" "$HOST:TavernCompass/advisor.safetensors" 2>&1 | quiet
fi
echo "deployed to $HOST:%USERPROFILE%\\TavernCompass"
if [[ "${1:-}" == "--restart" ]]; then
    # Copied, not sent encoded on the command line: cmd.exe takes 8191 characters at most.
    scp -q -o BatchMode=yes tools/remote/restart.ps1 "$HOST:AppData/Local/Temp/tc-restart.ps1" 2>&1 | quiet
    ssh -o BatchMode=yes "$HOST" 'powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "%TEMP%\tc-restart.ps1" & del "%TEMP%\tc-restart.ps1"' \
        2>&1 | quiet | grep -av "CLIXML\|<Objs"
fi
