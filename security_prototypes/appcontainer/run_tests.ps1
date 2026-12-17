param([switch]$BuildLauncher)
$ErrorActionPreference = 'Stop'
$distributionDirectory = Join-Path $PSScriptRoot 'dist\win-x64'
$exe = Join-Path $distributionDirectory 'AppContainerLauncher.exe'
$testDirectory = Join-Path $PSScriptRoot 'tests'
$runtimeDirectory = Join-Path $testDirectory ("runtime-" + [Guid]::NewGuid().ToString('N'))
$allowedDirectory = Join-Path $runtimeDirectory 'allowed'
$process = $null
$listener = $null
$hostClient = $null
$hostAccepted = $null
$hostPythonProcess = $null
$failures = 0
$passes = 0
$inconclusive = 0

function Report-Test([string]$name, [bool]$passed, [string]$details = '') {
    if ($passed) { Write-Output "PASS $name"; $script:passes++ }
    else {
        Write-Output "FAIL $name${details}"
        $script:failures++
    }
}

try {
    if ($PSVersionTable.PSVersion -lt [Version]'5.1') {
        throw "Windows PowerShell 5.1 or newer is required; detected $($PSVersionTable.PSVersion). Refusing to continue."
    }
    Write-Output "PowerShell $($PSVersionTable.PSVersion)"
    $callerIsAdmin = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    Write-Output "Caller token is in Administrators role: $callerIsAdmin"
    $python = (Get-Command python.exe -CommandType Application -ErrorAction Stop).Source
    $preflightOutput = @(& $python -B -I -S (Join-Path $testDirectory 'preflight.py'))
    $preflightExit = $LASTEXITCODE
    if ($preflightOutput.Count -ne 1) { throw "Environment preflight returned unexpected output: $($preflightOutput -join ' ')" }
    try { $environment = $preflightOutput[0] | ConvertFrom-Json -ErrorAction Stop }
    catch { throw "Could not parse environment preflight output: $($preflightOutput[0])" }
    Write-Output ("Detected: {0} {1} build {2}.{3}, edition {4}, {5}; Python {6} {7} {8}-bit" -f `
        $environment.os.release, $environment.os.display_version, $environment.os.build,
        $environment.os.revision, $environment.os.edition, $environment.os.architecture,
        $environment.python.implementation, $environment.python.version, $environment.python.pointer_bits)
    Write-Output ("Runtime dependency check: no missing dependencies; .NET Framework Release={0}" -f $environment.python.dotnet_framework_release)
    if ($preflightExit -ne 0 -or -not $environment.eligible) {
        throw "Environment is unsupported. See the preflight report above; refusing to build or launch the sandbox child."
    }
    & $python -B -I -S (Join-Path $testDirectory 'test_preflight.py')
    if ($LASTEXITCODE -ne 0) { throw 'Preflight policy regression tests failed; refusing to create a profile or launch the sandbox child.' }
    if (-not $environment.verified_configuration) {
        Write-Warning 'This configuration passed eligibility checks but has not been tested by this prototype. Results do not establish compatibility.'
    }

    if ($BuildLauncher) {
        & "$PSScriptRoot\build.ps1" -OutputPath $exe
        if ($LASTEXITCODE -ne 0) { throw "Build failed with exit code $LASTEXITCODE" }
    }
    if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) {
        throw "Prebuilt launcher not found at $exe. Obtain the matching win-x64 release artifact, or explicitly use -BuildLauncher on a developer machine with the documented compiler."
    }
    $checksumPath = "$exe.sha256"
    if (-not (Test-Path -LiteralPath $checksumPath -PathType Leaf)) { throw "Launcher checksum file not found at $checksumPath." }
    $expectedHash = ((Get-Content -Raw -LiteralPath $checksumPath).Trim() -split '\s+')[0].ToLowerInvariant()
    $actualHash = (Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($expectedHash -ne $actualHash) { throw 'Launcher SHA-256 does not match its checksum file; refusing to launch it.' }
    Write-Output "LAUNCHER_SHA256_VERIFIED=$actualHash"

    New-Item -ItemType Directory -Path $runtimeDirectory | Out-Null
    New-Item -ItemType Directory -Path $allowedDirectory | Out-Null
    Copy-Item -LiteralPath (Join-Path $testDirectory 'test_appcontainer.py') -Destination $allowedDirectory
    Copy-Item -LiteralPath (Join-Path $testDirectory 'network_host_control.py') -Destination $allowedDirectory
    Copy-Item -LiteralPath (Join-Path $testDirectory 'allowed.txt') -Destination $allowedDirectory
    $pythonRuntimeDirectory = Join-Path $allowedDirectory 'python-runtime'
    New-Item -ItemType Directory -Path $pythonRuntimeDirectory | Out-Null
    $pythonExe = Join-Path $pythonRuntimeDirectory 'python.exe'
    & $python "$testDirectory\stage_runtime.py" $pythonRuntimeDirectory
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $pythonExe)) {
        throw 'Could not stage the active Python runtime for the prototype.'
    }

    $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
    $listener.Start()
    $port = ([System.Net.IPEndPoint]$listener.LocalEndpoint).Port

    # Positive control: prove the host can reach this listener before interpreting
    # a child timeout as a sandbox network result.
    $hostClient = [System.Net.Sockets.TcpClient]::new()
    $hostConnect = $hostClient.ConnectAsync([System.Net.IPAddress]::Loopback, $port)
    if (-not $hostConnect.Wait(3000)) { throw 'Host loopback positive control timed out.' }
    $null = $hostConnect.GetAwaiter().GetResult()
    $hostAccepted = $listener.AcceptTcpClient()
    $hostAccepted.Close()
    $hostAccepted = $null
    $hostClient.Close()
    $hostClient = $null
    Report-Test 'Host loopback listener accepted the positive-control connection' $true

    $hostPythonStart = [System.Diagnostics.ProcessStartInfo]::new()
    $hostPythonStart.FileName = $pythonExe
    $hostPythonStart.Arguments = '-B -I -S "' + (Join-Path $allowedDirectory 'network_host_control.py') + '" ' + $port
    $hostPythonStart.WorkingDirectory = $allowedDirectory
    $hostPythonStart.UseShellExecute = $false
    $hostPythonStart.CreateNoWindow = $true
    $hostPythonStart.RedirectStandardOutput = $true
    $hostPythonStart.RedirectStandardError = $true
    $hostPythonProcess = [System.Diagnostics.Process]::new()
    $hostPythonProcess.StartInfo = $hostPythonStart
    if (-not $hostPythonProcess.Start()) { throw 'Could not start host-side Python network positive control.' }
    $hostPythonStdout = $hostPythonProcess.StandardOutput.ReadToEndAsync()
    $hostPythonStderr = $hostPythonProcess.StandardError.ReadToEndAsync()
    if (-not $hostPythonProcess.WaitForExit(10000)) {
        $hostPythonProcess.Kill()
        $hostPythonProcess.WaitForExit()
        throw 'Host-side Python network positive control exceeded 10 seconds.'
    }
    $hostPythonOutput = $hostPythonStdout.Result.Trim()
    $hostPythonError = $hostPythonStderr.Result
    $hostPythonOk = ($hostPythonProcess.ExitCode -eq 0 -and $hostPythonOutput -eq 'HOST_PYTHON_CONNECTED' -and $listener.Pending())
    if ($hostPythonOk) {
        $hostAccepted = $listener.AcceptTcpClient()
        $hostAccepted.Close()
        $hostAccepted = $null
    }
    Report-Test 'Staged Python connected to the same host loopback listener outside AppContainer' $hostPythonOk `
        (": exit=$($hostPythonProcess.ExitCode); stdout=$hostPythonOutput; stderr=$hostPythonError")
    if (-not $hostPythonOk) { throw 'Host-side Python control failed; AppContainer network result would not be interpretable.' }
    $hostPythonProcess.Dispose()
    $hostPythonProcess = $null

    $start = [System.Diagnostics.ProcessStartInfo]::new()
    $start.FileName = $exe
    $argsList = @($pythonExe, (Join-Path $allowedDirectory 'test_appcontainer.py'),
                  $allowedDirectory, (Join-Path $PSScriptRoot 'fixtures_denied\secret.txt'))
    $start.Arguments = (($argsList | ForEach-Object { '"' + $_ + '"' }) -join ' ')
    $start.WorkingDirectory = $allowedDirectory
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.RedirectStandardInput = $true
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    $process = [System.Diagnostics.Process]::new()
    $process.StartInfo = $start
    if (-not $process.Start()) { throw 'Could not start the AppContainer launcher.' }
    $stdoutTask = $process.StandardOutput.ReadToEndAsync()
    $stderrTask = $process.StandardError.ReadToEndAsync()
    $process.StandardInput.WriteLine($port)
    $process.StandardInput.Close()
    if (-not $process.WaitForExit(25000)) {
        $process.Kill()
        $process.WaitForExit()
        throw 'The AppContainer launcher exceeded the 25 second test limit.'
    }
    $stdout = $stdoutTask.Result
    $stderr = $stderrTask.Result
    $payload = $null
    $lines = @($stdout -split "`r?`n" | Where-Object { $_.Trim() })
    if ($lines.Count -gt 0) {
        try { $payload = $lines[-1] | ConvertFrom-Json -ErrorAction Stop } catch { $payload = $null }
    }

    $verified = $stderr.Contains('APPCONTAINER_VERIFIED=1; TOKEN_IS_APPCONTAINER=1; APP_CONTAINER_SID=S-1-15-2-') -and
                $stderr.Contains('TOKEN_CAPABILITIES_VERIFIED=1; CAPABILITY_COUNT=0; CAPABILITY_SIDS=none')
    Report-Test 'Child token verified as AppContainer with zero capabilities' $verified (": $stderr")
    foreach ($tokenLine in ($stderr -split "`r?`n" | Where-Object { $_ -match '^(PROFILE_STATUS|TEST_DIRECTORY_ACL_GRANTED|TOKEN_CAPABILITIES_VERIFIED|APPCONTAINER_VERIFIED|TEST_DIRECTORY_ACL_RESTORED|PROFILE_DELETED)=' })) {
        Write-Output "DIAGNOSTIC $tokenLine"
    }

    $startedOk = ($process.ExitCode -eq 0 -and $null -ne $payload -and $payload.stdin_port -eq [string]$port)
    Report-Test 'Python started, received stdin, returned JSON on stdout, and exited successfully' $startedOk `
        (": exit=$($process.ExitCode); stdout=$stdout; stderr=$stderr")

    $expectedAllowed = (Get-Content -Raw -LiteralPath (Join-Path $testDirectory 'allowed.txt')).Trim()
    $allowedOk = ($null -ne $payload -and $payload.allowed_text -eq $expectedAllowed)
    Report-Test 'Windows permits reading the explicitly granted test file' $allowedOk `
        (": payload=$($payload | ConvertTo-Json -Compress)")

    $deniedOk = ($null -ne $payload -and $payload.denied.blocked -eq $true -and
                 ([int]$payload.denied.winerror -eq 5 -or [int]$payload.denied.errno -eq 13))
    Report-Test 'Windows denies reading the file outside the granted directory (ERROR_ACCESS_DENIED)' $deniedOk `
        (": payload=$($payload | ConvertTo-Json -Compress)")
    Write-Output ("FILE_DENIAL_RESULT={0}" -f ($payload.denied | ConvertTo-Json -Compress))

    $networkResult = if ($null -ne $payload) { [string]$payload.network.status } else { 'missing' }
    if ($networkResult -eq 'blocked' -and [int]$payload.network.winerror -eq 10013 -and -not $listener.Pending()) {
        Report-Test 'Windows explicitly denied AppContainer loopback access (WSAEACCES)' $true
    }
    elseif ($networkResult -eq 'timeout' -and -not $listener.Pending()) {
        Write-Output ("INCONCLUSIVE AppContainer loopback test timed out; host positive controls passed and listener received no child connection. Socket details: {0}" -f ($payload.network | ConvertTo-Json -Compress))
        $inconclusive++
    }
    else {
        Report-Test 'Windows explicitly denied AppContainer loopback access (WSAEACCES)' $false `
            (": payload=$($payload.network | ConvertTo-Json -Compress); listenerPending=$($listener.Pending())")
    }

    Write-Output "`nPrototype checks: $passes passed, $failures failed, $inconclusive inconclusive."
    if ($failures -gt 0) { exit 1 }
    if ($inconclusive -gt 0) { exit 2 }
    exit 0
}
finally {
    if ($process -and -not $process.HasExited) {
        $process.Kill()
        $process.WaitForExit()
    }
    if ($hostAccepted) { $hostAccepted.Close() }
    if ($hostClient) { $hostClient.Close() }
    if ($hostPythonProcess -and -not $hostPythonProcess.HasExited) {
        $hostPythonProcess.Kill()
        $hostPythonProcess.WaitForExit()
    }
    if ($hostPythonProcess) { $hostPythonProcess.Dispose() }
    if ($listener) { $listener.Stop() }
    if (Test-Path -LiteralPath $runtimeDirectory) {
        $resolvedRuntime = (Resolve-Path -LiteralPath $runtimeDirectory).Path
        $resolvedTests = (Resolve-Path -LiteralPath $testDirectory).Path
        if ($resolvedRuntime.StartsWith($resolvedTests + [IO.Path]::DirectorySeparatorChar,
            [StringComparison]::OrdinalIgnoreCase)) {
            Remove-Item -LiteralPath $resolvedRuntime -Recurse -Force
            Write-Output 'TEST_RUNTIME_CLEANED=1'
        }
    }
}
