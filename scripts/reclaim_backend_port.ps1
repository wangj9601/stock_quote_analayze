# Requires: Administrator
# 回收被 Hyper-V / WinNAT 动态占用的后端端口（常见 WinError 10013）。
# 用法（管理员 PowerShell）:
#   .\scripts\reclaim_backend_port.ps1
#   .\scripts\reclaim_backend_port.ps1 -Port 5000

param(
    [int]$Port = 5000
)

$ErrorActionPreference = "Stop"

$isAdmin = ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator
)
if (-not $isAdmin) {
    Write-Host "[ERROR] 请以管理员身份运行本脚本。" -ForegroundColor Red
    exit 1
}

Write-Host "[INFO] 目标端口: $Port"
Write-Host "[INFO] 当前 TCP excludedportrange:"
netsh interface ipv4 show excludedportrange protocol=tcp

$ranges = @()
$raw = netsh interface ipv4 show excludedportrange protocol=tcp
foreach ($line in $raw) {
    $parts = ($line -split '\s+') | Where-Object { $_ -ne '' }
    if ($parts.Count -ge 2 -and $parts[0] -match '^\d+$' -and $parts[1] -match '^\d+$') {
        $start = [int]$parts[0]
        $end = [int]$parts[1]
        if ($start -le $Port -and $Port -le $end) {
            $ranges += [pscustomobject]@{ Start = $start; End = $end }
        }
    }
}

if ($ranges.Count -eq 0) {
    Write-Host "[OK] 端口 $Port 当前不在 excludedportrange 中。可直接启动后端。" -ForegroundColor Green
    exit 0
}

Write-Host "[INFO] 命中保留区间:" -ForegroundColor Yellow
$ranges | ForEach-Object { Write-Host ("  {0}-{1}" -f $_.Start, $_.End) }

Write-Host "[INFO] 停止 WinNAT 以释放动态保留端口..."
Stop-Service -Name winnat -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 1

foreach ($r in $ranges) {
    $count = $r.End - $r.Start + 1
    Write-Host ("[INFO] 尝试删除保留区间 {0}-{1} ..." -f $r.Start, $r.End)
    try {
        netsh interface ipv4 delete excludedportrange protocol=tcp startport=$($r.Start) numberofports=$count | Out-Null
        Write-Host ("[OK] 已删除 {0}-{1}" -f $r.Start, $r.End) -ForegroundColor Green
    } catch {
        Write-Host ("[WARN] 删除 {0}-{1} 失败: {2}" -f $r.Start, $r.End, $_) -ForegroundColor Yellow
    }
}

Write-Host "[INFO] 重启 WinNAT..."
try {
    Start-Service -Name winnat
} catch {
    Write-Host "[WARN] 启动 WinNAT 失败（可忽略若本机不需要）: $_" -ForegroundColor Yellow
}

Write-Host "[INFO] 回收后 excludedportrange:"
netsh interface ipv4 show excludedportrange protocol=tcp

# 探测能否绑定
$ok = $false
try {
    $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Any, $Port)
    $listener.Start()
    $listener.Stop()
    $ok = $true
} catch {
    Write-Host "[ERROR] 仍无法绑定端口 ${Port}: $_" -ForegroundColor Red
    Write-Host "[HINT] 可改用 .env 中 BACKEND_PORT=5050/5200，或重启后再运行本脚本。"
    exit 2
}

if ($ok) {
    Write-Host "[OK] 端口 $Port 已可绑定。请重新运行: python start_backend_api.py" -ForegroundColor Green
    exit 0
}
