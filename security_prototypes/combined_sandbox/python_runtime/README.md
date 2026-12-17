# Combined sandbox CPython runtime compatibility probe

This is a standalone feasibility test. It is not connected to ForgeAI production execution. The harness stages the active CPython runtime into a temporary test directory and uses a native C# launcher to create that staged interpreter suspended with an AppContainer identity and a Job Object. The launcher verifies the child token, exact zero-capability set, Job Object membership and configured limits before it resumes Python. There is no ordinary-process fallback.

## Tested configuration

The preflight permits Windows 11 x64 Home/Pro editions, .NET Framework 4.5 or later, and CPython 3.13.14 x64 only. This prototype has been exercised only on the project's reported Windows 11 Home Single Language build 26300.9974 with CPython 3.13.14 x64. Other eligible-looking configurations are not claimed as tested.

The local test requires Windows PowerShell 5.1+, the active CPython 3.13.14 x64 runtime with its standard library and VC runtime DLLs, and the .NET Framework x64 C# compiler at `%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe`. No package installation or Visual Studio installation is performed. GitHub distribution would build the native launcher in CI; this local script compiles a temporary harness for the feasibility test.

## Run

From this directory in Windows PowerShell:

```powershell
 .\run_tests.ps1
```

The script preflights before profile creation, stages only Python runtime files and standard-library directories in `tests\run-*`, copies the fixed benign probe and fixtures, builds the launcher, runs functional and controlled failure/lifecycle cases, and removes the run directory and temporary build output. A failed preflight or setup stops before Python child launch.

## Tested behaviors

The fixed `tests\probe.py` imports standard-library modules, accepts one JSON request over stdin, returns JSON on stdout, emits a marker on stderr, reads the allowlisted fixture, attempts a read outside the granted directories, and creates/modifies a file in scratch. It does not load caller-supplied code. Additional fixed modes try to create a child at the active-process limit, allocate memory until the Job Object limit is reached, consume CPU under a queried CPU hard cap, create a Python child and test job membership, and wait for timeout termination.

Latest full reliability and network run: **23 checks passed, 0 failed, and 4 were inconclusive**. The 15 existing reliability checks passed, as did three host network positive controls and five sandbox socket-operation checks (TCP/UDP/listener socket creation, loopback bind, and listen). The four communication checks remain inconclusive; see the network section. Socket creation, bind, and listen are reported as API operations and are not treated as evidence of communication or as a network-isolation failure. Injected failures covered profile creation, ACL setup, Job assignment, token verification, Job membership verification, resource-limit setup, and `ResumeThread`. The execution marker remained absent and resume count did not advance after failed security checks. Failed suspended processes were terminated; process, thread, pipe, and Job handles closed. The Python descendant belonged to the same Job Object; killing its controller signaled both Python processes, and the controller profile was deleted with HRESULT `0x00000000`. The suite restored 12 ACL snapshots and removed staged runtime, test, and build directories.

Observed failure codes: invalid Job assignment returned Win32 6 (`ERROR_INVALID_HANDLE`); the invalid `ResumeThread` handle returned Win32 6; deliberately invalid CPU rate returned Win32 87 (`ERROR_INVALID_PARAMETER`); simulated ACL setup failure used Win32 5 (`ERROR_ACCESS_DENIED`); simulated profile-create failure reported HRESULT `0x80004005` (`E_FAIL`). Token and membership mismatches were injected after actual token and Job queries and have no Win32 code. Profile creation and ACL errors are wrapper-level injections rather than errors returned by those Windows APIs. Normal process-count rejection returned Win32 1816 (`ERROR_NOT_ENOUGH_QUOTA`). The memory-limited Python process received `MemoryError` after 112 MiB under a 128 MiB Job Object limit. The CPU measurement met the test's configured hard-cap tolerance on this host. Outside-file operations returned Python `PermissionError`/`errno=13`; Python did not report a Win32 error field.

## Stage 3B.7 network validation and Windows diagnostics

The tested child token had the expected AppContainer SID and **zero capability SIDs**. The launcher constructs `SECURITY_CAPABILITIES` with `CapabilityCount=0`; it does not add `internetClient`, `privateNetworkClientServer`, or other network capabilities. The network tests used only IPv4 loopback (`127.0.0.1`) and ephemeral local ports. No firewall rules, loopback exemptions, or network capabilities were changed.

Host positive controls all passed before the sandbox attempts: the host TCP client completed a request/reply with its listener at `127.0.0.1:50996`; the host UDP client received a reply from its listener at `127.0.0.1:62084`; and the host created/listened on a TCP socket and self-connected. The listeners were running and reachable, so the sandbox attempts were not tested against absent endpoints. Ports are ephemeral and will vary on subsequent runs.

The harness reports socket operations separately from communication. `PASS` for socket creation, bind, or listen means only that that API call succeeded. It does not mean packets were delivered. A communication attempt counts as successful only when its peer completes the corresponding request/reply. A timeout or connection refusal without a policy-specific error is inconclusive.

Latest run results:

