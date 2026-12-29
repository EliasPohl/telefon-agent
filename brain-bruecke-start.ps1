# Verbindet Nami (Container auf diesem PC, compose.zuhause.yaml) mit dem Brain-Motor auf demselben PC.
#   .\brain-bruecke-start.ps1            bei jeder Windows-Anmeldung starten und jetzt gleich
#   .\brain-bruecke-start.ps1 -Stopp     anhalten und Autostart entfernen
# Der Container muss dafuer nicht neu starten. Log: brain-bruecke.log (keine Inhalte, nur Fehlerarten)
param([switch]$Stopp, [switch]$Lauf)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$name = 'Nami Brain-Bruecke'

if ($Lauf) {  # Aufruf durch die Aufgabenplanung
    cmd.exe /c ".venv\Scripts\python.exe -m brain_bruecke lokal . > brain-bruecke.log 2>&1"
    return
}

if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
    Stop-ScheduledTask -TaskName $name
    if ($Stopp) { Unregister-ScheduledTask -TaskName $name -Confirm:$false }
}
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -match '-m brain_bruecke lokal' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
if ($Stopp) { Write-Host 'Bruecke angehalten, Autostart entfernt.'; return }

$aktion = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -WindowStyle Hidden -File `"$PSCommandPath`" -Lauf"
$ausloeser = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$regeln = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $name -Action $aktion -Trigger $ausloeser -Settings $regeln -Force | Out-Null
Start-ScheduledTask -TaskName $name

foreach ($i in 1..30) {
    Start-Sleep 1
    try { $g = Invoke-RestMethod -Uri 'http://127.0.0.1:8080/gesund' -TimeoutSec 3 } catch { continue }
    if ($g.brain_verbunden) { Write-Host 'Brain verbunden.'; return }
}
Write-Host 'Noch nicht verbunden. Siehe brain-bruecke.log; laeuft Nami (nami-telefon-start.ps1)?'
