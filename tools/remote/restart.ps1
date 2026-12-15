# Restart the overlay in the logged-on user's desktop session (run over SSH).
$ProgressPreference = 'SilentlyContinue'
$dir = "$env:USERPROFILE\TavernCompass"
$data = "$env:APPDATA\TavernCompass"
$py = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
if (-not $py) { $py = 'C:\Program Files\Python312\pythonw.exe' }  # python.org's default for 3.12
New-Item -ItemType Directory -Force $data | Out-Null
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | Where-Object { $_.CommandLine -match 'TavernCompass' } | ForEach-Object { Stop-Process -Id $_.ProcessId -ErrorAction SilentlyContinue }
if (-not (Get-ScheduledTask -TaskName 'TavernCompass' -ErrorAction SilentlyContinue)) {
    $p = New-ScheduledTaskPrincipal -UserId "$env:COMPUTERNAME\$env:USERNAME" -LogonType Interactive
    $a = New-ScheduledTaskAction -Execute $py -Argument "`"$dir\TavernCompass.pyw`" --trace `"$data\trace.jsonl`"" -WorkingDirectory $dir
    $s = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName 'TavernCompass' -Action $a -Principal $p -Settings $s -Force | Out-Null
}
$errLog = "$data\error.log"
Start-Sleep -Milliseconds 500
if (Test-Path $errLog) { Move-Item -Force $errLog "$data\error.prev.log" -ErrorAction SilentlyContinue }  # keep one previous run
$errBefore = if (Test-Path $errLog) { (Get-Item $errLog).Length } else { 0 }
Start-ScheduledTask -TaskName 'TavernCompass'
Start-Sleep -Seconds 5
$proc = Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | Where-Object { $_.CommandLine -match 'TavernCompass' }
if ($proc) { "overlay running pid=$($proc.ProcessId) session=$($proc.SessionId)" } else { "overlay NOT running" }
if ((Test-Path $errLog) -and (Get-Item $errLog).Length -gt $errBefore) {
    "new in error.log:"
    $fs = [IO.File]::Open($errLog, 'Open', 'Read', 'ReadWrite'); $fs.Seek($errBefore, 'Begin') | Out-Null
    (New-Object IO.StreamReader($fs, [Text.Encoding]::UTF8)).ReadToEnd(); $fs.Close()
}
