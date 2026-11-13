<#
Sentrix one-click installer (Windows 10/11).

Run through Install_Sentrix.bat. Safe to run again: it reuses the existing
virtual environment and only installs what is missing.

  1. Finds Python 3.10-3.13, or installs Python 3.13 for the current user (winget).
  2. Creates venv\ in the Sentrix folder (Sentrix.bat and Launch_Sentrix.vbs use it).
  3. Installs PyTorch: the CUDA build when an NVIDIA GPU is present, else the CPU build.
  4. Installs requirements.txt.
  5. Checks the model files, creates .env from .env.example, runs a hardware check.
  6. Creates Desktop and Start Menu shortcuts.

Options:  -ForceCpu   install the CPU build of PyTorch even with an NVIDIA GPU
          -NoShortcut skip the shortcuts
#>
param(
    [switch]$ForceCpu,
    [switch]$NoShortcut
)

# Native tools (pip, py, nvidia-smi) write to stderr; "Stop" would turn that into errors in
# Windows PowerShell 5.1, so failures are detected from exit codes instead (see Run).
$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $PSScriptRoot
$LogFile = Join-Path $PSScriptRoot "install.log"
$Venv = Join-Path $Root "venv"
$VenvPython = Join-Path $Venv "Scripts\python.exe"
$SupportedMinors = @(13, 12, 11, 10)          # Python 3.x versions all dependencies ship wheels for

Start-Transcript -Path $LogFile -Force | Out-Null

function Step($n, $text) { Write-Host ""; Write-Host "[$n/6] $text" -ForegroundColor Cyan }
function Ok($text)   { Write-Host "    [OK] $text" -ForegroundColor Green }
function Warn($text) { Write-Host "    [WARNING] $text" -ForegroundColor Yellow }
function Fail($text) {
    Write-Host "    [ERROR] $text" -ForegroundColor Red
    Stop-Transcript | Out-Null
    exit 1
}

# Runs a native command and fails the install on a non-zero exit code.
function Run($exe, [string[]]$arguments, $what) {
    & $exe @arguments
    if ($LASTEXITCODE -ne 0) { Fail "$what failed (exit code $LASTEXITCODE)." }
}

function Get-PythonMinor($exe, [string[]]$prefix) {
    try {
        $out = & $exe @prefix -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
        if ($LASTEXITCODE -eq 0 -and $out -match '^3\.(\d+)$') { return [int]$Matches[1] }
    } catch {}
    return $null
}

# Returns @{Exe=...; Prefix=@(...)} for a supported Python, or $null.
function Find-Python {
    if (Get-Command py -ErrorAction SilentlyContinue) {
        foreach ($minor in $SupportedMinors) {
            if ((Get-PythonMinor "py" @("-3.$minor")) -eq $minor) { return @{ Exe = "py"; Prefix = @("-3.$minor") } }
        }
    }
    $candidates = @()
    foreach ($minor in $SupportedMinors) {
        $candidates += Join-Path $env:LOCALAPPDATA "Programs\Python\Python3$minor\python.exe"
        $candidates += "C:\Python3$minor\python.exe"
        $candidates += Join-Path $env:ProgramFiles "Python3$minor\python.exe"
    }
    $onPath = Get-Command python -ErrorAction SilentlyContinue
    # The WindowsApps "python" is the Microsoft Store stub, not an installed Python.
    if ($onPath -and $onPath.Source -notmatch "WindowsApps") { $candidates += $onPath.Source }
    foreach ($exe in $candidates) {
        if ((Test-Path $exe) -and ($SupportedMinors -contains (Get-PythonMinor $exe @()))) {
            return @{ Exe = $exe; Prefix = @() }
        }
    }
    return $null
}

# Highest CUDA version the installed NVIDIA driver supports, e.g. 12.4; $null without a GPU.
function Get-DriverCudaVersion {
    $smi = Get-Command nvidia-smi -ErrorAction SilentlyContinue
    if (-not $smi) {
        $fallback = Join-Path $env:SystemRoot "System32\nvidia-smi.exe"
        if (-not (Test-Path $fallback)) { return $null }
        $smi = $fallback
    } else { $smi = $smi.Source }
    try {
        $text = (& $smi 2>$null) -join "`n"
        if ($text -match 'CUDA Version:\s*(\d+)\.(\d+)') { return [version]"$($Matches[1]).$($Matches[2])" }
    } catch {}
    return $null
}

# The PyTorch wheel index for a driver: the newest CUDA build the driver can run.
function Get-TorchIndex($cuda) {
    $builds = @(
        @{ Min = [version]"13.0"; Tag = "cu130" },
        @{ Min = [version]"12.8"; Tag = "cu128" },
        @{ Min = [version]"12.6"; Tag = "cu126" },
        @{ Min = [version]"12.4"; Tag = "cu124" },
        @{ Min = [version]"12.1"; Tag = "cu121" },
        @{ Min = [version]"11.8"; Tag = "cu118" }
    )
    foreach ($b in $builds) {
        if ($cuda -ge $b.Min) { return @{ Tag = $b.Tag; Url = "https://download.pytorch.org/whl/$($b.Tag)" } }
    }
    return $null
}

Write-Host "Sentrix folder: $Root"
Write-Host "Log file:       $LogFile"

# ---------------------------------------------------------------------------
Step 1 "Looking for Python 3.10 - 3.13"
$python = Find-Python
if (-not $python) {
    Warn "No supported Python found. Installing Python 3.13 for this user..."
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        Fail "winget is not available. Install Python 3.13 from https://www.python.org/downloads/ (tick 'Add python.exe to PATH'), then run this installer again."
    }
    & winget install -e --id Python.Python.3.13 --scope user --silent --accept-package-agreements --accept-source-agreements
    $python = Find-Python
    if (-not $python) {
        Fail "Python was installed but could not be found. Close this window, open a new one and run the installer again."
    }
}
$pyVersion = & $python.Exe @($python.Prefix) -c "import sys; print(sys.version.split()[0])"
Ok "Python $pyVersion ($($python.Exe) $($python.Prefix -join ' '))"

