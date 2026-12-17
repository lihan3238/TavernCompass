#!/bin/bash
# Dev monitor: poll $TC_HOST every 20 s and print one line per change worth acting on.
cd "$(dirname "$0")/../.."
HOST=${TC_HOST:?set TC_HOST to the ssh alias of the Windows machine (see tools/remote/README.md)}
declare -A prev
fails=0
while true; do
    enc=$(iconv -f utf-8 -t utf-16le tools/remote/status.ps1 | base64 -w0)  # re-read: edits apply without a restart
    if [[ $HOST == local ]]; then
        line=$(. tools/remote/local.sh; win_ps tools/remote/status.ps1 2>/dev/null | grep -a "hdt_starts=")
    else
        line=$(timeout 40 ssh -o BatchMode=yes -o ConnectTimeout=10 "$HOST" "powershell -NoProfile -NonInteractive -EncodedCommand $enc" 2>/dev/null | grep -a "hdt_starts=" | tr -d '\r')
    fi
    if [[ -z "$line" ]]; then
        fails=$((fails + 1)); [[ $fails -eq 3 ]] && echo "$(date +%T) SSH_FAIL $HOST unreachable 3x"
        sleep 20; continue
    fi
    [[ $fails -ge 3 ]] && echo "$(date +%T) SSH_BACK"
    fails=0
    declare -A cur=()
    for kv in $line; do cur[${kv%%=*}]=${kv#*=}; done
    if [[ -n "${prev[hdt_starts]:-}" ]]; then
        # HDT's count starts over when HDT restarts: only a rise is a game
        (( ${cur[hdt_starts]:-0} > ${prev[hdt_starts]:-0} )) && echo "$(date +%T) GAME_START hdt=${cur[hdt_last_start]}"
        [[ "${cur[tr_heroes]}" != "${prev[tr_heroes]}" ]] && echo "$(date +%T) OVERLAY_HERO_OFFER"
        [[ "${cur[hdt_end]}" != "${prev[hdt_end]}" ]] && echo "$(date +%T) GAME_END hdt hero=${cur[hdt_hero]} place=${cur[hdt_place]} rating=${cur[hdt_rating]} | overlay_place=${cur[tr_last_place]}"
        [[ "${cur[tr_ends]}" != "${prev[tr_ends]}" && "${cur[hdt_end]}" == "${prev[hdt_end]}" ]] && echo "$(date +%T) OVERLAY_END place=${cur[tr_last_place]}"
        [[ "${cur[err_bytes]}" != "${prev[err_bytes]}" ]] && echo "$(date +%T) OVERLAY_ERROR error.log ${prev[err_bytes]}->${cur[err_bytes]} bytes"
        [[ "${cur[overlay]}" != "${prev[overlay]}" ]] && echo "$(date +%T) OVERLAY_PROC ${prev[overlay]}->${cur[overlay]}"
        [[ "${cur[waiter]:-}" != "${prev[waiter]:-}" ]] && echo "$(date +%T) WAITER_PROC ${prev[waiter]:-}->${cur[waiter]:-}"
        [[ "${cur[hs]}" != "${prev[hs]}" ]] && echo "$(date +%T) HEARTHSTONE ${prev[hs]}->${cur[hs]}"
        [[ "${cur[hdt]:-}" != "${prev[hdt]:-}" ]] && echo "$(date +%T) HDT ${prev[hdt]:-}->${cur[hdt]:-}"
    else
        echo "$(date +%T) WATCH_START $line"
    fi
    for k in "${!cur[@]}"; do prev[$k]=${cur[$k]}; done
    sleep 20
done
