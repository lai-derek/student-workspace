param(
    [Parameter(Mandatory = $true)]
    [string]$WorkspacePath,
    # The app's Python. By default the one installed beside this script: <app>\python\python.exe.
    [string]$PythonPath = ""
)

# Scheduled-run entry point for opportunity-discovery in a student workspace.
# The Task Scheduler task executes ONLY this script. It runs the command line
# from the app's install and never modifies source rules, code, weights, or
# configuration.
$ErrorActionPreference = "Continue"
# Windows PowerShell 5.1 leaves $PSScriptRoot empty in param() defaults, so the default is set here.
if (-not $PythonPath) { $PythonPath = Join-Path $PSScriptRoot "..\..\..\python\python.exe" }

$workspace = (Resolve-Path -LiteralPath $WorkspacePath).Path
$logsDir = Join-Path $workspace ".student-workspace\opportunity-discovery\logs"
New-Item -ItemType Directory -Force -Path $logsDir | Out-Null
$log = Join-Path $logsDir ("run-" + (Get-Date -Format "yyyyMMdd") + ".log")

Add-Content -Path $log -Value ("=== run start " + (Get-Date -Format o) + " ===")
& $PythonPath -s -B -m opportunity_discovery.cli --quiet --workspace $workspace run *>> $log
$code = $LASTEXITCODE
Add-Content -Path $log -Value ("=== run end " + (Get-Date -Format o) + " exit=$code ===")

# Retain ~14 days of logs
Get-ChildItem -Path $logsDir -Filter "run-*.log" |
    Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-14) } |
    Remove-Item -ErrorAction SilentlyContinue

exit $code
