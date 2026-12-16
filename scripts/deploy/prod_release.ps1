# Prod one-click release: pick latest zip under DeployRoot\tmp, then call release.ps1
# After current is switched, run scripts\db_migrate.py upgrade --yes so schema
# matches the new package. Skip with -SkipDbMigrate.
# Usage on prod:
#   powershell -ExecutionPolicy Bypass -File .\scripts\deploy\prod_release.ps1
#   or double-click prod_release.bat at DeployRoot / current root
#   powershell -ExecutionPolicy Bypass -File .\scripts\deploy\prod_release.ps1 -SkipDbMigrate

param(
    [string]$DeployRoot = "C:\work\stock_quote_analayze",
    [string]$PythonExe = "C:\Users\Administrator\AppData\Local\Programs\Python\Python313\python.exe",
    [string]$NginxHome = "C:\work\stock_quote_analayze\tools\nginx-1.28.0",
    [string]$TmpDir = "",
    [string]$PackagePath = "",
    [string]$ReleaseScript = "",
    [switch]$WhatIf,
    # 默认在 release 成功后执行 alembic upgrade；跳过则加 -SkipDbMigrate
    [switch]$SkipDbMigrate
)

$ErrorActionPreference = "Stop"

function Write-Step([string]$Msg) {
    Write-Host "==> $Msg" -ForegroundColor Cyan
}

try {
    if ([string]::IsNullOrWhiteSpace($TmpDir)) {
        $TmpDir = Join-Path $DeployRoot "tmp"
    }

    # Prefer sibling release.ps1 (works under current\scripts\deploy)
    if ([string]::IsNullOrWhiteSpace($ReleaseScript)) {
        $sibling = Join-Path $PSScriptRoot "release.ps1"
        $underRoot = Join-Path $DeployRoot "scripts\deploy\release.ps1"
        if (Test-Path -LiteralPath $sibling) {
            $ReleaseScript = $sibling
        }
        else {
            $ReleaseScript = $underRoot
        }
    }

    Write-Host "========================================"
    Write-Host " Prod Release"
    Write-Host " DeployRoot : $DeployRoot"
    Write-Host " TmpDir     : $TmpDir"
    Write-Host " Release    : $ReleaseScript"
    Write-Host " PythonExe  : $PythonExe"
    Write-Host " DbMigrate  : $(if ($SkipDbMigrate) { 'skip' } else { 'alembic upgrade (default)' })"
    Write-Host "========================================"
    Write-Host ""

    if (-not (Test-Path -LiteralPath $ReleaseScript)) {
        throw "release.ps1 not found: $ReleaseScript"
    }

    if (-not (Test-Path -LiteralPath $TmpDir)) {
        throw "tmp dir not found: $TmpDir"
    }

    if ([string]::IsNullOrWhiteSpace($PackagePath)) {
        Write-Step "Find latest package by name date: $TmpDir\stock_quote_release_*.zip"
        $latest = Get-ChildItem -LiteralPath $TmpDir -Filter "stock_quote_release_*.zip" -File -ErrorAction SilentlyContinue |
            Sort-Object Name -Descending |
            Select-Object -First 1

        if ($null -eq $latest) {
            throw "No zip matched: $TmpDir\stock_quote_release_*.zip"
        }

        $PackagePath = $latest.FullName
        Write-Host ("Selected (by name date): {0}" -f $PackagePath) -ForegroundColor Green
        Write-Host ("Modified               : {0}" -f $latest.LastWriteTime.ToString("yyyy-MM-dd HH:mm:ss"))
        Write-Host ("Size                   : {0:N2} MB" -f ($latest.Length / 1MB))
    }
    else {
        if (-not (Test-Path -LiteralPath $PackagePath)) {
            throw "PackagePath not found: $PackagePath"
        }
        Write-Host ("Using    : {0}" -f $PackagePath) -ForegroundColor Green
    }

    Write-Host ""
    Write-Step "Invoke release.ps1"
    Write-Host "  -PackagePath `"$PackagePath`""
    Write-Host "  -DeployRoot `"$DeployRoot`""
    Write-Host "  -PythonExe `"$PythonExe`""
    Write-Host "  -NginxHome `"$NginxHome`""
    Write-Host "  -ManualProcessDeploy"
    Write-Host "  -SkipHealthCheck"
    Write-Host "  -AllowScriptPathMismatch"
    Write-Host ""

    if ($WhatIf) {
        Write-Host "[WhatIf] Preview only; release not executed." -ForegroundColor Yellow
        if (-not $SkipDbMigrate) {
            $previewCurrent = Join-Path $DeployRoot "current"
            Write-Host ("[WhatIf] Would run: cd /d {0} && {1} scripts\db_migrate.py upgrade --yes" -f $previewCurrent, $PythonExe) -ForegroundColor Yellow
        }
        exit 0
    }

    $args = @(
        "-NoProfile",
        "-ExecutionPolicy", "Bypass",
        "-File", $ReleaseScript,
        "-PackagePath", $PackagePath,
        "-DeployRoot", $DeployRoot,
        "-PythonExe", $PythonExe,
        "-NginxHome", $NginxHome,
        "-ManualProcessDeploy",
        "-SkipHealthCheck",
        "-AllowScriptPathMismatch"
    )
    $p = Start-Process -FilePath "powershell.exe" -ArgumentList $args -Wait -PassThru -NoNewWindow
    if ($null -eq $p -or $p.ExitCode -ne 0) {
        $code = if ($null -eq $p) { -1 } else { $p.ExitCode }
        throw ("release.ps1 failed, exit code: {0}" -f $code)
    }

    if (-not $SkipDbMigrate) {
        Write-Host ""
        Write-Step "Alembic upgrade (scripts\db_migrate.py upgrade --yes)"
        # 必须在发布切换 current 之后执行，才能用到新包里的 revision。
        # db_migrate.py 按脚本路径定位项目根；仍切到 current，保证 .env / alembic 相对路径一致。
        $currentRoot = Join-Path $DeployRoot "current"
        $migrateScript = Join-Path $currentRoot "scripts\db_migrate.py"
        if (-not (Test-Path -LiteralPath $currentRoot)) {
            throw "current dir not found after release: $currentRoot"
        }
        if (-not (Test-Path -LiteralPath $migrateScript)) {
            throw "db_migrate.py not found: $migrateScript"
        }
        if (-not (Test-Path -LiteralPath $PythonExe)) {
            throw "PythonExe not found: $PythonExe"
        }

        $migrateProc = Start-Process -FilePath $PythonExe `
            -ArgumentList @("scripts\db_migrate.py", "upgrade", "--yes") `
            -WorkingDirectory $currentRoot `
            -Wait -PassThru -NoNewWindow
        if ($null -eq $migrateProc -or $migrateProc.ExitCode -ne 0) {
            $migrateCode = if ($null -eq $migrateProc) { -1 } else { $migrateProc.ExitCode }
            throw ("db_migrate.py upgrade failed, exit code: {0}" -f $migrateCode)
        }
        Write-Host "[OK] Alembic upgrade completed." -ForegroundColor Green
    }
    else {
        Write-Host "[WARN] SkipDbMigrate: schema was not upgraded. Run scripts\db_migrate.py upgrade --yes before using new tables." -ForegroundColor Yellow
    }

    Write-Host ""
    Write-Host "=== Prod release completed ===" -ForegroundColor Green
    exit 0
}
catch {
    Write-Host ""
    Write-Host ("[ERROR] {0}" -f $_.Exception.Message) -ForegroundColor Red
    exit 1
}
