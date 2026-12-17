$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$PackageId = 'Newtonsoft.Json'
$PackageVersion = '13.0.4'
$ExpectedSha256 = 'f09081d457405baf35a973fa0c50d6bf272ed683f2568c5a620a49da952f6529'
$ExpectedPackageSize = 2484726L

# NuGet endpoints are defined once here and reused below.
$RegistrationUrl = 'https://api.nuget.org/v3/registration5-gz-semver2/newtonsoft.json/13.0.4.json'
$DownloadUrl = 'https://www.nuget.org/api/v2/package/Newtonsoft.Json/13.0.4'
$OfficialContentUrl = 'https://api.nuget.org/v3-flatcontainer/newtonsoft.json/13.0.4/newtonsoft.json.13.0.4.nupkg'
$CatalogDomainPrefix = 'https://api.nuget.org/'
$Sha256SourceUrl = 'https://cgit.freebsd.org/ports/tree/sysutils/azure-pipelines-agent/distinfo'

function Assert-HttpsHost {
    param(
        [Parameter(Mandatory = $true)][string]$Url,
        [Parameter(Mandatory = $true)][string]$ExpectedHost,
        [Parameter(Mandatory = $true)][string]$Name
    )

    $ParsedUri = [Uri]$Url
    if (-not $ParsedUri.IsAbsoluteUri -or $ParsedUri.Scheme -cne 'https' -or
        $ParsedUri.Host -ine $ExpectedHost -or -not $ParsedUri.IsDefaultPort -or
        -not [string]::IsNullOrEmpty($ParsedUri.UserInfo)) {
        throw "$Name must be an HTTPS URL on $ExpectedHost using the default port."
    }
}

Assert-HttpsHost -Url $RegistrationUrl -ExpectedHost 'api.nuget.org' -Name 'Registration URL'
Assert-HttpsHost -Url $DownloadUrl -ExpectedHost 'www.nuget.org' -Name 'Download URL'
Assert-HttpsHost -Url $OfficialContentUrl -ExpectedHost 'api.nuget.org' -Name 'Package content URL'
Assert-HttpsHost -Url $CatalogDomainPrefix -ExpectedHost 'api.nuget.org' -Name 'Catalog domain prefix'

$PackageRoot = Join-Path $PSScriptRoot 'packages'
$PackagePath = Join-Path $PackageRoot 'Newtonsoft.Json.13.0.4.nupkg'
$PartialPackagePath = Join-Path $PackageRoot 'Newtonsoft.Json.13.0.4.nupkg.partial'
$AssemblyRoot = Join-Path $PackageRoot 'lib\net45'
$AssemblyPath = Join-Path $AssemblyRoot 'Newtonsoft.Json.dll'
$RecordPath = Join-Path $PackageRoot 'Newtonsoft.Json.13.0.4.verification.txt'

# Resolve identity, official package hash, and byte size before downloading.
$Registration = Invoke-RestMethod -Uri $RegistrationUrl -Method Get
if ([string]::IsNullOrWhiteSpace([string]$Registration.packageContent)) {
    throw 'NuGet registration omitted packageContent; stopped before download.'
}
Assert-HttpsHost -Url ([string]$Registration.packageContent) -ExpectedHost 'api.nuget.org' -Name 'Registered package content URL'
if (([Uri]$Registration.packageContent).AbsoluteUri.TrimEnd('/') -ine $OfficialContentUrl.TrimEnd('/')) {
    throw 'NuGet registration packageContent does not match the expected package artifact; stopped before download.'
}

$CatalogUrl = [string]$Registration.catalogEntry
if ([string]::IsNullOrWhiteSpace($CatalogUrl)) {
    throw 'NuGet registration catalogEntry URL is missing; stopped before download.'
}
Assert-HttpsHost -Url $CatalogUrl -ExpectedHost 'api.nuget.org' -Name 'Catalog URL'
$Catalog = Invoke-RestMethod -Uri $CatalogUrl -Method Get
if ($Catalog.id -cne $PackageId -or $Catalog.version -cne $PackageVersion) {
    throw 'NuGet catalog identity or version mismatch; stopped before download.'
}
if ($Catalog.packageHashAlgorithm -cne 'SHA512' -or [string]::IsNullOrWhiteSpace([string]$Catalog.packageHash)) {
    throw 'NuGet catalog SHA-512 metadata is missing or unexpected; stopped before download.'
}
if ([long]$Catalog.packageSize -ne $ExpectedPackageSize) {
    throw "NuGet catalog package size mismatch. Expected=$ExpectedPackageSize Catalog=$($Catalog.packageSize); stopped before download."
}

$ExpectedSha512Base64 = ([string]$Catalog.packageHash).Trim()
try {
    $ExpectedSha512Bytes = [Convert]::FromBase64String($ExpectedSha512Base64)
} catch {
    throw 'NuGet catalog SHA-512 value is not valid Base64; stopped before download.'
}
if ($ExpectedSha512Bytes.Length -ne 64) {
    throw 'NuGet catalog SHA-512 value has an invalid digest length; stopped before download.'
}

