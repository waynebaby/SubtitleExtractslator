[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$Rid,
    [Parameter(Mandatory = $true)]
    [string]$PackageVersion,
    [string]$Configuration = "Release",
    [string]$OutputRoot = ".\artifacts"
)

$ErrorActionPreference = "Stop"

$python = if (Get-Command python3 -ErrorAction SilentlyContinue) { "python3" } else { "python" }
$packArgs = @((Join-Path $PSScriptRoot "pack_rust.py"), $Rid, $PackageVersion, "--output-root", $OutputRoot)
if ($Configuration -eq "Debug") { $packArgs += "--debug" }
& $python @packArgs
if ($LASTEXITCODE -ne 0) { throw "Rust RID pack failed for $Rid" }
