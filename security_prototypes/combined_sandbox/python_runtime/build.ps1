param([string]$OutputPath = "$PSScriptRoot\build\PythonRuntimeLauncher.exe")
$ErrorActionPreference = 'Stop'
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $compiler -PathType Leaf)) { throw 'The .NET Framework x64 C# compiler is required; nothing will be installed.' }
$outDir = Split-Path -Parent $OutputPath
New-Item -ItemType Directory -Force -Path $outDir | Out-Null
& $compiler /nologo /target:exe /platform:x64 "/out:$OutputPath" "$PSScriptRoot\launcher\PythonRuntimeLauncher.cs"
if ($LASTEXITCODE -ne 0) { throw "Launcher build failed with exit code $LASTEXITCODE" }
Write-Output "Built $OutputPath"
