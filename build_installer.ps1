<#
.SYNOPSIS
    构建 Wavetale 简体中文汉化单文件安装器（PyInstaller --onefile --windowed）。

.DESCRIPTION
    流程：
      1. 检查 dist/gamefiles + dist/manifest.json，生成 dist/payload.zip（真实数据）。
         若真实数据不存在（或指定 -TestPayload），生成测试 payload 并在
         .build/installer_test/ 下构建测试版 exe，不会覆盖 dist 的发布产物。
      2. 生成图标（installer/icon.ico，纯标准库）。
      3. 调用 PyInstaller 生成 exe。
      4. 运行核心逻辑测试；再运行 exe 的 --selftest（验证内嵌 payload）。
      5. 输出大小 / SHA256。

.PARAMETER Rebuild
    强制重新生成 payload.zip（即使已是最新）。

.PARAMETER TestPayload
    强制使用小型测试 payload（用于开发自测）。

.PARAMETER RequireReal
    要求必须存在真实 payload，否则构建失败（发布前使用）。

.PARAMETER SkipTests
    跳过 .build/installer_test/run_tests.py。

.PARAMETER SkipExeSelftest
    跳过构建后的 exe --selftest。

.PARAMETER NoIcon
    不生成 / 不使用图标。

.PARAMETER Output
    将最终 exe 额外复制到指定路径。

.EXAMPLE
    pwsh -File build_installer.ps1
    pwsh -File build_installer.ps1 -Rebuild
    pwsh -File build_installer.ps1 -RequireReal
#>

[CmdletBinding()]
param(
    [switch]$Rebuild,
    [switch]$TestPayload,
    [switch]$RequireReal,
    [switch]$SkipTests,
    [switch]$SkipExeSelftest,
    [switch]$NoIcon,
    [string]$Output
)

$ErrorActionPreference = "Stop"

try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
} catch {
    Write-Verbose "无法设置控制台编码，继续。"
}

$root = $PSScriptRoot
if (-not $root) { $root = (Get-Location).Path }

function Write-Step([string]$Text) {
    Write-Host ""
    Write-Host "==> $Text" -ForegroundColor Cyan
}

function Write-Info([string]$Text) {
    Write-Host "    $Text" -ForegroundColor Gray
}

function Fail([string]$Text) {
    Write-Host "[错误] $Text" -ForegroundColor Red
    throw $Text
}

