param(
    # Default: pack only (no SSH). Use -RemoteDeploy to upload and run release.ps1 on server.
    [switch]$RemoteDeploy,
    [string]$ServerHost = "",
    [string]$ServerUser = "",
    [string]$ServerDeployRoot = "C:\deploy\stock_quote",
    [string]$ServerReleaseScript = "C:\deploy\stock_quote\scripts\deploy\release.ps1",
    [string]$SshKeyPath = "",
    [string]$RemoteTempDir = "C:\deploy\stock_quote\tmp",
    [string]$ServerNginxHome = "",
    [string]$NpmExe = "npm",
    [string]$PythonExe = "python",
    # Skip admin npm build when set; default runs npm install + npm run build so zip includes admin dist.
    [switch]$SkipAdminBuild,
    # 默认不跑 package.py（避免再生成易混淆的 stock_quote_analyze_v*.zip）。
    # 正式发布物仅为本脚本打出的 stock_quote_release_*.zip。需要旧分发包时再加 -IncludePackagePy。
    [switch]$IncludePackagePy,
    # 兼容旧参数：已默认跳过 package.py，传入 -SkipPackagePy 无额外效果。
    [switch]$SkipPackagePy,
    [string]$PackageProjectRoot = "",
    [string]$PackagePyFormat = "zip",
    [string]$PackagePyOutput = "dist"
)

$ErrorActionPreference = "Stop"

# npm.ps1 plus call operator with npm can misparse $MyInvocation (Unknown command Program or pm).
# Prefer npm.cmd on Windows so behavior matches typing npm at an interactive prompt.
if ($env:OS -eq 'Windows_NT' -and $NpmExe -eq 'npm') {
    $npmCmd = Get-Command npm.cmd -ErrorAction SilentlyContinue
    if ($null -ne $npmCmd) {
        $NpmExe = $npmCmd.Source
    }
}

function Write-Step([string]$Msg) {
    Write-Host "==> $Msg" -ForegroundColor Cyan
}

function Invoke-DeployCommand {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Program,
        [Parameter(Mandatory = $true)]
        [string[]]$Arguments
    )
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw ("Command failed: {0} {1}" -f $Program, ($Arguments -join ' '))
    }
}

function Test-IsDeployExcludedArchiveFile([string]$FileName) {
    $ext = [System.IO.Path]::GetExtension($FileName).ToLowerInvariant()
    return $ext -in @(
        '.log',
        '.xls', '.xlsx', '.xlsm', '.xlsb', '.xltx', '.xltm',
        '.ppt', '.pptx', '.pptm', '.potx', '.potm', '.pps', '.ppsx', '.ppsm'
    )
}

function Convert-FileLineEndingToLf([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) {
        return
    }
    $raw = [System.IO.File]::ReadAllText($Path)
    $lf = $raw -replace "`r`n", "`n" -replace "`r", "`n"
    if ($lf -ne $raw) {
        [System.IO.File]::WriteAllText($Path, $lf, [System.Text.UTF8Encoding]::new($false))
    }
}

$script:DeployZipExcludeFilePatterns = @(
    '.env',
    '*.log',
    '*.xls', '*.xlsx', '*.xlsm', '*.xlsb', '*.xltx', '*.xltm',
    '*.ppt', '*.pptx', '*.pptm', '*.potx', '*.potm', '*.pps', '*.ppsx', '*.ppsm'
)

if ($RemoteDeploy) {
    if ([string]::IsNullOrWhiteSpace($ServerHost) -or [string]::IsNullOrWhiteSpace($ServerUser)) {
        throw "-RemoteDeploy requires -ServerHost and -ServerUser."
    }
}

