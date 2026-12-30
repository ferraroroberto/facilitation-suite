#Requires -Version 5.1
<#
.SYNOPSIS
    Pre-ship verification gate for facilitation-suite. One pass/fail pipeline.

.DESCRIPTION
    Stages, fail-fast:
      1. personal-data guard - no tracked roster/deck/ledger/config/session file
                               outside tests/fixtures (the repo is public)
      2. byte-compile        - every .py under app/ src/ scripts/ tests/
      3. ruff                - lint the whole repo (pyproject.toml owns strictness)
      4. static ratchet      - no new duplicate block (jscpd via npx) or unused
                               import/variable (ruff F401,F841), or ruff bug (B) /
                               security (S) finding (S113 strict), beyond
                               .ratchets/static.json. Whole tree, never
                               routed; exit 3 (a detector could not run) is
                               NOT CONFIRMED and fails, never a pass or a skip.
      5. docs ratchet        - README.md stays under 40 KiB and README.md /
                               docs/**/*.md gain no history marker (issue
                               reference, dated or changelog heading) beyond
                               .ratchets/docs.json. Whole tree, never
                               routed; exit 3 (docs unreadable) is NOT CONFIRMED
                               and fails.
      6. comment ratchet     - no file's count of `#NNN` issue references
                               inside comments rises beyond
                               .ratchets/comment.json. Whole tree, never
                               routed; exit 3 (a file could not be scanned) is
                               NOT CONFIRMED and fails.
      7. structure ratchet   - no new file over 1,000 lines, function over 100
                               lines or directory over 40 modules, no baselined
                               offender growing past
                               .ratchets/structure.json, and the root
                               folders match .fleet.toml shape + extra_roots.
                               Whole tree, never routed; exit 3 (git unusable,
                               an unparseable file, an unknown shape) is NOT
                               CONFIRMED and fails.
      8. instruction ratchet - no instruction file (CLAUDE.md, AGENTS.md, skills)
                               gains a prompt-audit rule hit or passes its size
                               cap beyond .ratchets/instruction.json.
                               Whole tree, never routed; exit 3 (git unusable, an
                               unreadable file or skill description) is NOT
                               CONFIRMED and fails.
      9. doc-refs ratchet    - README.md, CLAUDE.md and docs/**/*.md name no repo
                               path, `python -m` module, relative link or
                               loopback port that does not exist beyond
                               .ratchets/doc-refs.json. Whole tree, never
                               routed; exit 3 (git unusable, a file not UTF-8, an
                               unclosed fence) is NOT CONFIRMED and fails.
     10. dead-code ratchet   - no function, class or method that nothing in the
                               tracked Python tree refers to beyond
                               .ratchets/dead-code.json. Whole tree, never
                               routed; exit 3 (git unusable, a file that does not
                               parse) is NOT CONFIRMED and fails.
     11. conventions ratchet - no file's count of a fleet-convention hit (spawn
                               without CREATE_NO_WINDOW, print in library code,
                               hardcoded drive path) rises beyond
                               .ratchets/conventions.json. Whole tree,
                               never routed; exit 3 (git unusable, a file that
                               does not parse) is NOT CONFIRMED and fails.
     11b. runtime write ratchet - no file's count of write targets resolving under
                               a code folder rises beyond
                               .ratchets/runtime-write.json. Whole tree,
                               never routed; exit 3 (a new target it cannot
                               resolve) is NOT CONFIRMED and fails.
     11c. usage track ratchet - no file's count of untracked controls, untracked
                               sheets or built ids rises beyond
                               .ratchets/usage-track.json, and the usage log
                               is wired. Whole tree, never routed; exit 3 (a file
                               that cannot be read or closed) is NOT CONFIRMED and
                               fails.
     11d. ux surface ratchet - no surface root without a constant `data-surface`, no id
                               without an entry in docs/ux-surfaces.yaml, no entry
                               no element carries, no id on two roots, no link to a
                               missing entry, beyond .ratchets/ux-surface.json; the
                               map renders, and no change commits the generated
                               docs/ux-surface-map.md. Whole tree, never routed; exit 3
                               (a file that cannot be read or closed) is NOT CONFIRMED
                               and fails.
     11e. request budget ratchet - no file's count of fixed-rate browser polls that
                               reach the server, polls under the 2 s floor, undeclared
                               fast server loops, directory scans in a request handler,
                               shared default-pool submits or a missing request-timing
                               middleware rises beyond
                               .ratchets/request-budget.json. Whole tree, never
                               routed; exit 3 is NOT CONFIRMED and fails.
     11f. windows only ratchet - no file's count of tests that touch a Windows-only API
                               (a win32/winreg import, subprocess.CREATE_NO_WINDOW,
                               ctypes.windll, a Windows-only env var read, a planted
                               .exe under a fake install folder) without the
                               `windows_only` marker rises beyond
                               .ratchets/windows-only.json, which is empty;
                               the Mac nightly leaves that marker out. Whole tree,
                               never routed; exit 3 is NOT CONFIRMED and fails.
     11g. probe fake ratchet  - every module in `[probe_fake_ratchet] probes` (one that
                               reads processes, ports or listeners) has a test faking
                               each platform, beyond .ratchets/probe-fake.json, and a
                               branch that changes one changes such a test too; it
                               prints MAC_NIGHTLY: unverified then. Exit 3 is
                               NOT CONFIRMED and fails.
     11h. install standard ratchet - no installer module missing, undeclared or behind the
                               scaffold's, no [install.migrate] that does not parse, no
                               docs/install.md without Install, Update and Migrate, beyond
                               .ratchets/install-standard.json, which is empty. Exit 3 is
                               NOT CONFIRMED and fails.
     11i. personal data ratchet - no tracked file gains an absolute local path, a personal
                               email address, the owner's handle used as a value or a
                               word from the machine-local term list, beyond
                               .ratchets/personal-data.json. Whole tree, never
                               routed; no term list, git unusable or a file it cannot
                               read is NOT CONFIRMED (exit 3) and fails.
     11j. port host ratchet  - no file's count of port, host or local-hub literals outside the
                               config resolver rises beyond .ratchets/port-host.json. Whole
                               tree, never routed; exit 3 is NOT CONFIRMED and fails.
     11k. clean tree ratchet - a disposable start of the app writes no path to `git status`
                               beyond .ratchets/clean-tree.json; exit 3 (the start could not
                               be observed) is NOT CONFIRMED and fails.
     12. pytest (unit)      - hermetic suite, tests/e2e excluded; stages 12-13 run
                               inside the runtime write probe (--snapshot before,
                               --probe after), which fails on any untracked or
                               ignored file they leave under a code folder
     13. pytest (e2e)       - diff-proportionate: routed by scripts/classify_e2e.py
                               against .fleet.toml [e2e] (skip / static / full),
                               fail-safe to full. Boots its own disposable webapp;
                               never the live :8449.
     14. temp leak check    - stages 12-13 run with TEMP/TMP pointed at a folder of
                               this run's own; scripts/gates/temp_leak_check.py fails on any
                               entry a test left in it (a tool's own cache such as
                               pytest-of-* excepted); exit 3 is NOT CONFIRMED and fails

    Run from anywhere:  & .\scripts\verify-before-ship.ps1
    Restarting the live app afterwards is a separate step (CLAUDE.md "Restart
    recipe"): tray.bat --restart, then /api/version git_sha == HEAD.

    Verdict line: the last line on stdout is `GATE-RESULT: PASS` or
    `GATE-RESULT: FAIL`, on every path that can still run code. Never pipe the
    gate when its exit code matters (a pipeline reports its last command's
    status, so `... | tail -40` turns a red run green); a caller that cannot
    avoid a pipe asserts on that line. A run with no such line is not a pass.
#>
[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"

# gate-verdict:begin
# The verdict is the last stdout line of every path that can still run code. A
# terminating error under the "Stop" preference above would otherwise print to
# stderr only and exit 1, leaving a piped caller an empty, apparently clean run,
# so the trap reports it on stdout first. Exit codes stay 0 (pass) and 1 (fail).
function Write-GateResult($verdict) {
    Write-Host "GATE-RESULT: $verdict"
}

function Complete-Gate([int]$Code) {
    Write-GateResult $(if ($Code -eq 0) { "PASS" } else { "FAIL" })
    exit $Code
}

trap {
    Write-Host ""
    Write-Host "[FAIL] the gate aborted on an unhandled error:" -ForegroundColor Red
    Write-Host ("       {0}" -f $_.Exception.Message) -ForegroundColor Red
    Complete-Gate 1
}

function Invoke-Stage {
    param([string]$Name, [scriptblock]$Body)
    Write-Host ""
    Write-Host ">> $Name" -ForegroundColor Cyan
    & $Body
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[FAIL] $Name (exit $LASTEXITCODE)" -ForegroundColor Red
        Complete-Gate 1
    }
    Write-Host "[PASS] $Name" -ForegroundColor Green
}
# gate-verdict:end

Set-Location (Join-Path $PSScriptRoot "..")

$py = ".\.venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    Write-Host "[FAIL] .venv not found at $py" -ForegroundColor Red
    Write-Host "       Create it: py -m venv .venv; then $py -m pip install -r requirements.txt" -ForegroundColor Red
    Complete-Gate 1
}

