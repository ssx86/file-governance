param([string]$OutDir = "$PSScriptRoot\..\dist", [string]$MakeNSIS = "makensis.exe")
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
$meta = cargo metadata --locked --no-deps --format-version 1 | ConvertFrom-Json
if ($LASTEXITCODE) { throw "cargo metadata" }
$version = $meta.packages[0].version
cargo build --release --locked
if ($LASTEXITCODE) { throw "cargo build" }
$out = [IO.Directory]::CreateDirectory($OutDir).FullName
$stage = [IO.Directory]::CreateDirectory("$out\portable").FullName
$files = @("FileGovernance.exe","file-governance.exe","SKILL.md","README.md","LICENSE")
foreach ($name in $files[0..1]) {
  Copy-Item -LiteralPath "$($meta.target_directory)\release\$name" -Destination $stage
}
Copy-Item -LiteralPath 'skill\file-governance\SKILL.md','README.md','LICENSE' -Destination $stage
$zip = "$out\File-Governance-$version-windows-x64.zip"
Compress-Archive -LiteralPath ($files | ForEach-Object { "$stage\$_" }) -DestinationPath $zip -Force
& $MakeNSIS /V2 /INPUTCHARSET UTF8 "/DVERSION=$version" "/DOUT=$out" "installer\desktop.nsi"
if ($LASTEXITCODE) { throw "NSIS" }
$sums = Get-FileHash -Algorithm SHA256 -LiteralPath "$out\File-Governance-Setup.exe",$zip | ForEach-Object {
  "$($_.Hash.ToLowerInvariant())  $([IO.Path]::GetFileName($_.Path))"
}
$sums | Set-Content -LiteralPath "$out\SHA256SUMS.txt" -Encoding Ascii
$sums