$projectRoot = Resolve-Path (Join-Path $PSScriptRoot "..\..\")
. (Join-Path $PSScriptRoot "Assert-RequirementsProdMinimal.ps1")
Assert-RequirementsProdMinimalDeps -RequirementsProdPath (Join-Path $projectRoot.Path "requirements-prod.txt")
$timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
$packageName = "stock_quote_release_$timestamp.zip"
$localDist = Join-Path $projectRoot "dist"
$localPackage = Join-Path $localDist $packageName

if (-not (Test-Path -LiteralPath $localDist)) {
    New-Item -ItemType Directory -Path $localDist | Out-Null
}

$adminDir = Join-Path $projectRoot "admin"
$adminPkg = Join-Path $adminDir "package.json"
if (-not $SkipAdminBuild) {
    Write-Step "Admin npm install + npm run build (artifacts included in zip; server needs no npm)"
    if (-not (Test-Path -LiteralPath $adminPkg)) {
        throw "Not found: admin/package.json"
    }
    Push-Location $adminDir
    try {
        Invoke-DeployCommand -Program $NpmExe -Arguments @("install")
        Invoke-DeployCommand -Program $NpmExe -Arguments @("run", "build")
    }
    finally {
        Pop-Location
    }
}
else {
    Write-Step "Skip admin npm (SkipAdminBuild): ensure admin/dist exists from a previous build"
    if (-not (Test-Path -LiteralPath (Join-Path $adminDir "dist"))) {
        Write-Host "[WARN] admin\dist not found; UI may be missing in package." -ForegroundColor Yellow
    }
}

if ($IncludePackagePy -and -not $SkipPackagePy) {
    Write-Step "Run package.py (opt-in; produces stock_quote_analyze_v*.zip)"
    $packageScript = Join-Path $projectRoot "package.py"
    if (-not (Test-Path -LiteralPath $packageScript)) {
        throw "Not found: package.py"
    }
    $projRootForPkg = $projectRoot.Path
    if ($PackageProjectRoot -ne "") {
        $projRootForPkg = (Resolve-Path (Join-Path $projectRoot $PackageProjectRoot)).Path
    }
    Invoke-DeployCommand -Program $PythonExe -Arguments @(
        $packageScript,
        "--format", $PackagePyFormat,
        "--output", $PackagePyOutput,
        "--project-root", $projRootForPkg
    )
}
else {
    Write-Step "Skip package.py (default). Release artifact: dist\stock_quote_release_*.zip only"
}

Write-Step "Create zip archive"
if (Test-Path -LiteralPath $localPackage) {
    Remove-Item -LiteralPath $localPackage -Force
}

# Top-level excludes for zip; subtree rules also in robocopy /XD and /XF (log, Excel, PPT).
$zipExcludePart1 = '.agent', '.auth', '.cursor', '.gemini', '.git', '.github', '.hypothesis', '.idea', '.impeccable', '.kiro', '.pytest_cache', '.qoder', '.superpowers', '.vs', '.venv', '.vscode', '.workbuddy', 'demo', 'dist'
# shared: 运行时目录（env_sync 异步产物等），生产在 /opt/stock_quote/shared，勿打进发布包
# exported_docs: 本地导出的 word/ppt 等，不进发布包
$zipExcludePart2 = 'docs', 'env', 'exported_docs', 'image', 'logs', 'manual_scripts', 'node_modules', 'shared', 'test', 'test-results', 'venv'
$zipExcludeTopLevel = $zipExcludePart1 + $zipExcludePart2
$rootPath = $projectRoot.Path
$zipEntries = [array](Get-ChildItem -LiteralPath $rootPath -Force | Where-Object {
    ($zipExcludeTopLevel -notcontains $_.Name) -and
    ($_.Name -ne '.env') -and
    (-not (Test-IsDeployExcludedArchiveFile $_.Name))
})
if ($zipEntries.Count -eq 0) {
    throw "Nothing to archive (all top-level entries excluded?)."
}

$stagingRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("stock_quote_deploy_" + $timestamp)
if (Test-Path -LiteralPath $stagingRoot) {
    Remove-Item -LiteralPath $stagingRoot -Recurse -Force
}
New-Item -ItemType Directory -Path $stagingRoot | Out-Null

try {
    foreach ($entry in $zipEntries) {
        $targetPath = Join-Path $stagingRoot $entry.Name
        if ($entry.PSIsContainer) {
            $robocopyArgs = @(
                $entry.FullName, $targetPath,
                '/E',
                '/XD', 'node_modules', '__pycache__', '.pytest_cache', '.mypy_cache', '.git', '.agent', '.auth', '.cursor', '.gemini', '.github', '.hypothesis', '.kiro', '.qoder', '.vscode', 'test', 'tests', 'demo', 'docs', 'image', 'logs', 'manual_scripts', 'test-results',
                '/XF'
            ) + $script:DeployZipExcludeFilePatterns + @('/NFL', '/NDL', '/NJH', '/NJS', '/nc', '/ns', '/np')
            & robocopy @robocopyArgs
            if ($LASTEXITCODE -ge 8) {
                throw ("robocopy failed for {0} exit {1}" -f $entry.Name, $LASTEXITCODE)
            }
        }
        else {
            Copy-Item -LiteralPath $entry.FullName -Destination $targetPath -Force
        }
    }

    # Ensure Linux shell scripts are LF in the release package, even if Windows worktree is CRLF.
    Get-ChildItem -LiteralPath $stagingRoot -Recurse -File -Filter *.sh -ErrorAction SilentlyContinue | ForEach-Object {
        Convert-FileLineEndingToLf -Path $_.FullName
    }

    $itemsToZip = @(Get-ChildItem -LiteralPath $stagingRoot -Force)
    if ($itemsToZip.Count -eq 0) {
        throw "Staging folder is empty."
    }
    # 不用 Compress-Archive：其条目多为反斜杠，Linux unzip 会 exit 1，release.sh 在 set -e 下会中断。
    # 用 ZipFile + 正斜杠 entry，便于 Ubuntu/CentOS 直接 unzip。
    Add-Type -AssemblyName System.IO.Compression
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    if (Test-Path -LiteralPath $localPackage) {
        Remove-Item -LiteralPath $localPackage -Force
    }
    $zip = [System.IO.Compression.ZipFile]::Open($localPackage, [System.IO.Compression.ZipArchiveMode]::Create)
    try {
        $stagingFull = (Resolve-Path -LiteralPath $stagingRoot).Path
        Get-ChildItem -LiteralPath $stagingRoot -Recurse -File -Force | ForEach-Object {
            $full = $_.FullName
            $rel = $full.Substring($stagingFull.Length).TrimStart('\', '/')
            $entryName = ($rel -replace '\\', '/')
            [void][System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
                $zip, $full, $entryName, [System.IO.Compression.CompressionLevel]::Optimal)
        }
    }
    finally {
        $zip.Dispose()
    }
}
finally {
    if (Test-Path -LiteralPath $stagingRoot) {
        Remove-Item -LiteralPath $stagingRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}

Write-Host ""
Write-Host "=== Pack finished ===" -ForegroundColor Green
Write-Host ("Release zip: {0}" -f $localPackage)
Write-Host ""

if (-not $RemoteDeploy) {
    Write-Host "Next (manual):" -ForegroundColor Yellow
    Write-Host "  1. Upload this zip to the server (e.g. RDP paste, SMB, or cloud disk)."
    Write-Host "  2. On the server, place the zip where release.ps1 can read it (e.g. under DeployRoot\tmp)."
    Write-Host "  3. Run release.ps1 (adjust -DeployRoot / -NginxHome / -PackagePath to your paths), for example:"
    Write-Host ""
    Write-Host '  powershell -ExecutionPolicy Bypass -File "C:\work\stock_quote_analayze\current\scripts\deploy\release.ps1" `'
    Write-Host ('    -PackagePath "C:\work\stock_quote_analayze\tmp\{0}" `' -f $packageName)
    Write-Host '    -DeployRoot "C:\work\stock_quote_analayze" `'
    Write-Host '    -NginxHome "C:\work\stock_quote_analayze\tools\nginx-1.28.0"'
    Write-Host ""
    Write-Host "  Low-disk / no-NSSM server (pre-built admin in zip):" -ForegroundColor Yellow
    Write-Host '    -ManualProcessDeploy -SkipAdminBuild -SkipHealthCheck'
    Write-Host ""
    exit 0
}

$sshTarget = "$ServerUser@$ServerHost"
$scpArgs = @()
$sshArgs = @()

if ($SshKeyPath -ne "") {
    $scpArgs += '-i', $SshKeyPath
    $sshArgs += '-i', $SshKeyPath
}

Write-Step "Ensure remote temp dir"
$sshEnsureDir = 'powershell -NoProfile -Command "New-Item -ItemType Directory -Force -Path ''' + $RemoteTempDir + ''' | Out-Null"'
Invoke-DeployCommand -Program "ssh" -Arguments ($sshArgs + $sshTarget + $sshEnsureDir)

Write-Step "Upload zip"
$remoteZipPath = Join-Path $RemoteTempDir $packageName
Invoke-DeployCommand -Program "scp" -Arguments ($scpArgs + $localPackage + ($sshTarget + ':' + $remoteZipPath))

Write-Step "Remote release.ps1"
$remotePackage = $remoteZipPath
$remoteCmd = 'powershell -NoProfile -ExecutionPolicy Bypass -File "' + $ServerReleaseScript + '" -PackagePath "' + $remotePackage + '" -DeployRoot "' + $ServerDeployRoot + '"'
if ($ServerNginxHome -ne "") {
    $remoteCmd += ' -NginxHome "' + $ServerNginxHome + '"'
}
Invoke-DeployCommand -Program "ssh" -Arguments ($sshArgs + $sshTarget + $remoteCmd)

Write-Step "Remote deploy done"
Write-Host 'URL: https://www.icemaplecity.com/  |  https://www.icemaplecity.com/admin'