$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

# Loaded as text, not dot-sourced from its file: under an AllSigned execution policy a dot-sourced
# unsigned file is refused, while a ScriptBlock made from its text runs with the policy unchanged.
. ([scriptblock]::Create([IO.File]::ReadAllText((Join-Path $PSScriptRoot "box_lock_gate.ps1")))); Enter-BoxLockGate

Invoke-Stage "personal-data guard" {
    $tracked = git ls-files
    $bad = $tracked | Where-Object {
        ($_ -match '\.(xlsx|pptx|docx|wav)$' -and $_ -notmatch '^tests/fixtures/') -or
        ($_ -match '(^|/)session\.yaml$' -and $_ -notmatch '^tests/fixtures/') -or
        ($_ -match '(^|/)aliases\.yaml$' -and $_ -notmatch '^(tests/fixtures/|assets/activities/map/aliases\.yaml$)') -or
        ($_ -match '(^|/)playbook\.md$' -and $_ -notmatch '^tests/fixtures/') -or
        ($_ -match '(^|/)notes\.md$' -and $_ -notmatch '^tests/fixtures/') -or
        ($_ -match '(^|/)(chat|events|quiz|room|forms|transcript|hints|recorder-transcript)\.jsonl$' -and $_ -notmatch '^tests/fixtures/') -or
        ($_ -match '(^|/)recorder-summary\.json$' -and $_ -notmatch '^tests/fixtures/') -or
        ($_ -eq 'sessions.local.yaml') -or
        ($_ -match '^config/config\.json') -or
        ($_ -match '^data/') -or
        ($_ -eq '.env')
    }
    if ($bad) {
        Write-Host "tracked personal/machine files:" -ForegroundColor Red
        $bad | ForEach-Object { Write-Host "  $_" -ForegroundColor Red }
        $global:LASTEXITCODE = 1
    } else {
        $global:LASTEXITCODE = 0
    }
}
Invoke-Stage "byte-compile"            { & $py -m compileall -q app src scripts tests }
Invoke-Stage "ruff"                    { & $py -m ruff check . }
# The wrapper maps the script's exit 3 to NOT CONFIRMED (tests/test_static_ratchet_gate.py
# pins it); call it, never fleet_ratchets.static_ratchet directly.
Invoke-Stage "static ratchet"          { & $py -m scripts.gates.static_ratchet_gate }
# Same shape: the wrapper maps exit 3 to NOT CONFIRMED (tests/unit/gate/test_ratchet_gates.py).
Invoke-Stage "docs ratchet"            { & $py -m scripts.gates.docs_ratchet_gate }
# Same shape: the wrapper maps exit 3 to NOT CONFIRMED (tests/unit/gate/test_ratchet_gates.py).
Invoke-Stage "comment ratchet"         { & $py -m scripts.gates.comment_ratchet_gate }
# Called directly: Invoke-Stage fails on any nonzero exit, so the script's exit 3
# (NOT CONFIRMED) fails the gate like exit 1 and 2; no wrapper maps it.
Invoke-Stage "structure ratchet"       { & $py -m fleet_ratchets.structure_ratchet }
# Called directly for the same reason: exit 3 (NOT CONFIRMED) fails the stage like exit 1 and 2.
Invoke-Stage "instruction ratchet"     { & $py -m fleet_ratchets.instruction_ratchet }
# Called directly for the same reason: exit 3 (NOT CONFIRMED) fails the stage like exit 1 and 2.
Invoke-Stage "doc-refs ratchet"        { & $py -m fleet_ratchets.doc_refs_ratchet }
# Called directly for the same reason: exit 3 (NOT CONFIRMED) fails the stage like exit 1 and 2.
Invoke-Stage "dead-code ratchet"       { & $py -m fleet_ratchets.dead_code_ratchet }
# Called directly for the same reason: exit 3 (NOT CONFIRMED) fails the stage like exit 1 and 2.
Invoke-Stage "conventions ratchet"     { & $py -m fleet_ratchets.conventions_ratchet }
# Called directly for the same reason: exit 3 (NOT CONFIRMED) fails the stage like exit 1 and 2.
Invoke-Stage "runtime write ratchet"   { & $py -m fleet_ratchets.runtime_write_ratchet }
# Called directly for the same reason: exit 3 (NOT CONFIRMED) fails the stage like exit 1 and 2.
Invoke-Stage "usage track ratchet"     { & $py -m fleet_ratchets.usage_track_ratchet }
# Called directly for the same reason: exit 3 (NOT CONFIRMED) fails the stage like exit 1 and 2.
Invoke-Stage "ux surface ratchet"      { & $py -m fleet_ratchets.ux_surface_ratchet }
# Design lint: a new design-system contract finding, or a vendored UI file edited here, fails the ship; exit 3 (not confirmed) fails too.
Invoke-Stage "design lint ratchet" { & $py -m fleet_ratchets.design_lint_ratchet }
# Called directly for the same reason: exit 3 (NOT CONFIRMED) fails the stage like exit 1 and 2.
Invoke-Stage "request budget ratchet"  { & $py -m fleet_ratchets.request_budget_ratchet }
# Called directly for the same reason: exit 3 (NOT CONFIRMED) fails the stage like exit 1 and 2.
Invoke-Stage "windows only ratchet"    { & $py -m fleet_ratchets.windows_only_ratchet }
# Called directly for the same reason: exit 3 (NOT CONFIRMED) fails the stage like exit 1 and 2.
Invoke-Stage "probe fake ratchet"      { & $py -m fleet_ratchets.probe_fake_ratchet }
# Called directly for the same reason: exit 3 (NOT CONFIRMED) fails the stage like exit 1 and 2.
Invoke-Stage "install standard ratchet" { & $py -m fleet_ratchets.install_standard_ratchet }
Invoke-Stage "glossary ratchet" { & $py -m fleet_ratchets.glossary_ratchet }
# Called directly for the same reason: exit 3 (NOT CONFIRMED) fails the stage like exit 1 and 2.
Invoke-Stage "personal data ratchet"   { & $py -m fleet_ratchets.personal_data_ratchet }
Invoke-Stage "security ratchet"   { & $py -m fleet_ratchets.security_ratchet }
# Called directly for the same reason: exit 3 (NOT CONFIRMED) fails the stage like exit 1 and 2.
Invoke-Stage "port host ratchet"       { & $py -m fleet_ratchets.port_host_ratchet }
# Boots the disposable server of scripts/gates/clean_tree_smoke.py, never the live app.
Invoke-Stage "clean tree ratchet"      { & $py -m fleet_ratchets.clean_tree_ratchet }
# Runtime write probe, first half: what already sits untracked or ignored under
# the code folders, so the probe after the tests names only what they wrote.
$runtimeSnapshot = Join-Path ([IO.Path]::GetTempPath()) "runtime-write-snapshot-$PID.json"
Invoke-Stage "runtime write probe (snapshot)" { & $py -m fleet_ratchets.runtime_write_ratchet --snapshot $runtimeSnapshot }
# Both pytest stages run with TEMP/TMP pointed at a folder of this run's own, so what a test leaves
# behind is the only thing in it: the stage after them fails on any entry (docs/setup/verification.md).
$realTemp = $env:TEMP; $realTmp = $env:TMP
$gateTemp = Join-Path ([IO.Path]::GetTempPath()) "fs-gate-temp-$PID"
New-Item -ItemType Directory -Path $gateTemp | Out-Null
try {
    $env:TEMP = $gateTemp; $env:TMP = $gateTemp
    Invoke-Stage "pytest (unit, non-e2e)"  { & $py -m pytest --ignore=tests/e2e }

    # ---------------------------------------------------------------- e2e routing
    $tier = "full"; $e2eTarget = "tests/e2e"; $e2eBrowsers = ""; $routeReason = ""
    $classifyOut = & $py "scripts/classify_e2e.py"
    $kv = @{}
    foreach ($line in $classifyOut) {
        if ($line -match '^(E2E_[A-Z_]+)=(.*)$') { $kv[$matches[1]] = $matches[2] }
    }
    if ($kv.ContainsKey("E2E_TIER") -and $kv["E2E_TIER"]) {
        $tier = $kv["E2E_TIER"]
        $e2eTarget = $kv["E2E_PYTEST_TARGET"]
        $e2eBrowsers = $kv["E2E_BROWSERS"]
        $routeReason = $kv["E2E_REASON"]
    } else {
        $routeReason = "classifier gave no verdict -- defaulting to full (fail-safe)"
    }

    if ($tier -eq "skip") {
        Write-Host ""
        Write-Host ">> e2e routing: SKIP browser suite (no e2e surface touched)" -ForegroundColor Cyan
        Write-Host "   reason: $routeReason" -ForegroundColor DarkGray
        Write-Host "[PASS] pytest (e2e) - skipped, diff touches no e2e surface" -ForegroundColor Green
    } else {
        Write-Host ""
        Write-Host ">> e2e routing: $tier" -ForegroundColor Cyan
        Write-Host "   reason: $routeReason" -ForegroundColor DarkGray
        # The classifier joins several routed modules with spaces; pytest needs each as its own argument.
        $e2eArgs = @($e2eTarget -split '\s+' | Where-Object { $_ })
        foreach ($b in ($e2eBrowsers -split ',' | Where-Object { $_ })) {
            $e2eArgs += @("--browser", $b)
        }
        # The timing record /e2e-audit reads ([e2e] junit_xml in .fleet.toml); data/ is gitignored.
        $e2eArgs += @("--junitxml", "data/e2e-junit.xml")
        Invoke-Stage "pytest e2e (${tier}: $e2eTarget)" { & $py -m pytest @e2eArgs }

        if ($tier -eq "static") {
            Write-Host "[SKIP] request budget on webkit - an inert-asset diff runs only the smoke target" -ForegroundColor DarkGray
        } else {
            # The Mac nightly runs the request-budget tests on WebKit, which the Chromium
            # slice above never does. 0 passed; 4 (WebKit not installed) and 5 (the repo
            # has no budget test) are "not run", printed as such and never as a pass;
            # anything else, 3 (not confirmed) included, fails the gate.
            Write-Host ""
            Write-Host ">> request budget on webkit" -ForegroundColor Cyan
            & $py "scripts/tools/webkit_budget_check.py"
            $webkitBudget = $LASTEXITCODE
            if ($webkitBudget -eq 0) {
                Write-Host "[PASS] request budget on webkit" -ForegroundColor Green
            } elseif ($webkitBudget -eq 4) {
                Write-Host "[NOT RUN] request budget on webkit - WebKit is not installed here, so the nightly's engine was not checked" -ForegroundColor Yellow
            } elseif ($webkitBudget -eq 5) {
                Write-Host "[NOT RUN] request budget on webkit - no request-budget test in this repo" -ForegroundColor Yellow
            } else {
                Write-Host "[FAIL] request budget on webkit (exit $webkitBudget)" -ForegroundColor Red
                Complete-Gate 1
            }
        }
    }

    Invoke-Stage "temp leak check" { & $py "scripts/gates/temp_leak_check.py" $gateTemp }
} finally {
    $env:TEMP = $realTemp; $env:TMP = $realTmp
    # A browser or app child that has just ended can still hold a handle for a moment.
    for ($try = 0; $try -lt 20 -and (Test-Path $gateTemp); $try++) {
        Remove-Item -LiteralPath $gateTemp -Recurse -Force -ErrorAction SilentlyContinue
        if (Test-Path $gateTemp) { Start-Sleep -Milliseconds 500 }
    }
    if (Test-Path $gateTemp) { Write-Host "[WARN] could not remove $gateTemp" -ForegroundColor Yellow }
}
# Runtime write probe, second half: any file the unit and e2e runs left under a code folder.
Invoke-Stage "runtime write probe" { & $py -m fleet_ratchets.runtime_write_ratchet --probe $runtimeSnapshot }

Write-Host ""
Write-Host "[PASS] all checks green - safe to ship." -ForegroundColor Green
Complete-Gate 0
