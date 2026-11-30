param(
    [Parameter(Mandatory = $true)]
    [string] $PayloadDirectory,
    [Parameter(Mandatory = $true)]
    [ValidateSet("x64", "arm64")]
    [string] $Architecture,
    [Parameter(Mandatory = $true)]
    [string] $OutputDirectory
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$payload = (Resolve-Path -LiteralPath $PayloadDirectory).Path
$output = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputDirectory)
$configuration = Join-Path $output "windows-package-$Architecture"
Push-Location $projectRoot
try {
    $name = (bash ./scripts/release-asset.sh name "windows-$Architecture-msi").Trim()
    if ($LASTEXITCODE -ne 0) {
        throw "Could not resolve the Windows installer release asset name."
    }
    cmake -S (Join-Path $projectRoot "cmake/windows-installer") -B $configuration -G Ninja `
        "-DDYNLEX_WINDOWS_STAGE=$payload" "-DDYNLEX_WINDOWS_ARCHITECTURE=$Architecture" | Out-Host
    if ($LASTEXITCODE -ne 0) {
        throw "Could not configure Windows installer packaging."
    }
    cpack --config (Join-Path $configuration "CPackConfig.cmake") -G WIX -B $output `
        -D "CPACK_PACKAGE_FILE_NAME=$([IO.Path]::GetFileNameWithoutExtension($name))" | Out-Host
    if ($LASTEXITCODE -ne 0) {
        $log = Join-Path $output "_CPack_Packages/win64/WIX/wix.log"
        if (Test-Path -LiteralPath $log) {
            Get-Content -LiteralPath $log | Out-Host
        }
        throw "Could not build the Windows installer."
    }
    $package = Join-Path $output $name
    & (Join-Path $PSScriptRoot "verify-windows-installer-payload.ps1") `
        -Path $package -PayloadDirectory $payload
    Write-Output $package
} finally {
    Pop-Location
}
