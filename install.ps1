#requires -Version 5.1
[CmdletBinding()]
param([switch]$Login)

$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT') { throw 'Windows is required.' }

function Invoke-Checked {
    param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program failed (exit $LASTEXITCODE)." }
}

Push-Location -LiteralPath $PSScriptRoot
try {
    if (-not (Test-Path -LiteralPath config.json -PathType Leaf)) {
        [IO.File]::Copy("$PSScriptRoot\config.example.json", "$PSScriptRoot\config.json")
        throw 'Edit config.json with your trusted HTTPS endpoint and skills, then run install.ps1 again.'
    }

    $python = "$PSScriptRoot\.venv\Scripts\python.exe"
    $uv = Get-Command uv.exe -CommandType Application -ErrorAction SilentlyContinue
    if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
        if ($uv) {
            Invoke-Checked $uv.Source @('venv', '--python', '3.13', '.venv')
        } elseif (Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue) {
            Invoke-Checked py.exe @('-3.13', '-m', 'venv', '.venv')
        } elseif (Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue) {
            Invoke-Checked python.exe @('-c', 'import sys; sys.exit(sys.version_info[:2] != (3, 13))')
            Invoke-Checked python.exe @('-m', 'venv', '.venv')
        } else {
            throw 'Install uv or Python 3.13 first.'
        }
    }
    if (-not (Test-Path -LiteralPath '.venv\Scripts\pythonw.exe')) {
        throw 'Missing pythonw.exe. Use a Windows Python installation with GUI support.'
    }
    if ($uv) {
        Invoke-Checked $uv.Source @('pip', 'install', '--python', $python, '-r', 'requirements.txt')
    } else {
        Invoke-Checked $python @('-m', 'pip', 'install', '-r', 'requirements.txt')
    }

    # Restrict inherited access before storing device credentials or queue files.
    $data = [IO.Directory]::CreateDirectory("$HOME\.codex\skill-collector")
    if ($data.Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'The collector data directory must not be a link.'
    }
    $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User
    $acl = [Security.AccessControl.DirectorySecurity]::new()
    $acl.SetAccessRuleProtection($true, $false)
    $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
        $sid, 'FullControl', 'ContainerInherit, ObjectInherit', 'None', 'Allow'))
    Set-Acl -LiteralPath $data.FullName -AclObject $acl

    $mode = if ($Login) { '--login' } else { '--ensure-login' }
    Invoke-Checked $python @('collect.py', $mode)
    Invoke-Checked $python @('agent.py', 'install')
    Invoke-Checked $python @('collect.py', '--wait-ready')
} finally {
    Pop-Location
}