| Operation | Host positive control | Sandboxed observation | Classification |
| --- | --- | --- | --- |
| TCP socket creation | Host TCP roundtrip passed | Socket created; subsequent connect timed out; Python `errno`/`winerror` absent | Passed as an operation only |
| UDP socket creation | Host UDP roundtrip passed | Socket created; `sendto` returned; receive timed out; Python `errno`/`winerror` absent | Passed as an operation only |
| Listening socket creation | Host bind/listen/self-connect passed | Socket created | Passed as an operation only |
| Loopback bind | Host listener positive control passed | Bind to `127.0.0.1` succeeded | Passed as an operation only |
| Listen | Host listener positive control passed | `listen()` succeeded | Passed as an operation only; no reachability inference |
| Sandbox-to-host TCP connection | Host TCP request/reply passed; listener running at `127.0.0.1:50996` | No connection observed within 4 seconds; child connect timed out after 1.5 seconds; no WSA error was reported | Inconclusive |
| TCP request/reply | Host TCP request/reply passed | Child never connected, so request/reply was not reached | Inconclusive |
| UDP send/receive | Host UDP request/reply passed; listener running at `127.0.0.1:62084` | Child `sendto` returned success, but no datagram arrived; host receive timed out with Winsock 10060 (`WSAETIMEDOUT`); child receive timed out without WSA code | Inconclusive |
| Host-to-sandbox connection and request/reply | Host listener bind/listen/self-connect passed | Host connect returned Winsock 10061 (`WSAECONNREFUSED`); the child listener's `accept()` timed out without an error code | Inconclusive |

### Read-only diagnostic evidence

The test launcher printed its transient AppContainer profile name and SID. For the latest rerun profile `ForgeAIPythonRuntime0f4584e0559248c98ca38ab246b6b762`, read-only Windows Firewall Operational log query results showed event 2097 at 11:14:05 PM adding active inbound and outbound block rules, then event 2052 at 11:14:27 PM deleting those entries during profile cleanup (profiles: Private, Domain, Public; action: Block; protocol: Any; modifying application `svchost.exe`; error code 0). This confirms that Windows Firewall registered profile-specific block rules for the test AppContainer during this run. It does **not** identify which rule or filtering layer handled each individual TCP/UDP probe because no packet-level event was correlated with those attempts.

`Microsoft-Windows-WFP/Operational` was enabled (2,056 records) and contained recent event 1030 “Transaction Watchdog Timeout” entries, but none was a packet-drop record correlated to the test. The Firewall log was enabled (978 records); FirewallDiagnostics was enabled (30 records, last write Nov 16); FirewallVerbose was disabled. Querying `Get-NetFirewallProfile` was denied with HRESULT `0x80041003` (access denied). `auditpol` queries for Filtering Platform Packet Drop and Connection failed with `0x00000522` (required privilege not held), so audit-policy state could not be established. Read-only `CheckNetIsolation.exe LoopbackExempt -s` output listed two stale AppContainer SIDs, neither matching the test profile. No audit settings, firewall configuration, loopback exemptions, or capabilities were changed.

### Interpretation: documented behavior and observation

Microsoft documents AppContainer capabilities as controlling access to network resources, and documents loopback restrictions/exemptions for AppContainer/UWP networking separately ([AppContainer isolation](https://learn.microsoft.com/en-us/windows/win32/secauthz/appcontainer-isolation), [loopback troubleshooting](https://learn.microsoft.com/en-us/windows/security/operating-system-security/network-security/windows-firewall/troubleshooting-uwp-firewall), [loopback exemption API](https://learn.microsoft.com/en-us/windows/win32/api/netfw/nf-netfw-networkisolationsetappcontainerconfig)). These documents explain why absence of network capability SIDs and local loopback behavior must be considered separately. The precise applicability and filtering path for this unpackaged CPython process is not proven by documentation alone.

Observed on this machine: the child token had zero capability SIDs, socket creation/bind/listen succeeded, host positive controls worked, sandbox communication did not complete, the host-to-child connect was refused, and Windows logged profile-specific inbound/outbound block rules. These observations are consistent with AppContainer/Windows Firewall policy restricting communication, including loopback, but do not prove that a specific AppContainer loopback filter caused each probe result. No network isolation claim is made from timeouts or refusal alone.

**Confirmed:** zero network capability SIDs were present in the verified child token; the test profile received active inbound/outbound Windows Firewall block rules; the sandbox could create and listen on loopback sockets; all tested communication attempts failed to complete while host controls succeeded.

**Not demonstrated:** which exact WFP filter blocked or discarded each packet; whether all network interfaces, IPv6, DNS, proxies, or non-loopback destinations are blocked; and whether network access is comprehensively isolated for this unpackaged process. No arbitrary external endpoint was contacted.

Host listeners, clients, sandbox sockets, process handles, ACLs, profile, and staged files were cleaned up. No external IPs were contacted and no firewall setting was changed. Final counts: **23 passed, 0 failed, 4 inconclusive** (15 reliability checks, three host positive controls, five sandbox socket-operation checks, and four communication checks).

## Limitations

This is a narrow CPython startup and permission feasibility probe, not an OS security certification. Parent interruption kills a dedicated test controller that owns the Job Object; it does not test ForgeAI cancellation or interruption of the top-level PowerShell runner. Profile-create and ACL failures are simulated at the wrapper boundary. Resume failure uses an invalid handle while the real primary thread remains suspended. Network denial is not proven: TCP and UDP outcomes were inconclusive, and the sandbox successfully created a listener. The loopback tests do not cover non-loopback network destinations, IPv6, DNS, proxies, or all firewall profiles. CPU results are one measurement on one host under load. The prototype only runs on the exact reported CPython version and has not been tested on other Windows editions/builds.

AppContainer and Job Objects are Windows mechanisms, but this prototype has only been run on the configuration above. Python-level restrictions remain defense in depth and do not create an OS boundary. The network tests do not prove comprehensive network isolation. No production runner is changed or integrated.
