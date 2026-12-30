param(
    [switch]$DebugBuild,
    [switch]$RunTests
)

$ErrorActionPreference = "Stop"

$NativeDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = Split-Path -Parent $NativeDir
$RustManifest = Join-Path $NativeDir "rust_core\Cargo.toml"
$CSharpDir = Join-Path $NativeDir "csharp_ui"
$BinDir = Join-Path $NativeDir "bin"
$IconPath = Join-Path $RepoRoot "assets\app.ico"

if (-not (Test-Path $BinDir)) {
    New-Item -ItemType Directory -Path $BinDir | Out-Null
}

function Test-MsvcLinker {
    $cmd = Get-Command link.exe -ErrorAction SilentlyContinue
    if ($null -eq $cmd) { return $false }
    if ($cmd.Source -match 'Git\\usr\\bin|coreutils|msys') { return $false }
    return $true
}

function Find-VcVars64 {
    $vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
    if (Test-Path $vswhere) {
        $found = & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -find "VC\Auxiliary\Build\vcvars64.bat" 2>$null | Select-Object -First 1
        if ($found -and (Test-Path $found)) {
            return $found
        }
    }

    $candidates = @(
        "C:\Program Files\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat",
        "C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat",
        "C:\Program Files\Microsoft Visual Studio\2022\Professional\VC\Auxiliary\Build\vcvars64.bat",
        "C:\Program Files\Microsoft Visual Studio\2022\Enterprise\VC\Auxiliary\Build\vcvars64.bat",
        "C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat",
        "C:\Program Files (x86)\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat",
        "C:\Program Files (x86)\Microsoft Visual Studio\2019\BuildTools\VC\Auxiliary\Build\vcvars64.bat",
        "C:\Program Files (x86)\Microsoft Visual Studio\2019\Community\VC\Auxiliary\Build\vcvars64.bat",
        "C:\Program Files (x86)\Microsoft Visual Studio\2017\BuildTools\VC\Auxiliary\Build\vcvars64.bat"
    )
    foreach ($p in $candidates) {
        if (Test-Path $p) { return $p }
    }
    return $null
}

function Import-VcVarsEnv([string]$VcVarsPath) {
    $tempCmd = "call `"$VcVarsPath`" >nul 2>&1 && set"
    $lines = cmd.exe /d /s /c $tempCmd
    if ($LASTEXITCODE -ne 0) {
        return $false
    }
    foreach ($line in $lines) {
        $eq = $line.IndexOf('=')
        if ($eq -gt 0) {
            $name = $line.Substring(0, $eq)
            $val = $line.Substring($eq + 1)
            if ($name -match '^(PATH|LIB|INCLUDE|LIBPATH|VCINSTALLDIR|VCToolsInstallDir|WindowsSdkDir|WindowsSDKVersion|UCRTVersion|UniversalCRTSdkDir|DevEnvDir)$') {
                Set-Item -Path "Env:$name" -Value $val
            }
        }
    }
    return (Test-MsvcLinker)
}

function Resolve-RustTarget {
    if (Test-MsvcLinker) {
        return @{ Target = $null; Label = "MSVC (link.exe on PATH)" }
    }

    $vcvars = Find-VcVars64
    if ($vcvars) {
        Write-Host "  -> Detected MSVC Build Tools: $vcvars" -ForegroundColor Gray
        if (Import-VcVarsEnv $vcvars) {
            return @{ Target = $null; Label = "MSVC (loaded from vcvars64.bat)" }
        }
    }

    $mingw = Get-Command x86_64-w64-mingw32-gcc.exe -ErrorAction SilentlyContinue
    if (-not $mingw) {
        $mingw = Get-Command gcc.exe -ErrorAction SilentlyContinue
    }
    $installedTargets = @()
    if (Get-Command rustup -ErrorAction SilentlyContinue) {
        $installedTargets = (& rustup target list --installed 2>$null) -split "`r?`n" | ForEach-Object { $_.Trim() }
    }
    if ($mingw -and ($installedTargets -contains "x86_64-pc-windows-gnu")) {
        return @{ Target = "x86_64-pc-windows-gnu"; Label = "GNU/MinGW ($($mingw.Source))" }
    }

    Write-Host ""
    Write-Host "[ERROR] No C/C++ linker found for Rust (MSVC link.exe or MinGW gcc)." -ForegroundColor Red
    Write-Host ""
    Write-Host "Install Visual Studio 2022 Build Tools (Desktop development with C++) with:" -ForegroundColor Yellow
    Write-Host '  winget install --id Microsoft.VisualStudio.2022.BuildTools --override "--wait --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended"' -ForegroundColor White
    Write-Host ""
    Write-Host "Or install manually from: https://visualstudio.microsoft.com/visual-cpp-build-tools/" -ForegroundColor Gray
    Write-Host '  (Check "Desktop development with C++", then re-run Launch_Native_Studio.bat)' -ForegroundColor Gray
    Write-Host ""
    Write-Host "Alternative (if you already have MinGW-w64 gcc on PATH):" -ForegroundColor Gray
    Write-Host "  rustup target add x86_64-pc-windows-gnu" -ForegroundColor White
    Write-Host ""
    exit 1
}

Write-Host "==========================================================" -ForegroundColor DarkYellow
Write-Host " Building Universal Video Downloader - Native Studio" -ForegroundColor White
Write-Host " Stack: Rust Core (cdylib) + C# WPF Desktop (No Browser)" -ForegroundColor Gray
Write-Host "==========================================================" -ForegroundColor DarkYellow

if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) {
    throw "Rust 'cargo' toolchain not found on PATH. Install from https://rustup.rs/"
}

$rustInfo = Resolve-RustTarget
Write-Host "  -> Rust linker backend: $($rustInfo.Label)" -ForegroundColor Gray

$CargoTargetArgs = @()
$TargetSubdir = ""
if ($rustInfo.Target) {
    $CargoTargetArgs = @("--target", $rustInfo.Target)
    $TargetSubdir = "$($rustInfo.Target)\"
}

if ($RunTests) {
    Write-Host "`n[1/3] Running Rust core unit tests..." -ForegroundColor Cyan
    & cargo test --manifest-path $RustManifest @CargoTargetArgs
    if ($LASTEXITCODE -ne 0) {
        throw "Rust unit tests failed (exit $LASTEXITCODE)."
    }
}

