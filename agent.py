"""Install or remove the current user's macOS LaunchAgent or Windows scheduled task."""
import argparse
import os
import plistlib
import subprocess
import sys
from pathlib import Path

LABEL = "local.skill-collector"
HERE = Path(__file__).resolve().parent
PLIST = Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")


def windows(action):
    # Keep user-controlled paths out of PowerShell source and quote the script argument.
    python = Path(sys.executable).with_name("pythonw.exe")
    if action == "install" and not python.is_file():
        raise SystemExit("Missing pythonw.exe in the Python environment")
    script = r"""
$ErrorActionPreference = 'Stop'
$user = [Security.Principal.WindowsIdentity]::GetCurrent()
$name = 'local.skill-collector-' + $user.User.Value
$existing = Get-ScheduledTask -TaskPath '\' | Where-Object TaskName -eq $name
if ($existing) {
    Stop-ScheduledTask -InputObject $existing
    if ($env:COLLECT_ACTION -eq 'remove') {
        Unregister-ScheduledTask -InputObject $existing -Confirm:$false
    }
}
if ($env:COLLECT_ACTION -eq 'install') {
    $action = New-ScheduledTaskAction -Execute $env:COLLECT_EXE -Argument ('"' + $env:COLLECT_SCRIPT + '"')
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $user.Name
    $principal = New-ScheduledTaskPrincipal -UserId $user.Name -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew `
        -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
    Register-ScheduledTask -Force -TaskName $name -Action $action -Trigger $trigger -Principal $principal -Settings $settings
    Start-ScheduledTask -TaskName $name
    for ($attempt = 0; $attempt -lt 15; $attempt++) {
        Start-Sleep -Seconds 1
        if ((Get-ScheduledTask -TaskPath '\' -TaskName $name).State -eq 'Running') {
            Write-Output 'state = running'
            return
        }
    }
    throw 'Task failed to start. Check ~/.codex/skill-collector/collector.log and Task Scheduler.'
}
"""
    subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                   env=dict(os.environ, COLLECT_ACTION=action, COLLECT_EXE=str(python),
                            COLLECT_SCRIPT=str(HERE / "collect.py")), check=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["install", "remove"])
    args = parser.parse_args()
    if args.action == "install" and not (HERE / "config.json").exists():
        parser.error("Missing config.json")
    if args.action == "install":
        subprocess.run([sys.executable, str(HERE / "collect.py"), "--check"], check=True)
    if sys.platform == "win32":
        windows(args.action)
        return
    if sys.platform != "darwin":
        parser.error("Supported systems: macOS, Windows")
    target = f"gui/{os.getuid()}"
    if PLIST.exists():
        subprocess.run(["launchctl", "bootout", target + "/" + LABEL], check=False)
        PLIST.unlink()
    if args.action == "remove":
        return
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    logs = Path.home() / "Library/Logs"
    logs.mkdir(exist_ok=True)
    PLIST.write_bytes(plistlib.dumps(dict(
        Label=LABEL, ProgramArguments=[sys.executable, str(HERE / "collect.py")],
        RunAtLoad=True, KeepAlive=True, ThrottleInterval=60,
        StandardErrorPath=str(logs / (LABEL + ".log")),
    )))
    subprocess.run(["launchctl", "bootstrap", target, str(PLIST)], check=True)


if __name__ == "__main__":
    main()
