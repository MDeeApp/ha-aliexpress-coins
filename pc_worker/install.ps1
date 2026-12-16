# Installs the AliExpress Coins worker on this Windows computer and starts it.
# Run in an administrator PowerShell, from this folder:  .\install.ps1
# Running it again updates the packages and the scheduled task.
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$taskName = "AliExpress Coins Worker"

if (-not (Test-Path "$here\config.json")) {
    Copy-Item "$here\config.example.json" "$here\config.json"
    Write-Host "Created config.json: fill in mqtt and setup_code, save, and run .\install.ps1 again."
    notepad "$here\config.json"
    exit 1
}

if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    Write-Host "git not found: the worker needs it to keep itself up to date. Install it (winget install Git.Git), open a new PowerShell and run .\install.ps1 again."
    exit 1
}

$python = (& py -3 -c "import sys; print(sys.executable)").Trim()
Write-Host "Python: $python"
& $python -m pip install --upgrade -r "$here\requirements.txt"
& $python -m playwright install chromium

Write-Host "`nTesting MQTT and the add-on..."
& $python "$here\worker.py" check

# Runs at boot, before anyone logs in, as this user without storing the password (S4U).
$action = New-ScheduledTaskAction -Execute $python -Argument "`"$here\worker.py`"" -WorkingDirectory $here
$trigger = New-ScheduledTaskTrigger -AtStartup
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType S4U -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 5 `
    -RestartInterval (New-TimeSpan -Minutes 1) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Principal $principal `
    -Settings $settings -Force | Out-Null
Stop-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
Start-ScheduledTask -TaskName $taskName
Write-Host "`nScheduled task '$taskName' installed and started. Log: $env:LOCALAPPDATA\aliexpress_coins\worker.log"