# ---------------------------------------------------------------------------
Step 2 "Creating the virtual environment (venv)"
if (Test-Path $VenvPython) {
    $venvMinor = Get-PythonMinor $VenvPython @()
    if ($SupportedMinors -contains $venvMinor) {
        Ok "Reusing existing venv (Python 3.$venvMinor)"
    } else {
        Warn "Existing venv uses an unsupported Python; recreating it."
        Remove-Item -Recurse -Force $Venv -ErrorAction Stop
    }
}
if (-not (Test-Path $VenvPython)) {
    Run $python.Exe (@($python.Prefix) + @("-m", "venv", $Venv)) "Creating the venv"
    Ok "Created $Venv"
}
Run $VenvPython @("-m", "pip", "install", "--upgrade", "pip", "wheel", "setuptools", "--quiet") "Upgrading pip"

# ---------------------------------------------------------------------------
Step 3 "Installing PyTorch"
$cuda = Get-DriverCudaVersion
$index = $null
if ($cuda -and -not $ForceCpu) { $index = Get-TorchIndex $cuda }

if ($index) {
    Ok "NVIDIA GPU found (driver supports CUDA $cuda) - installing the GPU build ($($index.Tag), about 2.5 GB)"
} else {
    if ($cuda -and -not $ForceCpu) { Warn "NVIDIA driver is too old for current PyTorch GPU builds (CUDA $cuda). Update the driver from nvidia.com for GPU speed." }
    elseif (-not $cuda) { Ok "No NVIDIA GPU found - installing the CPU build" }
    $index = @{ Tag = "cpu"; Url = "https://download.pytorch.org/whl/cpu" }
}

# Replace a torch build of the wrong kind (CPU build on a GPU machine, or the reverse).
$current = & $VenvPython -c "import torch; print(torch.__version__)" 2>$null
$wantCuda = $index.Tag -ne "cpu"
if ($LASTEXITCODE -eq 0 -and $current) {
    $haveCuda = $current -match '\+cu\d+'
    if ($haveCuda -eq $wantCuda) {
        Ok "PyTorch $current already installed"
    } else {
        Warn "Replacing PyTorch $current with the $($index.Tag) build"
        Run $VenvPython @("-m", "pip", "uninstall", "-y", "torch", "torchvision") "Removing the old PyTorch"
        $current = $null
    }
} else { $current = $null }

if (-not $current) {
    Run $VenvPython @("-m", "pip", "install", "torch", "torchvision", "--index-url", $index.Url) "Installing PyTorch"
}

# ---------------------------------------------------------------------------
Step 4 "Installing Sentrix dependencies (requirements.txt)"
Run $VenvPython @("-m", "pip", "install", "-r", (Join-Path $Root "requirements.txt"), "psutil") "Installing requirements"
Ok "Dependencies installed"

# ---------------------------------------------------------------------------
Step 5 "Checking models, configuration and hardware"
$models = @(
    @{ Path = "models\koushim_plate.pt"; Why = "trained number plate detector. Without it Sentrix falls back to a much less reliable classical plate finder." },
    @{ Path = "models\yolov8n.pt";       Why = "vehicle detector (downloaded automatically on first run if missing)." }
)
foreach ($m in $models) {
    if (Test-Path (Join-Path $Root $m.Path)) { Ok "$($m.Path) present" }
    else { Warn "$($m.Path) is MISSING - $($m.Why) Copy it from the original Sentrix package." }
}

$envFile = Join-Path $Root ".env"
if (-not (Test-Path $envFile)) {
    Copy-Item (Join-Path $Root ".env.example") $envFile
    Ok "Created .env from .env.example - edit it to add your AWS / Cognito settings"
} else {
    Ok ".env already exists (left unchanged)"
}

& $VenvPython (Join-Path $PSScriptRoot "check_system.py") --apply-profile
if ($LASTEXITCODE -ne 0) { Warn "The hardware check reported a problem (see above)." }

# ---------------------------------------------------------------------------
Step 6 "Creating shortcuts"
if ($NoShortcut) {
    Ok "Skipped (-NoShortcut)"
} else {
    $shell = New-Object -ComObject WScript.Shell
    $targets = @(
        [Environment]::GetFolderPath("Desktop"),                     # follows OneDrive desktop redirection
        (Join-Path ([Environment]::GetFolderPath("Programs")) "Sentrix")
    )
    foreach ($dir in $targets) {
        if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir | Out-Null }
        $lnk = $shell.CreateShortcut((Join-Path $dir "Sentrix.lnk"))
        $lnk.TargetPath = Join-Path $Root "Sentrix.bat"
        $lnk.WorkingDirectory = $Root
        $lnk.IconLocation = "$(Join-Path $Root 'sentrix_icon.ico'),0"
        $lnk.Description = "Sentrix - AI Vehicle & Number Plate Detection"
        $lnk.Save()
        Ok "Shortcut created in $dir"
    }
}

Write-Host ""
Write-Host "===================================================================" -ForegroundColor Green
Write-Host "  Sentrix is installed. Start it from the 'Sentrix' desktop shortcut" -ForegroundColor Green
Write-Host "  or by double-clicking Sentrix.bat." -ForegroundColor Green
Write-Host "===================================================================" -ForegroundColor Green
Stop-Transcript | Out-Null
exit 0