Write-Host "`n[2/3] Compiling Rust native core (uvd_native_core.dll)..." -ForegroundColor Cyan
if ($DebugBuild) {
    & cargo build --manifest-path $RustManifest @CargoTargetArgs
    $DllSrc = Join-Path $NativeDir "rust_core\target\${TargetSubdir}debug\uvd_native_core.dll"
} else {
    & cargo build --release --manifest-path $RustManifest @CargoTargetArgs
    $DllSrc = Join-Path $NativeDir "rust_core\target\${TargetSubdir}release\uvd_native_core.dll"
}
if ($LASTEXITCODE -ne 0 -or -not (Test-Path $DllSrc)) {
    throw "Rust build failed or DLL missing: $DllSrc"
}

$DllDst = Join-Path $BinDir "uvd_native_core.dll"
Copy-Item -Path $DllSrc -Destination $DllDst -Force
Write-Host "  -> Copied $DllDst" -ForegroundColor Green

Write-Host "`n[3/3] Compiling C# WPF Native Studio executable..." -ForegroundColor Cyan
$Csc = "C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (-not (Test-Path $Csc)) {
    throw ".NET Framework C# compiler not found at $Csc"
}

$FxDir = "C:\Windows\Microsoft.NET\Framework64\v4.0.30319"
$WpfDir = Join-Path $FxDir "WPF"
$OutExe = Join-Path $BinDir "UniversalVideoDownloaderStudio.exe"

$CsFiles = @(
    (Join-Path $CSharpDir "NativeBridge.cs"),
    (Join-Path $CSharpDir "Models.cs"),
    (Join-Path $CSharpDir "ApiClient.cs"),
    (Join-Path $CSharpDir "BackendSupervisor.cs"),
    (Join-Path $CSharpDir "Theme.cs"),
    (Join-Path $CSharpDir "Views.cs"),
    (Join-Path $CSharpDir "MainWindow.cs"),
    (Join-Path $CSharpDir "Program.cs")
)

$CscArgs = @(
    "/nologo",
    "/target:winexe",
    "/platform:x64",
    "/optimize+",
    "/out:$OutExe",
    "/r:$WpfDir\PresentationFramework.dll",
    "/r:$WpfDir\PresentationCore.dll",
    "/r:$WpfDir\WindowsBase.dll",
    "/r:$FxDir\System.Xaml.dll",
    "/r:$FxDir\System.Net.Http.dll",
    "/r:$FxDir\System.Web.Extensions.dll",
    "/r:$FxDir\System.Windows.Forms.dll",
    "/r:$FxDir\System.Drawing.dll"
)

if (Test-Path $IconPath) {
    $CscArgs += "/win32icon:$IconPath"
}

$CscArgs += $CsFiles

& $Csc @CscArgs
if ($LASTEXITCODE -ne 0 -or -not (Test-Path $OutExe)) {
    throw "C# WPF compilation failed (exit $LASTEXITCODE)."
}

Write-Host "  -> Built $OutExe" -ForegroundColor Green
Write-Host "`nBuild succeeded! Launch with .\Launch_Native_Studio.bat" -ForegroundColor Yellow
