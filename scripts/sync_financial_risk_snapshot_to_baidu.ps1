# -*- coding: utf-8 -*-
# 一键将阿里云 stock_financial_risk_snapshot 表数据同步到百度云 PostgreSQL（幂等 upsert，不触发外部 API）
# 用法（仓库根目录）：
#   powershell -ExecutionPolicy Bypass -File .\scripts\sync_financial_risk_snapshot_to_baidu.ps1

param(
    [string]$AliyunHost = "47.99.185.87",
    [string]$AliyunUser = "root",
    [string]$BaiduHost = "106.12.156.20",
    [string]$BaiduUser = "administrator"
)

$ErrorActionPreference = "Stop"

$aliyunKey = Join-Path $env:USERPROFILE ".ssh\qidianspacetime-2023-12-30.pem"
$baiduKey = Join-Path $env:USERPROFILE ".ssh\id_ed25519"
if (-not (Test-Path $baiduKey)) { $baiduKey = Join-Path $env:USERPROFILE ".ssh\id_rsa" }

$localCsv = Join-Path $env:TEMP "stock_financial_risk_snapshot_export.csv"
$localGz = "$localCsv.gz"

Write-Host "==> 1/3 从阿里云导出 stock_financial_risk_snapshot..." -ForegroundColor Cyan
$exportPy = @'
import sys, gzip, csv
sys.path.insert(0, "/opt/stock_quote/current")
from sqlalchemy import text
from backend_core.database.db import SessionLocal

cols = [
    "code", "report_date", "ann_date", "report_type", "ts_code", "source",
    "total_revenue", "revenue", "deducted_revenue", "operating_cost", "gross_margin_pct",
    "total_profit", "net_profit", "deducted_net_profit",
    "total_assets", "total_liabilities", "net_assets", "debt_to_asset_ratio",
    "monetary_funds", "short_term_debt",
    "non_current_liab_due_1y", "short_bond_payable", "long_term_debt", "interest_bearing_debt",
    "accounts_receivable", "other_receivables", "other_receivables_source", "inventory",
    "goodwill", "goodwill_to_net_assets_ratio",
    "interest_income", "interest_expense", "operating_cash_flow",
    "pledge_ratio", "audit_opinion", "is_non_standard_audit",
    "internal_control_opinion", "is_non_standard_ic_audit", "audit_ann_date",
]
db = SessionLocal()
rows = db.execute(text(f"SELECT {', '.join(cols)} FROM stock_financial_risk_snapshot ORDER BY code, report_date")).fetchall()
with gzip.open("/tmp/stock_financial_risk_snapshot_export.csv.gz", "wt", encoding="utf-8", newline="") as f:
    w = csv.writer(f)
    w.writerow(cols)
    for r in rows:
        w.writerow(["" if v is None else v for v in r])
db.close()
print(f"EXPORTED_ROWS={len(rows)}")
'@
$tmpExp = Join-Path $env:TEMP "_export_fin_risk.py"
$exportPy | Set-Content -Path $tmpExp -Encoding UTF8
scp -i $aliyunKey -o StrictHostKeyChecking=no $tmpExp "${AliyunUser}@${AliyunHost}:/tmp/_export_fin_risk.py" | Out-Null
if ($LASTEXITCODE -ne 0) { throw "上传导出脚本到阿里云失败" }
ssh -i $aliyunKey -o BatchMode=yes -o StrictHostKeyChecking=no "${AliyunUser}@${AliyunHost}" "bash /opt/stock_quote/run_prod.sh /tmp/_export_fin_risk.py && rm -f /tmp/_export_fin_risk.py"
if ($LASTEXITCODE -ne 0) { throw "阿里云导出失败" }
scp -i $aliyunKey -o StrictHostKeyChecking=no "${AliyunUser}@${AliyunHost}:/tmp/stock_financial_risk_snapshot_export.csv.gz" $localGz | Out-Null
if ($LASTEXITCODE -ne 0) { throw "下载导出文件失败" }
ssh -i $aliyunKey -o BatchMode=yes -o StrictHostKeyChecking=no "${AliyunUser}@${AliyunHost}" "rm -f /tmp/stock_financial_risk_snapshot_export.csv.gz"

Write-Host "==> 2/3 上传到百度云并幂等导入..." -ForegroundColor Cyan
$importPy = @'
import csv, gzip
from sqlalchemy import text
from backend_core.database.db import SessionLocal