New-Item -ItemType Directory -Path $PackageRoot -Force | Out-Null
foreach ($TargetPath in @($PackagePath, $PartialPackagePath, $AssemblyPath, $RecordPath)) {
    if (Test-Path -LiteralPath $TargetPath) {
        throw "Refusing to overwrite existing path: $TargetPath"
    }
}

# Download to a new partial file. No archive access occurs before all integrity checks pass.
Invoke-WebRequest -Uri $DownloadUrl -OutFile $PartialPackagePath
$ActualPackageSize = (Get-Item -LiteralPath $PartialPackagePath).Length
if ($ActualPackageSize -ne $ExpectedPackageSize -or $ActualPackageSize -ne [long]$Catalog.packageSize) {
    throw "Package size mismatch; stopped before extraction. Expected=$ExpectedPackageSize Actual=$ActualPackageSize"
}

$Sha256Provider = [System.Security.Cryptography.SHA256]::Create()
$PackageStream = [System.IO.File]::OpenRead($PartialPackagePath)
try {
    $ActualSha256 = ([System.BitConverter]::ToString($Sha256Provider.ComputeHash($PackageStream))).Replace('-', '').ToLowerInvariant()
} finally {
    $PackageStream.Dispose()
    $Sha256Provider.Dispose()
}
$Sha512Provider = [System.Security.Cryptography.SHA512]::Create()
$PackageStream = [System.IO.File]::OpenRead($PartialPackagePath)
try {
    $ActualSha512Base64 = [Convert]::ToBase64String($Sha512Provider.ComputeHash($PackageStream))
} finally {
    $PackageStream.Dispose()
    $Sha512Provider.Dispose()
}

if ($ActualSha256 -cne $ExpectedSha256) {
    throw "SHA-256 mismatch; stopped before extraction. Expected=$ExpectedSha256 Actual=$ActualSha256"
}
if ($ActualSha512Base64 -cne $ExpectedSha512Base64) {
    throw "Official NuGet SHA-512 mismatch; stopped before extraction. ExpectedBase64=$ExpectedSha512Base64 ActualBase64=$ActualSha512Base64"
}

# Move the verified archive without replacing any existing package file.
[System.IO.File]::Move($PartialPackagePath, $PackagePath)

Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem
$Archive = [System.IO.Compression.ZipFile]::OpenRead($PackagePath)
try {
    $MatchingEntries = @($Archive.Entries | Where-Object { $_.FullName -ceq 'lib/net45/Newtonsoft.Json.dll' })
    if ($MatchingEntries.Count -ne 1) {
        throw "Expected exactly one lib/net45/Newtonsoft.Json.dll entry; found $($MatchingEntries.Count)."
    }

    New-Item -ItemType Directory -Path $AssemblyRoot -Force | Out-Null
    $EntryStream = $MatchingEntries[0].Open()
    try {
        $AssemblyStream = [System.IO.File]::Open($AssemblyPath, [System.IO.FileMode]::CreateNew, [System.IO.FileAccess]::Write, [System.IO.FileShare]::None)
        try {
            $EntryStream.CopyTo($AssemblyStream)
        } finally {
            $AssemblyStream.Dispose()
        }
    } finally {
        $EntryStream.Dispose()
    }
} finally {
    $Archive.Dispose()
}

$AssemblySha256 = (Get-FileHash -LiteralPath $AssemblyPath -Algorithm SHA256).Hash.ToLowerInvariant()
$ExpectedSha512Hex = ([System.BitConverter]::ToString($ExpectedSha512Bytes)).Replace('-', '').ToLowerInvariant()
@(
    "Package: $PackageId"
    "Version: $PackageVersion"
    "Registration URL: $RegistrationUrl"
    "Catalog URL: $CatalogUrl"
    "Download URL: $DownloadUrl"
    "Official package content URL: $OfficialContentUrl"
    "Expected SHA-256: $ExpectedSha256"
    "Expected SHA-256 source: $Sha256SourceUrl"
    "Actual package SHA-256: $ActualSha256"
    "Official expected SHA-512 (hex): $ExpectedSha512Hex"
    "Official expected SHA-512 (Base64): $ExpectedSha512Base64"
    "Actual package SHA-512 (Base64): $ActualSha512Base64"
    "Expected package size (bytes): $ExpectedPackageSize"
    "Official catalog package size (bytes): $($Catalog.packageSize)"
    "Actual package size (bytes): $ActualPackageSize"
    "Extracted assembly SHA-256: $AssemblySha256"
    "Extracted assembly path: $AssemblyPath"
) | Set-Content -LiteralPath $RecordPath -Encoding UTF8

Write-Output "Verified $PackageId $PackageVersion and extracted only lib/net45/Newtonsoft.Json.dll."
Write-Output "Verification record: $RecordPath"
