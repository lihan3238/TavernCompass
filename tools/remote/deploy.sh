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
tar czf - --exclude=__pycache__ taverncompass guides TavernCompass.pyw run.bat run-console.bat README.md LICENSE \
    | ssh -o BatchMode=yes "$HOST" 'cd /d "%USERPROFILE%" & (if not exist TavernCompass mkdir TavernCompass) & (if exist TavernCompass\taverncompass rmdir /s /q TavernCompass\taverncompass) & (if exist TavernCompass\guides rmdir /s /q TavernCompass\guides) & tar -xzf - -C TavernCompass' 2>&1 | quiet
ssh -o BatchMode=yes "$HOST" 'if not exist "%USERPROFILE%\TavernCompass\taverncompass\app.py" exit 1' >/dev/null 2>&1 \
    || { echo "package did not arrive on $HOST" >&2; exit 1; }
# The combat simulator (sim/, built with: cd sim && cargo build --release --target x86_64-pc-windows-gnu).
# A running copy locks the file: stop it (only bgsim.exe); the overlay starts it again when needed.
sim_exe=sim/target/x86_64-pc-windows-gnu/release/bgsim.exe
if [[ -f "$sim_exe" ]]; then
    there=$(ssh -o BatchMode=yes "$HOST" 'certutil -hashfile "%USERPROFILE%\TavernCompass\bgsim.exe" SHA256' 2>/dev/null \
            | tr -d '\r ' | grep -E '^[0-9a-fA-F]{64}$' | tr 'A-F' 'a-f' || true)
    if [[ "$there" != "$(sha256sum "$sim_exe" | cut -c1-64)" ]]; then
        ssh -o BatchMode=yes "$HOST" 'taskkill /im bgsim.exe /f' >/dev/null 2>&1 || true
        scp -q -o BatchMode=yes "$sim_exe" sim/NOTICE.txt "$HOST:TavernCompass/" 2>&1 | quiet
    fi
fi
echo "deployed to $HOST:%USERPROFILE%\\TavernCompass"
if [[ "${1:-}" == "--restart" ]]; then
    enc=$(iconv -f utf-8 -t utf-16le tools/remote/restart.ps1 | base64 -w0)
    ssh -o BatchMode=yes "$HOST" "powershell -NoProfile -NonInteractive -EncodedCommand $enc" 2>&1 | quiet | grep -av "CLIXML\|<Objs"
fi
