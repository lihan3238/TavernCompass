# Restart the overlay in the logged-on user's desktop session: over SSH through a scheduled task
# (an SSH session has no desktop), or directly when $local is set (deploy.sh with TC_HOST=local).
# What starts is the waiter (TavernCompass.pyw without --now): it starts the overlay, with the same
# arguments and --now, while Hearthstone runs, and registers itself (with them) to start at logon.
$ProgressPreference = 'SilentlyContinue'
$dir = "$env:USERPROFILE\TavernCompass"
$data = "$env:APPDATA\TavernCompass"
$py = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
if (-not $py) {  # python.org's default for 3.12, then Miniconda's
    $py = @('C:\Program Files\Python312\pythonw.exe', "$env:ProgramData\miniconda3\pythonw.exe", "$env:USERPROFILE\miniconda3\pythonw.exe") |
        Where-Object { Test-Path $_ } | Select-Object -First 1
}
New-Item -ItemType Directory -Force $data | Out-Null
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | Where-Object { $_.CommandLine -match 'TavernCompass' } | ForEach-Object { Stop-Process -Id $_.ProcessId -ErrorAction SilentlyContinue }  # waiter and overlay
$argv = "`"$dir\TavernCompass.pyw`" --trace `"$data\trace.jsonl`""
if (-not $local -and -not (Get-ScheduledTask -TaskName 'TavernCompass' -ErrorAction SilentlyContinue)) {
    $p = New-ScheduledTaskPrincipal -UserId "$env:COMPUTERNAME\$env:USERNAME" -LogonType Interactive
    $a = New-ScheduledTaskAction -Execute $py -Argument $argv -WorkingDirectory $dir
    $s = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName 'TavernCompass' -Action $a -Principal $p -Settings $s -Force | Out-Null
}
$errLog = "$data\error.log"
Start-Sleep -Milliseconds 500
if (Test-Path $errLog) { Move-Item -Force $errLog "$data\error.prev.log" -ErrorAction SilentlyContinue }  # keep one previous run
$errBefore = if (Test-Path $errLog) { (Get-Item $errLog).Length } else { 0 }
if ($local) { Start-Process -FilePath $py -ArgumentList $argv -WorkingDirectory $dir } else { Start-ScheduledTask -TaskName 'TavernCompass' }
Start-Sleep -Seconds 5
$procs = @(Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | Where-Object { $_.CommandLine -match 'TavernCompass' -and $_.CommandLine -notmatch '--fix-logs' })
$follow = -not ((Get-Content "$data\config.json" -Raw -ErrorAction SilentlyContinue) -match '"follow_hearthstone":\s*false')
$ov = @($procs | Where-Object { -not $follow -or $_.CommandLine -match '\s--now(\s|$)' })  # off: no waiter, the start is the overlay
$wt = @($procs | Where-Object { $follow -and $_.CommandLine -notmatch '\s--now(\s|$)' })
if ($follow) { if ($wt) { "waiter running pid=$($wt[0].ProcessId)" } else { "waiter NOT running" } }
if ($ov) { "overlay running pid=$($ov[0].ProcessId) session=$($ov[0].SessionId)" }
elseif ($follow -and -not (Get-Process Hearthstone -ErrorAction SilentlyContinue)) { "overlay not running: the waiter starts it with Hearthstone" }
else { "overlay NOT running" }
if ((Test-Path $errLog) -and (Get-Item $errLog).Length -gt $errBefore) {
    "new in error.log:"
    $fs = [IO.File]::Open($errLog, 'Open', 'Read', 'ReadWrite'); $fs.Seek($errBefore, 'Begin') | Out-Null
    (New-Object IO.StreamReader($fs, [Text.Encoding]::UTF8)).ReadToEnd(); $fs.Close()
}
