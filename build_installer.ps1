# 构建 Windows 安装包（Inno Setup）
#
# 前置：先跑 `py -3.12 build_server.py` 产出 dist\文档转换服务\，再执行本脚本。
# 例：powershell -ExecutionPolicy Bypass -File build_installer.ps1
#     powershell -ExecutionPolicy Bypass -File build_installer.ps1 -Version 1.0.1
#
# 缺 Inno Setup 时脚本会打印安装命令并退出，不会静默失败。

param(
    [string]$Version = "",
    [switch]$Sign
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

if (-not $Version) {
    $line = Select-String -Path "pyproject.toml" -Pattern '^version\s*=\s*"([^"]+)"' | Select-Object -First 1
    if ($line -and $line.Matches.Count -gt 0) { $Version = $line.Matches[0].Groups[1].Value }
    else { $Version = "1.0.0" }
}

$bundle = Join-Path $root "dist\文档转换服务"
$exe = Join-Path $bundle "文档转换服务.exe"
if (-not (Test-Path $exe)) {
    Write-Error "未找到打包产物：$exe`n请先执行 py -3.12 build_server.py"
}

function Find-Iscc {
    if ($env:INNO_SETUP_ISCC -and (Test-Path $env:INNO_SETUP_ISCC)) { return $env:INNO_SETUP_ISCC }
    $candidates = @(
        "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
        "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
        "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
    )
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path $candidate)) { return $candidate }
    }
    $onPath = (Get-Command iscc.exe -ErrorAction SilentlyContinue).Source
    if ($onPath) { return $onPath }
    return $null
}

$iscc = Find-Iscc
if (-not $iscc) {
    Write-Host "未找到 Inno Setup（ISCC.exe）。安装方式（任选其一）：" -ForegroundColor Yellow
    Write-Host "  winget install -e --id JRSoftware.InnoSetup"
    Write-Host "  或从 https://jrsoftware.org/isdl.php 安装后重试"
    Write-Host "已安装但不在默认路径时，可用环境变量 INNO_SETUP_ISCC 指定 ISCC.exe 全路径。"
    exit 1
}

Write-Host "版本: $Version"
Write-Host "ISCC: $iscc"

$iss = Join-Path $root "installer\convert-tool.iss"
& $iscc "/DAppVersion=$Version" $iss
if ($LASTEXITCODE -ne 0) { Write-Error "Inno Setup 编译失败（exit $LASTEXITCODE）" }

$setup = Join-Path $root "dist\installer\convert-tool-$Version-setup.exe"
if (-not (Test-Path $setup)) { Write-Error "未生成安装包：$setup" }

if ($Sign) {
    $signtool = (Get-Command signtool.exe -ErrorAction SilentlyContinue).Source
    $pfx = $env:CONVERT_SIGN_PFX
    if (-not $signtool -or -not $pfx) {
        Write-Host "跳过签名：需要 signtool.exe（Windows SDK）与 CONVERT_SIGN_PFX（.pfx 路径）、CONVERT_SIGN_PASSWORD。" -ForegroundColor Yellow
    } else {
        foreach ($target in @($exe, $setup)) {
            & $signtool sign /fd SHA256 /f $pfx /p $env:CONVERT_SIGN_PASSWORD `
                /tr http://timestamp.digicert.com /td SHA256 $target
            if ($LASTEXITCODE -ne 0) { Write-Error "签名失败：$target" }
        }
        Write-Host "已签名：exe 与安装包" -ForegroundColor Green
    }
} else {
    Write-Host "未签名（SmartScreen 可能拦一次）。拿到证书后加 -Sign 重跑，或手动 signtool 签 setup 与 exe。" -ForegroundColor Yellow
}

$hash = (Get-FileHash $setup -Algorithm SHA256).Hash.ToLower()
$size = [math]::Round((Get-Item $setup).Length / 1MB, 1)
"$hash  $(Split-Path -Leaf $setup)" | Out-File "$setup.sha256" -Encoding ascii
Write-Host "安装包: $setup ($size MB)"
Write-Host "SHA256: $hash"
