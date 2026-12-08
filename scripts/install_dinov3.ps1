<#
.SYNOPSIS
    Install the DINOv3 backbone package that cpdino / cpdino-vitb need.

.DESCRIPTION
    Cellpose's CPDINO models depend on the separate dinov3 package, which lives
    on GitHub rather than PyPI. A missing dinov3 surfaces late and unhelpfully
    (Cellpose raises "NameError: name 'dinov3_vitl16' is not defined"), so this
    script installs it and proves the import works.

    It tries, in order:
      1. "pip install --no-deps" from a shallow clone (the documented path);
      2. copying the pure-Python package into site-packages, for environments
         where pip cannot create a usable build directory.

    It also points pip's temp and cache paths at a directory inside the
    repository, because a locked-down %TEMP% breaks pip before it starts.

.PARAMETER Python
    Interpreter to install into. Defaults to the repository's .venv, then to
    "python" on PATH.

.PARAMETER TempDir
    Where to clone and build. Defaults to <repo>/.dinov3-build (gitignored).

.PARAMETER SourceUrl
    Git URL to clone. Override for a mirror or a proxy.

.PARAMETER Force
    Reinstall even when dinov3 already imports.

.PARAMETER KeepSource
    Keep the clone after a successful install.

.EXAMPLE
    .\scripts\install_dinov3.ps1

.EXAMPLE
    .\scripts\install_dinov3.ps1 -Python D:\conda\envs\cellpose\python.exe -Force
#>
[CmdletBinding()]
param(
    [string]$Python,
    [string]$TempDir,
    [string]$SourceUrl = "https://github.com/facebookresearch/dinov3",
    [switch]$Force,
    [switch]$KeepSource
)

# Native tools (pip, git, python -c) write progress and tracebacks to stderr.
# With 'Stop' Windows PowerShell turns that into a terminating error before we
# can read $LASTEXITCODE, so failures are checked explicitly instead.
$ErrorActionPreference = "Continue"

$repoRoot = Split-Path -Parent $PSScriptRoot

function Write-Step {
    param([string]$Message)
    Write-Host "==> $Message" -ForegroundColor Cyan
}

function Write-Note {
    param([string]$Message)
    Write-Host "    $Message" -ForegroundColor DarkGray
}

function Invoke-Captured {
    <#
        Run a native command, swallow its output, and return its exit code.
        Used for probes where output is noise (does this import work?).
    #>
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [Parameter(ValueFromRemainingArguments = $true)][string[]]$Arguments
    )

    & $FilePath @Arguments 2>$null | Out-Null
    return $LASTEXITCODE
}

function Test-Dinov3 {
    param([string]$Interpreter)

    $code = Invoke-Captured -FilePath $Interpreter -Arguments @(
        "-c", "from dinov3.hub.backbones import dinov3_vitl16, dinov3_vitb16"
    )
    return ($code -eq 0)
}

# ---------------------------------------------------------------- 0. interpreter
$candidates = @()
if ($Python) {
    $candidates += $Python
}
else {
    $candidates += (Join-Path $repoRoot ".venv\Scripts\python.exe")
    $onPath = Get-Command python -ErrorAction SilentlyContinue
    if ($onPath) { $candidates += $onPath.Source }
}

$pythonPath = $null
foreach ($candidate in $candidates) {
    if (-not (Test-Path -LiteralPath $candidate)) { continue }
    # A Windows Store "python.exe" is a 0-byte stub that cannot import anything.
    $code = Invoke-Captured -FilePath $candidate -Arguments @(
        "-c", "import sys; print(sys.version.split()[0])"
    )
    if ($code -eq 0) {
        $pythonPath = (Resolve-Path -LiteralPath $candidate).Path
        break
    }
}
if (-not $pythonPath) {
    Write-Host "No working Python found. Pass -Python <path to python.exe>." -ForegroundColor Red
    exit 1
}

Write-Step "Interpreter: $pythonPath"

$torchCode = Invoke-Captured -FilePath $pythonPath -Arguments @(
    "-c", "import torch; print(torch.__version__)"
)
if ($torchCode -ne 0) {
    Write-Host "That interpreter cannot import torch. Install the Cellpose extra first:" -ForegroundColor Red
    Write-Host "    `"$pythonPath`" -m pip install -e `".[cellpose]`"" -ForegroundColor Yellow
    exit 1
}
$torchVersion = (& $pythonPath -c "import torch; print(torch.__version__)" 2>$null)
Write-Step "torch: $torchVersion"

