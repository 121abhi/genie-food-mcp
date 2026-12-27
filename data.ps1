# check-env.ps1  -  Twiggy Genie dependency check (Windows PowerShell 5.1 or PowerShell 7)
# Run from anywhere:  .\check-env.ps1
# Read-only: it installs nothing, it only reports and prints the install command.

$script:fail = 0
$script:warn = 0

function Ok($m)   { Write-Host "[OK]      $m" -ForegroundColor Green }
function Miss($m, $hint) {
    Write-Host "[MISSING] $m" -ForegroundColor Red
    if ($hint) { Write-Host "          fix: $hint" -ForegroundColor Yellow }
    $script:fail++
}
function Warn($m, $hint) {
    Write-Host "[WARN]    $m" -ForegroundColor Yellow
    if ($hint) { Write-Host "          $hint" }
    $script:warn++
}
function Section($t) { Write-Host ""; Write-Host "== $t ==" -ForegroundColor Cyan }

function Parse-Version($text) {
    if ($text -match '(\d+)\.(\d+)') { return [version]("{0}.{1}" -f $Matches[1], $Matches[2]) }
    return $null
}

function Run-Cmd($exe, $cmdArgs) {
    if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { return $null }
    try { return (& $exe @cmdArgs 2>&1 | Out-String).Trim() } catch { return $null }
}

# ---------------------------------------------------------------- Python
Section "Python (need 3.11+, 3.12 recommended)"
$pyFound = $false
$candidates = @(
    @{ exe = "py";     args = @("-3.12", "--version") },
    @{ exe = "py";     args = @("-3.13", "--version") },
    @{ exe = "py";     args = @("-3.11", "--version") },
    @{ exe = "python"; args = @("--version") }
)
foreach ($c in $candidates) {
    $out = Run-Cmd $c.exe $c.args
    if ($out) {
        $v = Parse-Version $out
        if ($v -and $v -ge [version]"3.11") {
            Ok "$out  (via: $($c.exe) $($c.args[0]))"
            $pyFound = $true
            break
        }
    }
}
if (-not $pyFound) { Miss "Python 3.11+ not found" "winget install -e --id Python.Python.3.12   (then reopen PowerShell)" }
else {
    $venvOut = Run-Cmd "py" @("-3.12", "-m", "venv", "--help")
    if (-not $venvOut) { $venvOut = Run-Cmd "python" @("-m", "venv", "--help") }
    if ($venvOut) { Ok "venv module available" } else { Warn "venv module not confirmed" "Reinstall Python with the standard installer (includes venv and pip)" }
}

# ---------------------------------------------------------------- Node
Section "Node.js (need 20+, LTS recommended)"
$nodeOut = Run-Cmd "node" @("--version")
if ($nodeOut) {
    $v = Parse-Version $nodeOut
    if ($v -and $v.Major -ge 20) { Ok "node $nodeOut" } else { Miss "node $nodeOut is too old" "winget install -e --id OpenJS.NodeJS.LTS" }
} else { Miss "node not found" "winget install -e --id OpenJS.NodeJS.LTS   (then reopen PowerShell)" }

$npmOut = Run-Cmd "npm" @("--version")
if ($npmOut) { Ok "npm $npmOut" } else { Miss "npm not found" "Installed with Node.js" }

$npxOut = Run-Cmd "npx" @("--version")
if ($npxOut) { Ok "npx $npxOut  (needed for MCP Inspector)" } else { Miss "npx not found" "Installed with Node.js" }

# ---------------------------------------------------------------- Git
Section "Git"
$gitOut = Run-Cmd "git" @("--version")
if ($gitOut) {
    Ok $gitOut
    $name  = Run-Cmd "git" @("config", "--global", "user.name")
    $email = Run-Cmd "git" @("config", "--global", "user.email")
    if ($name -and $email) { Ok "git identity: $name <$email>" }
    else { Warn "git user.name / user.email not set" 'git config --global user.name "Your Name"; git config --global user.email "you@example.com"' }
} else { Miss "git not found" "winget install -e --id Git.Git" }

