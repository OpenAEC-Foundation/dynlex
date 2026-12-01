[CmdletBinding(DefaultParameterSetName = 'Install')]
param(
    [Parameter(Mandatory = $true)][string]$RuntimeDirectory,
    [Parameter(Mandatory = $true, ParameterSetName = 'Install')][string]$MsysPrefix,
    [Parameter(Mandatory = $true, ParameterSetName = 'Remove')][switch]$Remove
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$registryPath = 'HKLM:\SOFTWARE\Khronos\Vulkan\Drivers'
$statePath = Join-Path $RuntimeDirectory 'registration.json'
if ($Remove) {
    if (Test-Path $statePath) {
        $state = Get-Content $statePath -Raw | ConvertFrom-Json
        if (Test-Path $registryPath) {
            $key = Get-Item $registryPath
            if ($key.GetValueNames() -contains $state.manifest) {
                Remove-ItemProperty -Path $registryPath -Name $state.manifest
            }
            if (-not $state.registryExisted -and $key.GetValueNames().Count -eq 0 -and $key.GetSubKeyNames().Count -eq 0) {
                Remove-Item $registryPath
            }
        }
    }
    if (Test-Path $RuntimeDirectory) { Remove-Item $RuntimeDirectory -Recurse -Force }
    Write-Host 'Removed the private Vulkan test driver registration.'
    return
}
$manifests = @(Get-ChildItem (Join-Path $MsysPrefix 'share/vulkan/icd.d') -Filter 'lvp_icd.*.json' -File)
if ($manifests.Count -ne 1) { throw 'Expected one native Lavapipe driver manifest in the MSYS2 prefix.' }
$library = Get-Item (Join-Path $MsysPrefix 'bin/vulkan_lvp.dll')
$manifest = Get-Content $manifests[0].FullName -Raw | ConvertFrom-Json
$manifest.ICD.library_path = $library.FullName
if (Test-Path $RuntimeDirectory) { throw 'The private Vulkan test driver directory already exists.' }
New-Item -ItemType Directory -Path $RuntimeDirectory | Out-Null
$manifestPath = Join-Path (Resolve-Path $RuntimeDirectory).Path 'lavapipe.json'
$manifest | ConvertTo-Json -Depth 10 | Set-Content $manifestPath -Encoding utf8NoBOM
@{ manifest = $manifestPath; registryExisted = (Test-Path $registryPath) } |
    ConvertTo-Json | Set-Content $statePath -Encoding utf8NoBOM
# Elevated Windows loader processes ignore driver-selection environment variables.
New-Item -Path $registryPath -Force | Out-Null
New-ItemProperty -Path $registryPath -Name $manifestPath -PropertyType DWord -Value 0 | Out-Null
Write-Host "Registered native Lavapipe test driver $manifestPath"