Push-Location $root
try {
    # ---------------------------------------------------------------- 环境
    Write-Step "检查构建环境"

    $python = $null
    $pythonCmd = Get-Command python -ErrorAction SilentlyContinue
    if ($pythonCmd) { $python = $pythonCmd.Source }
    if (-not $python) { Fail "未找到 python，请确认 Python 3.14 已加入 PATH。" }
    $pyVersion = (& $python -c "import sys; print('.'.join(map(str, sys.version_info[:3])))").Trim()
    Write-Info "Python: $pyVersion ($python)"

    $pyinstaller = "C:\Users\qq150\AppData\Roaming\Python\Python314\Scripts\pyinstaller.exe"
    if (-not (Test-Path $pyinstaller)) {
        $cmd = Get-Command pyinstaller -ErrorAction SilentlyContinue
        if (-not $cmd) { Fail "未找到 PyInstaller（预期 $pyinstaller）。" }
        $pyinstaller = $cmd.Source
    }
    $piVersion = (& $pyinstaller --version).Trim()
    Write-Info "PyInstaller: $piVersion ($pyinstaller)"
    if ($piVersion -ne "6.22.3") {
        Write-Host "    [提示] 项目约定 PyInstaller 6.22.3，当前为 $piVersion。" -ForegroundColor Yellow
    }

    # ------------------------------------------------------- payload 策略
    Write-Step "检查 payload"

    $manifestPath = Join-Path $root "dist\manifest.json"
    $gamefilesPath = Join-Path $root "dist\gamefiles"
    $realGamefiles = @()
    if (Test-Path $gamefilesPath) {
        $realGamefiles = @(Get-ChildItem -Path $gamefilesPath -File -Recurse -ErrorAction SilentlyContinue)
    }
    $hasReal = (Test-Path $manifestPath) -and ($realGamefiles.Count -gt 0)
    if ($TestPayload) { $hasReal = $false }
    if ($RequireReal -and -not $hasReal) {
        Fail "要求真实 payload，但 dist/manifest.json 或 dist/gamefiles 不存在/为空。请先运行打包器 tools/build_mod.py。"
    }

    if ($hasReal) {
        $mode = "release"
        $payloadPath = Join-Path $root "dist\payload.zip"
        $exeName = "Wavetale_CHS_Setup"
        $distPath = Join-Path $root "dist"
        $finalExe = Join-Path $distPath "$exeName.exe"
        Write-Info "模式: 真实数据（发布构建）"
        Write-Info "manifest: $manifestPath"
        foreach ($item in $realGamefiles) {
            Write-Info ("  {0}  {1:N1} MB" -f $item.Name, ($item.Length / 1MB))
        }
    } else {
        $mode = "test"
        $payloadPath = Join-Path $root ".build\installer_test\payload.zip"
        $exeName = "Wavetale_CHS_Setup_test"
        $distPath = Join-Path $root ".build\installer_test\build\dist"
        $finalExe = Join-Path $root ".build\installer_test\Wavetale_CHS_Setup_test.exe"
        Write-Host "    [警告] 未找到真实 payload（dist/manifest.json + dist/gamefiles）。" -ForegroundColor Yellow
        Write-Host "           将使用测试 payload 构建测试版 exe：$finalExe" -ForegroundColor Yellow
        Write-Host "           真实发布请先运行 tools/build_mod.py，再执行 -RequireReal。" -ForegroundColor Yellow
    }

    $needPayload = $true
    if ($hasReal -and -not $Rebuild -and (Test-Path $payloadPath)) {
        $zipTime = (Get-Item $payloadPath).LastWriteTimeUtc
        $manifestTime = (Get-Item $manifestPath).LastWriteTimeUtc
        $newest = $zipTime
        foreach ($item in $realGamefiles) {
            if ($item.LastWriteTimeUtc -gt $newest) { $newest = $item.LastWriteTimeUtc }
        }
        $needPayload = ($manifestTime -gt $zipTime) -or ($newest -gt $zipTime)
        if (-not $needPayload) {
            Write-Info "payload.zip 已是最新，复用：$payloadPath"
        }
    }

    if ($needPayload) {
        Write-Info "生成 payload：$payloadPath"
        if ($hasReal) {
            & $python (Join-Path $root "installer\make_payload.py") `
                --gamefiles $gamefilesPath --manifest $manifestPath --out $payloadPath
        } else {
            & $python (Join-Path $root "installer\make_payload.py") `
                --test --out $payloadPath
        }
        if ($LASTEXITCODE -ne 0) { Fail "payload 构建失败（退出码 $LASTEXITCODE）。" }
    }
    if (-not (Test-Path $payloadPath)) { Fail "payload 不存在：$payloadPath" }

    # --------------------------------------------------------------- 图标
    Write-Step "准备图标"
    $iconPath = Join-Path $root "installer\icon.ico"
    $useIcon = $false
    if (-not $NoIcon) {
        if (-not (Test-Path $iconPath)) {
            & $python (Join-Path $root "installer\make_icon.py") --out $iconPath
            if ($LASTEXITCODE -ne 0) {
                Write-Host "    [警告] 图标生成失败，将不使用图标。" -ForegroundColor Yellow
            }
        }
        $useIcon = Test-Path $iconPath
        if ($useIcon) { Write-Info "图标：$iconPath" }
    }

    # ---------------------------------------------------------- PyInstaller
    Write-Step "PyInstaller 构建"
    $entry = Join-Path $root "installer\installer.py"
    $versionFile = Join-Path $root "installer\version_info.txt"
    $buildRoot = Join-Path $root ".build\installer_test\build"
    $workPath = Join-Path $buildRoot ("work-" + $exeName)
    $specPath = Join-Path $buildRoot "spec"
    if (Test-Path $workPath) { Remove-Item -Recurse -Force $workPath }
    New-Item -ItemType Directory -Force -Path $workPath, $specPath, $distPath | Out-Null

    $pyArgs = @(
        "--noconfirm", "--clean", "--onefile", "--windowed",
        "--name", $exeName,
        "--distpath", $distPath,
        "--workpath", $workPath,
        "--specpath", $specPath,
        "--add-data", "$payloadPath;payload",
        "--hidden-import", "tkinter",
        "--log-level", "WARN"
    )
    if ($useIcon) { $pyArgs += @("--icon", $iconPath) }
    if (Test-Path $versionFile) { $pyArgs += @("--version-file", $versionFile) }
    $pyArgs += $entry

    Write-Info "命令行：pyinstaller $($pyArgs -join ' ')"
    & $pyinstaller @pyArgs
    if ($LASTEXITCODE -ne 0) { Fail "PyInstaller 构建失败（退出码 $LASTEXITCODE）。" }

    $builtExe = Join-Path $distPath "$exeName.exe"
    if (-not (Test-Path $builtExe)) { Fail "未生成 exe：$builtExe" }

    if ($builtExe -ne $finalExe) {
        Copy-Item -Force $builtExe $finalExe
    }
    if ($Output) {
        $outputPath = [System.IO.Path]::GetFullPath($Output)
        $outputDir = Split-Path -Parent $outputPath
        if ($outputDir -and -not (Test-Path $outputDir)) {
            New-Item -ItemType Directory -Force -Path $outputDir | Out-Null
        }
        Copy-Item -Force $finalExe $outputPath
        Write-Info "已复制到：$outputPath"
    }

    # --------------------------------------------------------------- 测试
    if (-not $SkipTests) {
        Write-Step "运行核心逻辑测试"
        & $python (Join-Path $root ".build\installer_test\run_tests.py") --payload $payloadPath
        if ($LASTEXITCODE -ne 0) { Fail "核心逻辑测试失败（退出码 $LASTEXITCODE）。" }
        Write-Info "核心逻辑测试全部通过。"
    } else {
        Write-Info "已跳过核心逻辑测试（-SkipTests）。"
    }

    if (-not $SkipExeSelftest) {
        Write-Step "运行 exe 自检（验证内嵌 payload）"
        $selftestJson = Join-Path $buildRoot "selftest_exe.json"
        if (Test-Path $selftestJson) { Remove-Item -Force $selftestJson }
        $proc = Start-Process -FilePath $finalExe `
            -ArgumentList "--selftest `"$selftestJson`"" `
            -PassThru -Wait -WindowStyle Hidden
        if (-not (Test-Path $selftestJson)) {
            Fail "exe 自检未产生结果文件（退出码 $($proc.ExitCode)）。"
        }
        $selftestResult = Get-Content -Path $selftestJson -Raw -Encoding UTF8 | ConvertFrom-Json
        if (-not $selftestResult.ok) {
            if ($selftestResult.error) {
                Write-Host "    错误：$($selftestResult.error)" -ForegroundColor Red
            }
            $failed = @($selftestResult.checks | Where-Object { -not $_.ok })
            foreach ($item in $failed) {
                Write-Host ("    [失败] {0} — {1}" -f $item.name, $item.detail) -ForegroundColor Red
            }
            Fail "exe 自检失败，详见 $selftestJson"
        }
        $checkCount = @($selftestResult.checks).Count
        Write-Info ("exe 自检通过（{0} 项检查，内嵌 payload v{1}）。" -f `
            $checkCount, $selftestResult.payload_version)
        if ($selftestResult.warnings) {
            foreach ($w in $selftestResult.warnings) { Write-Host "    [提示] $w" -ForegroundColor Yellow }
        }
    } else {
        Write-Info "已跳过 exe 自检（-SkipExeSelftest）。"
    }

    # --------------------------------------------------------------- 汇总
    Write-Step "构建完成"
    $exeItem = Get-Item $finalExe
    $exeHash = (Get-FileHash -Algorithm SHA256 -Path $finalExe).Hash.ToLower()
    $payloadItem = Get-Item $payloadPath
    $payloadHash = (Get-FileHash -Algorithm SHA256 -Path $payloadPath).Hash.ToLower()

    $summary = [ordered]@{
        "模式"          = if ($mode -eq "release") { "真实数据（发布）" } else { "测试 payload" }
        "安装器"        = $finalExe
        "大小"          = ("{0:N2} MB" -f ($exeItem.Length / 1MB))
        "SHA256"        = $exeHash
        "payload"       = $payloadPath
        "payload 大小"  = ("{0:N2} MB" -f ($payloadItem.Length / 1MB))
        "payload SHA256" = $payloadHash
        "内嵌 payload 版本" = if ($selftestResult) { $selftestResult.payload_version } else { "(未运行自检)" }
    }
    $summary.GetEnumerator() | ForEach-Object {
        Write-Host ("    {0,-18} {1}" -f ($_.Key + ":"), $_.Value)
    }

    if ($mode -eq "release") {
        Write-Host ""
        Write-Host "发布产物：$finalExe" -ForegroundColor Green
    } else {
        Write-Host ""
        Write-Host "注意：这是测试版构建，不是发布产物。真实构建：运行 tools/build_mod.py 后执行 -RequireReal。" -ForegroundColor Yellow
    }
    exit 0
}
catch {
    Write-Host ""
    Write-Host "[构建失败] $($_.Exception.Message)" -ForegroundColor Red
    Write-Host $_.ScriptStackTrace -ForegroundColor DarkGray
    exit 1
}
finally {
    Pop-Location
}
