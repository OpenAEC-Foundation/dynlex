param(
    [Parameter(Mandatory = $true)]
    [string] $Path,
    [Parameter(Mandatory = $true)]
    [string] $PayloadDirectory
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "windows-installer-database.ps1")

$expected = @(Get-ChildItem -LiteralPath $PayloadDirectory -File -Recurse |
    ForEach-Object { "$($_.Name):$($_.Length)" } | Sort-Object)
if ($expected.Count -eq 0) {
    throw "The staged Windows payload contains no files."
}
$installer = New-Object -ComObject WindowsInstaller.Installer
$database = $null
$view = $null
try {
    $database = Invoke-ComMethod -Object $installer -Name "OpenDatabase" -Arguments @(
        (Resolve-Path -LiteralPath $Path).Path, 0
    )
    $view = Invoke-ComMethod -Object $database -Name "OpenView" -Arguments @(
        "SELECT ``FileName``, ``FileSize`` FROM ``File``"
    )
    Invoke-ComMethod -Object $view -Name "Execute" | Out-Null
    $actual = @(
        while ($null -ne ($record = Invoke-ComMethod -Object $view -Name "Fetch")) {
            try {
                $name = [string](Get-ComProperty -Object $record -Name "StringData" -Arguments @(1))
                $length = [int](Get-ComProperty -Object $record -Name "IntegerData" -Arguments @(2))
                "$($name.Split('|')[-1]):$length"
            } finally {
                [void][Runtime.InteropServices.Marshal]::ReleaseComObject($record)
            }
        }
    )
    if ($actual.Count -ne $expected.Count -or
        @(Compare-Object -ReferenceObject $expected -DifferenceObject ($actual | Sort-Object) `
            -CaseSensitive).Count -ne 0) {
        throw "The MSI file table does not match all $($expected.Count) staged payload files."
    }
    Write-Host "Verified all $($expected.Count) staged files in the Windows installer."
} finally {
    foreach ($object in @($view, $database, $installer)) {
        if ($null -ne $object) {
            [void][Runtime.InteropServices.Marshal]::ReleaseComObject($object)
        }
    }
}
