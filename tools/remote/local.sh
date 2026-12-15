# Sourced by the scripts here when TC_HOST=local: the Windows this WSL runs on, reached without SSH
# (WSL starts Windows programs in the desktop session; they need their full path when the Windows
# PATH is not appended).
WIN=/mnt/c/Windows/System32
PS="$WIN/WindowsPowerShell/v1.0/powershell.exe"
# WSL path of a Windows folder named by an environment variable: win_env APPDATA
win_env() { wslpath "$(cd /mnt/c && "$WIN/cmd.exe" /c "echo %$1%" | tr -d '\r')"; }
# Run a PowerShell script file here (prefix: PowerShell lines put before it)
win_ps() {
    local enc; enc=$( { printf '%s\n' "${2:-}"; cat "$1"; } | iconv -f utf-8 -t utf-16le | base64 -w0)
    (cd /mnt/c && "$PS" -NoProfile -NonInteractive -EncodedCommand "$enc") | tr -d '\r'  # a Windows cwd for it
}
