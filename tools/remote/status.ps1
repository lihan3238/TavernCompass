# One-line status for the dev monitor: HDT game records, overlay trace and health. Small files only.
$ProgressPreference = 'SilentlyContinue'
$h = "$env:APPDATA\HearthstoneDeckTracker"; $d = "$env:APPDATA\TavernCompass"
$o = [ordered]@{}
$starts = @(Select-String -Path "$h\Logs\hdt_log.txt" -Pattern '--- Game start ---' -SimpleMatch -ErrorAction SilentlyContinue)
$o.hdt_starts = $starts.Count
$o.hdt_last_start = if ($starts) { ($starts[-1].Line -split '\|')[0] } else { '' }
try {
    $x = [xml](Get-Content "$h\BgsLastGames.xml" -Raw -Encoding UTF8)
    $g = @($x.BgsLastGames.Game)[-1]
    $o.hdt_end = $g.EndTime; $o.hdt_hero = $g.Hero; $o.hdt_place = $g.Placemenent; $o.hdt_rating = "$($g.Rating)->$($g.RatingAfter)"
} catch { $o.hdt_end = 'err' }
$t = @(Get-Content "$d\trace.jsonl" -Encoding UTF8 -ErrorAction SilentlyContinue)
$o.tr_lines = $t.Count
$live = @($t | Where-Object { $_ -match '"live": true' })
# games whose hero panel was shown (it can be traced under the event that came first in its batch)
$o.tr_heroes = @($live | Where-Object { $_ -match '"kind": "heroes"' } | ForEach-Object { if ($_ -match '"seed": "(\d+)"') { $Matches[1] } } | Sort-Object -Unique).Count
$ends = @($live | Where-Object { $_ -match '"event": "GameEnded"' })
$o.tr_ends = $ends.Count
$lastEnd = $ends | Select-Object -Last 1
# the game's own row comes first; the session's earlier games are listed under it
$o.tr_last_place = if ($lastEnd -match '对局中断') { 'interrupted' } elseif ($lastEnd -match '第 (\d+) 名') { $Matches[1] } else { '' }
$o.err_bytes = if (Test-Path "$d\error.log") { (Get-Item "$d\error.log").Length } else { 0 }
$procs = @(Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | Where-Object { $_.CommandLine -match 'TavernCompass' -and $_.CommandLine -notmatch '--fix-logs' })
# Following Hearthstone, the overlay runs with --now and the waiter without; with following off there is no waiter
$follow = -not ((Get-Content "$d\config.json" -Raw -ErrorAction SilentlyContinue) -match '"follow_hearthstone":\s*false')
$ov = @($procs | Where-Object { -not $follow -or $_.CommandLine -match '\s--now(\s|$)' })
$wt = @($procs | Where-Object { $follow -and $_.CommandLine -notmatch '\s--now(\s|$)' })
$o.overlay = if ($ov) { "up:$($ov[0].ProcessId)" } else { 'down' }
$o.waiter = if ($wt) { "up:$($wt[0].ProcessId)" } elseif ($follow) { 'down' } else { 'off' }
$o.hs = if (Get-Process Hearthstone -ErrorAction SilentlyContinue) { 'up' } else { 'down' }
$o.hdt = if (Get-Process HearthstoneDeckTracker -ErrorAction SilentlyContinue) { 'up' } else { 'down' }
($o.GetEnumerator() | ForEach-Object { "$($_.Key)=$($_.Value -replace '\s','_')" }) -join ' '