cols = [
    "code", "report_date", "ann_date", "report_type", "ts_code", "source",
    "total_revenue", "revenue", "deducted_revenue", "operating_cost", "gross_margin_pct",
    "total_profit", "net_profit", "deducted_net_profit",
    "total_assets", "total_liabilities", "net_assets", "debt_to_asset_ratio",
    "monetary_funds", "short_term_debt",
    "non_current_liab_due_1y", "short_bond_payable", "long_term_debt", "interest_bearing_debt",
    "accounts_receivable", "other_receivables", "other_receivables_source", "inventory",
    "goodwill", "goodwill_to_net_assets_ratio",
    "interest_income", "interest_expense", "operating_cash_flow",
    "pledge_ratio", "audit_opinion", "is_non_standard_audit",
    "internal_control_opinion", "is_non_standard_ic_audit", "audit_ann_date",
]
float_cols = {
    "total_revenue", "revenue", "deducted_revenue", "operating_cost", "gross_margin_pct",
    "total_profit", "net_profit", "deducted_net_profit",
    "total_assets", "total_liabilities", "net_assets", "debt_to_asset_ratio",
    "monetary_funds", "short_term_debt",
    "non_current_liab_due_1y", "short_bond_payable", "long_term_debt", "interest_bearing_debt",
    "accounts_receivable", "other_receivables", "inventory",
    "goodwill", "goodwill_to_net_assets_ratio",
    "interest_income", "interest_expense", "operating_cash_flow", "pledge_ratio",
}
upsert_sql = text(f"""
    INSERT INTO stock_financial_risk_snapshot ({', '.join(cols)}, update_time)
    VALUES ({', '.join(':' + c for c in cols)}, CURRENT_TIMESTAMP)
    ON CONFLICT (code, report_date) DO UPDATE SET
        {', '.join(f"{c} = COALESCE(EXCLUDED.{c}, stock_financial_risk_snapshot.{c})" for c in cols if c not in ('code', 'report_date'))},
        update_time = CURRENT_TIMESTAMP
""")
db = SessionLocal()
batch = []
total = 0
with gzip.open(r"C:\work\stock_quote_analayze\tmp\stock_financial_risk_snapshot_export.csv.gz", "rt", encoding="utf-8") as f:
    reader = csv.DictReader(f)
    for row in reader:
        rec = {}
        for c in cols:
            v = row.get(c, "")
            if v == "":
                rec[c] = None
            elif c in float_cols:
                rec[c] = float(v)
            elif c == "is_non_standard_audit":
                rec[c] = v.lower() in ("true", "1", "t", "yes")
            else:
                rec[c] = v
        batch.append(rec)
        if len(batch) >= 500:
            db.execute(upsert_sql, batch)
            db.commit()
            total += len(batch)
            batch.clear()
    if batch:
        db.execute(upsert_sql, batch)
        db.commit()
        total += len(batch)
codes, cnt = db.execute(text("SELECT COUNT(DISTINCT code), COUNT(*) FROM stock_financial_risk_snapshot")).fetchone()
db.close()
print(f"IMPORTED_ROWS={total}, BAIDU_DB_CODES={codes}, BAIDU_DB_ROWS={cnt}")
'@
$tmpImp = Join-Path $env:TEMP "_import_fin_risk.py"
$importPy | Set-Content -Path $tmpImp -Encoding UTF8
scp -i $baiduKey -o StrictHostKeyChecking=no $localGz "${BaiduUser}@${BaiduHost}:C:/work/stock_quote_analayze/tmp/stock_financial_risk_snapshot_export.csv.gz" | Out-Null
if ($LASTEXITCODE -ne 0) { throw "上传导出文件到百度云失败" }
scp -i $baiduKey -o StrictHostKeyChecking=no $tmpImp "${BaiduUser}@${BaiduHost}:C:/work/stock_quote_analayze/tmp/_import_fin_risk.py" | Out-Null
if ($LASTEXITCODE -ne 0) { throw "上传导入脚本到百度云失败" }
ssh -i $baiduKey -o BatchMode=yes -o StrictHostKeyChecking=no "${BaiduUser}@${BaiduHost}" "set PYTHONPATH=C:\work\stock_quote_analayze\current && cd /d C:\work\stock_quote_analayze\current && C:\Users\Administrator\AppData\Local\Programs\Python\Python313\python.exe C:\work\stock_quote_analayze\tmp\_import_fin_risk.py"
if ($LASTEXITCODE -ne 0) { throw "百度云导入失败" }

Write-Host "==> 3/3 清理临时文件..." -ForegroundColor Cyan
ssh -i $baiduKey -o BatchMode=yes -o StrictHostKeyChecking=no "${BaiduUser}@${BaiduHost}" "del /q C:\work\stock_quote_analayze\tmp\stock_financial_risk_snapshot_export.csv.gz C:\work\stock_quote_analayze\tmp\_import_fin_risk.py 2>nul"
Remove-Item $localGz, $tmpExp, $tmpImp -ErrorAction SilentlyContinue
Write-Host "同步完成！" -ForegroundColor Green
