param([string]$OutputPath = "$PSScriptRoot\dist\win-x64\AppContainerLauncher.exe")
$ErrorActionPreference = 'Stop'

$compilerCandidates = @(
    (Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'),
    (Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319\csc.exe')
)
$compiler = $compilerCandidates | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
if (-not $compiler) {
    throw 'The .NET Framework C# compiler is unavailable. End users should use the prebuilt win-x64 artifact; do not install a compiler as part of normal setup.'
}

$outputDirectory = Split-Path -Parent $OutputPath
New-Item -ItemType Directory -Force -Path $outputDirectory | Out-Null
& $compiler /nologo /target:exe /platform:x64 "/out:$OutputPath" "$PSScriptRoot\launcher\AppContainerLauncher.cs"
if ($LASTEXITCODE -ne 0) { throw "C# launcher compilation failed with exit code $LASTEXITCODE" }
Write-Output "Built $OutputPath"
$hash = (Get-FileHash -LiteralPath $OutputPath -Algorithm SHA256).Hash.ToLowerInvariant()
$hashPath = "$OutputPath.sha256"
($hash + '  ' + [IO.Path]::GetFileName($OutputPath)) | Set-Content -LiteralPath $hashPath -NoNewline -Encoding Ascii
Write-Output "SHA-256 $hash"