if ((Test-Dinov3 -Interpreter $pythonPath) -and -not $Force) {
    Write-Step "dinov3 is already installed. Nothing to do."
    Write-Note "Use -Force to reinstall it anyway."
    & $pythonPath -m organelle_trace.cli models list 2>$null
    exit 0
}

# ---------------------------------------------------------------- 1. work dir
if (-not $TempDir) {
    $TempDir = Join-Path $repoRoot ".dinov3-build"
}
New-Item -ItemType Directory -Force -Path $TempDir | Out-Null

# pip fails early when %TEMP% is not writable; give it somewhere it controls.
$env:TMP = $TempDir
$env:TEMP = $TempDir
$env:PIP_NO_CACHE_DIR = "1"
Write-Step "Work directory: $TempDir"

# ---------------------------------------------------------------- 2. clone
$source = Join-Path $TempDir "dinov3-src"
$packageDir = Join-Path $source "dinov3"
if (Test-Path -LiteralPath $packageDir) {
    Write-Step "Reusing existing clone."
}
else {
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
        Write-Host "git is not on PATH. Install git, or run:" -ForegroundColor Red
        Write-Host "    `"$pythonPath`" -m pip install --no-deps git+$SourceUrl" -ForegroundColor Yellow
        exit 1
    }
    if (Test-Path -LiteralPath $source) {
        Remove-Item -LiteralPath $source -Recurse -Force
    }
    Write-Step "Cloning $SourceUrl"
    & git clone --depth 1 $SourceUrl $source
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $packageDir)) {
        Write-Host "Clone failed or the repository has no 'dinov3' package directory." -ForegroundColor Red
        Write-Host "Check network/proxy, or install from a local copy:" -ForegroundColor Yellow
        Write-Host "    `"$pythonPath`" -m pip install --no-deps <path-to-dinov3>" -ForegroundColor Yellow
        exit 1
    }
}

# ---------------------------------------------------------------- 3. install
$method = "pip install --no-deps"
Write-Step "Installing with pip --no-deps (the declared deps can pull a second torch)"
& $pythonPath -m pip install --no-deps --no-cache-dir --disable-pip-version-check $source
$pipCode = $LASTEXITCODE

if ($pipCode -ne 0) {
    Write-Step "pip could not finish; falling back to copying the package"
    # site.getsitepackages() lists the venv root first on Windows; purelib is
    # the only path that always ends in site-packages.
    $sitePackages = (& $pythonPath -c "import sysconfig; print(sysconfig.get_paths()['purelib'])" 2>$null)
    if ($LASTEXITCODE -ne 0 -or -not $sitePackages) {
        Write-Host "Could not locate site-packages for that interpreter." -ForegroundColor Red
        exit 1
    }
    $destination = Join-Path $sitePackages.Trim() "dinov3"
    if (Test-Path -LiteralPath $destination) {
        Remove-Item -LiteralPath $destination -Recurse -Force
    }
    Copy-Item -LiteralPath $packageDir -Destination $destination -Recurse -Force
    $method = "copied into site-packages"
    Write-Note "Copied to $destination"
    Write-Note "pip does not know about this copy; a rebuilt venv needs this script again."
}

# ---------------------------------------------------------------- 4. verify
if (-not (Test-Dinov3 -Interpreter $pythonPath)) {
    Write-Host "dinov3 still does not import. Inspect the messages above." -ForegroundColor Red
    exit 1
}
Write-Step "Verified: from dinov3.hub.backbones import dinov3_vitl16, dinov3_vitb16"
Write-Note "installed via $method"

# ---------------------------------------------------------------- 5. report
Write-Step "Model status"
& $pythonPath -m organelle_trace.cli models list 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Note "organelle-trace is not installed in this interpreter; skipped the status listing."
}

# ---------------------------------------------------------------- 6. cleanup
if (-not $KeepSource) {
    Remove-Item -LiteralPath $source -Recurse -Force -ErrorAction SilentlyContinue
    Write-Note "Removed the clone (keep it with -KeepSource)."
}

Write-Step "Done. cpdino and cpdino-vitb are usable in this interpreter."
exit 0