# ---------------------------------------------------------------- Optional tools
Section "Optional (nice to have, not required)"
$ghOut = Run-Cmd "gh" @("--version")
if ($ghOut) { Ok ($ghOut -split "`n")[0] } else { Warn "GitHub CLI not found (optional, makes repo creation easy)" "winget install -e --id GitHub.cli" }
$dockerOut = Run-Cmd "docker" @("--version")
if ($dockerOut) { Ok $dockerOut } else { Warn "Docker not found (optional, only for a local Postgres)" "Skip it: use SQLite locally and Neon for Postgres" }
$uvOut = Run-Cmd "uv" @("--version")
if ($uvOut) { Ok "uv $uvOut" } else { Warn "uv not found (optional, faster pip)" "winget install -e --id astral-sh.uv" }

# ---------------------------------------------------------------- PowerShell policy
Section "PowerShell script policy (needed to activate the Python venv)"
$pol = Get-ExecutionPolicy -Scope CurrentUser
$polM = Get-ExecutionPolicy -Scope LocalMachine
if (($pol -in @("RemoteSigned", "Unrestricted", "Bypass")) -or ($pol -eq "Undefined" -and $polM -in @("RemoteSigned", "Unrestricted", "Bypass"))) {
    Ok "ExecutionPolicy CurrentUser=$pol LocalMachine=$polM"
} else {
    Warn "ExecutionPolicy CurrentUser=$pol LocalMachine=$polM may block .venv activation" "Set-ExecutionPolicy -Scope CurrentUser RemoteSigned"
}

# ---------------------------------------------------------------- Ports
Section "Local ports (8000 = API, 3000 = web)"
foreach ($p in @(8000, 3000)) {
    $busy = $null
    try { $busy = Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue } catch {}
    if ($busy) { Warn "Port $p is already in use (PID $($busy[0].OwningProcess))" "Stop that process or run on another port" }
    else { Ok "Port $p is free" }
}

# ---------------------------------------------------------------- Network
Section "Network reachability"
$sites = @(
    @{ n = "PyPI";            u = "https://pypi.org/simple/" },
    @{ n = "npm registry";    u = "https://registry.npmjs.org/" },
    @{ n = "GitHub";          u = "https://github.com" },
    @{ n = "OpenRouter";      u = "https://openrouter.ai/api/v1/models" },
    @{ n = "Neon console";    u = "https://neon.tech" }
)
foreach ($s in $sites) {
    $reach = $false
    try {
        $null = Invoke-WebRequest -Uri $s.u -Method Head -TimeoutSec 10 -UseBasicParsing -ErrorAction Stop
        $reach = $true
    } catch {
        # An HTTP error status still proves the host is reachable.
        if ($_.Exception.Response) { $reach = $true }
    }
    if ($reach) { Ok "$($s.n) reachable" } else { Warn "$($s.n) not reachable" "Check proxy / VPN / firewall" }
}

# ---------------------------------------------------------------- Env vars
Section "API keys in your environment (optional here, needed before Day 3)"
$keys = @("OPENROUTER_API_KEY", "GOOGLE_GENERATIVE_AI_API_KEY", "GROQ_API_KEY")
$anyKey = $false
foreach ($k in $keys) { if ([Environment]::GetEnvironmentVariable($k)) { Ok "$k is set"; $anyKey = $true } }
if (-not $anyKey) { Warn "No LLM API key found in the environment" "Fine for now. You will put one in apps\api\.env and apps\web\.env.local" }

# ---------------------------------------------------------------- Summary
Write-Host ""
Write-Host "---------------------------------------------"
if ($script:fail -eq 0) { Write-Host "Required tools OK. Warnings: $($script:warn)" -ForegroundColor Green }
else { Write-Host "Missing required items: $($script:fail). Warnings: $($script:warn)" -ForegroundColor Red }
Write-Host "After installing anything with winget, close and reopen PowerShell, then rerun this script."
exit $script:fail