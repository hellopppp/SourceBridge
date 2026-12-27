[CmdletBinding()]
param(
    [string]$CheckOutput,
    [string]$CheckModel,
    [switch]$ChecksOnly
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$framework = "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319"
$compiler = "$framework\csc.exe"
$wpf = "$framework\WPF"
$flags = @("/nologo", "/optimize+", "/codepage:65001")
$desktop = @("/platform:x64", "/reference:$wpf\PresentationCore.dll",
    "/reference:$wpf\PresentationFramework.dll", "/reference:$wpf\WindowsBase.dll",
    "/reference:System.Web.Extensions.dll", "/reference:System.Windows.Forms.dll",
    "/reference:System.Xaml.dll", "/resource:$PSScriptRoot\windows\Main.xaml,SourceBridge.Main.xaml")
$source = "$PSScriptRoot\windows\Desktop.cs"
$icon = "$PSScriptRoot\windows\Bridge.ico"
if (Test-Path -LiteralPath $icon) { $desktop += "/win32icon:$icon" }
if (-not $ChecksOnly) {
    & $compiler @flags /target:exe /platform:x86 "/out:$PSScriptRoot\CrowbarHost.exe" "$PSScriptRoot\windows\CrowbarHost.cs"
    if ($LASTEXITCODE) { throw "Cannot build the Crowbar host." }
    & $compiler @flags @desktop /target:winexe "/out:$root\Source Bridge.exe" $source
    if ($LASTEXITCODE) { throw "Cannot build the desktop application." }
}
if ($CheckOutput) {
    $dir = (New-Item -ItemType Directory -Force -Path $CheckOutput).FullName
    & $compiler @flags @desktop /target:exe /main:DesktopChecks "/out:$dir\checks.exe" $source "$PSScriptRoot\tests\DesktopChecks.cs"
    if ($LASTEXITCODE) { throw "Cannot build desktop checks." }
    $checkArgs = @($root,$dir)
    if ($CheckModel) { $checkArgs += (Get-Item -LiteralPath $CheckModel).FullName }
    & "$dir\checks.exe" @checkArgs
    if ($LASTEXITCODE) { throw "Desktop checks failed." }
}
