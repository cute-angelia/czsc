<#
.SYNOPSIS
    把 scripts/analyze_stock.py 打包成免 Python 环境的 Windows 可执行程序。

.DESCRIPTION
    产物为目录模式（启动约 0.3 秒），压缩后约 130MB。
    体积控制说明：
      - czsc 从 PyPI 取官方 win_amd64 轮子，复用已编译的 _native.pyd，不需要 Rust
      - wbt 用 packaging/wbt_shim 遮蔽，避免拖入 polars(143MB) + pyarrow 原生库
      - pyarrow 去不掉：czsc/research.py 在导入期就 import 它

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\build_binary.ps1

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\build_binary.ps1 -OneFile
#>

[CmdletBinding()]
param(
    [switch]$OneFile,
    [string]$CzscVersion = "1.0.2",
    [string]$Python = "py -3.13"
)

$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

$appName = "czsc-analyze"
$mode = if ($OneFile) { "--onefile" } else { "--onedir" }

Write-Host "== 1/4 准备虚拟环境 ==" -ForegroundColor Cyan
if (-not (Test-Path ".packenv\Scripts\python.exe")) {
    Invoke-Expression "$Python -m venv .packenv"
}
$py = ".packenv\Scripts\python.exe"
& $py -m pip install --upgrade pip | Out-Null

Write-Host "== 2/4 安装依赖 ==" -ForegroundColor Cyan
# 刻意不装 wbt / polars：wbt 只被 czsc 用到 5 个符号，由 packaging\wbt_shim 提供替身
& $py -m pip install --no-deps "czsc==$CzscVersion"
& $py -m pip install pandas numpy pyarrow requests urllib3 requests_toolbelt dill tenacity loguru tqdm pyinstaller

Write-Host "== 3/4 打包 $mode ==" -ForegroundColor Cyan
New-Item -ItemType Directory -Force -Path build\pyi | Out-Null
& $py -m PyInstaller --noconfirm $mode `
    --name $appName `
    --paths packaging\wbt_shim `
    --paths scripts `
    --collect-all czsc `
    --exclude-module polars `
    --workpath build\pyi `
    --specpath build\pyi `
    scripts\analyze_stock.py

Write-Host "== 4/4 压缩 ==" -ForegroundColor Cyan
if (-not $OneFile) {
    $exe = "dist\$appName\$appName.exe"
    $zip = "dist\$appName-windows-x64.zip"
    if (Test-Path $zip) { Remove-Item $zip -Force }
    Compress-Archive -Path "dist\$appName" -DestinationPath $zip -CompressionLevel Optimal
} else {
    $exe = "dist\$appName.exe"
    $zip = "dist\$appName-windows-x64-onefile.zip"
    if (Test-Path $zip) { Remove-Item $zip -Force }
    Compress-Archive -Path $exe -DestinationPath $zip -CompressionLevel Optimal
}

$sizeMb = [math]::Round((Get-Item $zip).Length / 1MB, 1)
Write-Host ""
Write-Host "完成：$zip  ($sizeMb MB)" -ForegroundColor Green
Write-Host "自检：& '$exe' --help"
