# Run only on a disposable GitHub-hosted Windows runner.
$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_ENVIRONMENT -ne 'github-hosted') {
    throw 'Requires a disposable hosted runner.'
}
$dir = New-Item -ItemType Directory -Path "$env:RUNNER_TEMP\collector smoke"
Copy-Item -Path agent.py,install.ps1,config.example.json -Destination $dir
Push-Location -LiteralPath $dir.FullName
try {
    New-Item -ItemType File -Path requirements.txt
    @'
import sys
import time
from pathlib import Path

marker = Path(__file__).with_name("started")
if len(sys.argv) == 1:
    marker.touch()
    time.sleep(120)
elif sys.argv[1] == "--wait-ready":
    for _ in range(15):
        if marker.exists():
            marker.unlink()
            break
        time.sleep(1)
    else:
        sys.exit("Background process did not start")
else:
    with open("calls.txt", "a") as output:
        print(sys.argv[1], file=output)
'@ | Set-Content -Encoding ASCII collect.py
    try { .\install.ps1 } catch {
        if ($_.Exception.Message -notlike 'Edit config.json*') { throw }
    }
    if (!(Test-Path config.json)) { throw 'Missing template' }
    Set-Content -Encoding ASCII config.json '{"test":true}'
    .\install.ps1
    .\install.ps1 -Login
    if ((Get-Content config.json) -ne '{"test":true}') { throw 'Overwrote config' }
    if (((Get-Content calls.txt) -join ',') -ne '--ensure-login,--check,--login,--check') {
        throw 'Incorrect pairing or validation'
    }
} finally {
    if (Test-Path .venv\Scripts\python.exe) {
        .\.venv\Scripts\python.exe agent.py remove
        if ($LASTEXITCODE) { throw 'Removal failed' }
    }
    Pop-Location
}
$name = 'local.skill-collector-' + [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
if (Get-ScheduledTask -TaskPath '\' | Where-Object TaskName -eq $name) { throw 'Task still registered' }
