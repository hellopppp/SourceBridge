# Build a release ZIP in dist/ from tracked files plus freshly built executables.
[CmdletBinding()]
param([switch]$SkipBuild)
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
if (-not $SkipBuild) { & "$root\SourceBridge\build.ps1" }

$source = Get-Content -Raw -LiteralPath "$root\SourceBridge\windows\Desktop.cs"
if ($source -notmatch 'AssemblyVersion\("(\d+\.\d+\.\d+)\.\d+"\)') { throw "No version in Desktop.cs." }
$version = $Matches[1]
$name = "SourceBridge-$version"
$stage = "$root\build\package\$name"
if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }

# Tracked files only, so local tools, exports and models cannot reach a release.
$files = @(git -C $root -c core.quotepath=off ls-files)
if ($LASTEXITCODE -or -not $files) { throw "Cannot list tracked files." }
$files = @($files | Where-Object { $_ -notlike ".git*" }) + "Source Bridge.exe", "SourceBridge/CrowbarHost.exe"
foreach ($file in $files) {
    $target = Join-Path $stage $file
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $target) | Out-Null
    Copy-Item -LiteralPath (Join-Path $root $file) -Destination $target
}

$dist = (New-Item -ItemType Directory -Force -Path "$root\dist").FullName
$zip = "$dist\$name.zip"
if (Test-Path -LiteralPath $zip) { Remove-Item -LiteralPath $zip }
Add-Type -AssemblyName System.IO.Compression, System.IO.Compression.FileSystem
# Entries are added by hand because .NET Framework can write backslashes in names.
$archive = [IO.Compression.ZipFile]::Open($zip, "Create")
try {
    foreach ($file in $files) {
        [void][IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
            $archive, (Join-Path $stage $file), "$name/$($file.Replace('\', '/'))")
    }
} finally { $archive.Dispose() }
$hash = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash.ToLowerInvariant()
[IO.File]::WriteAllText("$zip.sha256", "$hash  $name.zip`n")
Write-Host "$zip`n$hash"
