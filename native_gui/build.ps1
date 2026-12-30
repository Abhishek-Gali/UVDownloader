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

Write-Host "==========================================================" -ForegroundColor DarkYellow
Write-Host " Building Universal Video Downloader - Native Studio" -ForegroundColor White
Write-Host " Stack: Rust Core (cdylib) + C# WPF Desktop (No Browser)" -ForegroundColor Gray
Write-Host "==========================================================" -ForegroundColor DarkYellow

if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) {
    throw "Rust 'cargo' toolchain not found on PATH."
}

if ($RunTests) {
    Write-Host "`n[1/3] Running Rust core unit tests..." -ForegroundColor Cyan
    & cargo test --manifest-path $RustManifest
    if ($LASTEXITCODE -ne 0) {
        throw "Rust unit tests failed (exit $LASTEXITCODE)."
    }
}

Write-Host "`n[2/3] Compiling Rust native core (uvd_native_core.dll)..." -ForegroundColor Cyan
if ($DebugBuild) {
    & cargo build --manifest-path $RustManifest
    $DllSrc = Join-Path $NativeDir "rust_core\target\debug\uvd_native_core.dll"
} else {
    & cargo build --release --manifest-path $RustManifest
    $DllSrc = Join-Path $NativeDir "rust_core\target\release\uvd_native_core.dll"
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
