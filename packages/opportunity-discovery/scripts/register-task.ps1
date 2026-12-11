param(
    [Parameter(Mandatory = $true)]
    [string]$WorkspacePath,
    [Parameter(Mandatory = $true)]
    [string]$PythonPath,
    [string]$TaskName = "Student Workspace - Opportunity Discovery"
)

# Registers a daily Task Scheduler task that runs scripts\run.ps1 for one workspace
# with the app's Python. The app runs this only when the student turns daily
# collection on, and again on launch if the program has moved.
$ErrorActionPreference = "Stop"

$scriptPath = Join-Path $PSScriptRoot "run.ps1"
$workspace = (Resolve-Path -LiteralPath $WorkspacePath).Path
if (-not (Test-Path -LiteralPath $scriptPath)) { throw "missing $scriptPath" }
if (-not (Test-Path -LiteralPath $PythonPath)) { throw "missing $PythonPath" }

$action = New-ScheduledTaskAction `
    -Execute "powershell.exe" `
    -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$scriptPath`" -WorkspacePath `"$workspace`" -PythonPath `"$PythonPath`"" `
    -WorkingDirectory $workspace
$trigger = New-ScheduledTaskTrigger -Daily -At 07:30
$settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Hours 2)

Register-ScheduledTask -TaskName $TaskName `
    -Action $action -Trigger $trigger -Settings $settings -Force `
    -Description "Student Workspace daily opportunity collection for $workspace" | Out-Null

Write-Host "Task '$TaskName' registered (daily 07:30)."
