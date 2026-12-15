#!/bin/bash
# Run a local PowerShell script on $TC_HOST (avoids cmd quoting): tools/remote/ps.sh SCRIPT.ps1
# Output is UTF-8 only as far as PowerShell's console encoding allows; prefer ASCII results
# or copy files back with scp for anything in Chinese.
set -euo pipefail
HOST=${TC_HOST:?set TC_HOST to the ssh alias of the Windows machine (see tools/remote/README.md)}
enc=$(iconv -f utf-8 -t utf-16le "$1" | base64 -w0)
timeout "${TMO:-60}" ssh -o BatchMode=yes "$HOST" "powershell -NoProfile -NonInteractive -EncodedCommand $enc" 2>&1 \
    | grep -av -i "CLIXML\|<Objs\|post-quantum\|store now\|openssh.com/pq" || true
