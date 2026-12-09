<#
.SYNOPSIS
    构建 Wavetale Mod 管理器（PyInstaller --onefile --windowed）。

.DESCRIPTION
    流程：
      1. 检查 dist\payload.zip（内置汉化数据包）与 Python / PyInstaller / Pillow。
      2. 校验管理器版本号 1.2.0，读取 payload 版本（payload 版本不受限制），生成 exe 版本资源。
      3. PyInstaller 单文件构建，内嵌 payload.zip 与图标。
      4. 运行 .build\mod_manager_test\run_tests.py（假游戏安装/卸载/恢复/导入）。
      5. 运行 exe --selftest（验证内嵌 payload 与四个页面渲染）。
      6. 可选：用 exe --screenshot 生成 docs\assets\manager-*.png。
      7. 输出 exe 大小 / SHA256 / payload 版本。

.PARAMETER SkipTests
    跳过开发期自动化测试。

.PARAMETER SkipExeSelftest
    跳过 exe 自检。

.PARAMETER SkipScreenshots
    跳过文档截图生成。

.PARAMETER Output
    构建完成后额外复制到指定路径。

.PARAMETER GameDir
    生成截图时使用的 Wavetale 游戏目录（默认自动检测 / 读取配置）。

.EXAMPLE
    pwsh -File build_mod_manager.ps1

.EXAMPLE
    pwsh -File build_mod_manager.ps1 -SkipScreenshots
#>

[CmdletBinding()]
param(
    [switch]$SkipTests,
    [switch]$SkipExeSelftest,
    [switch]$SkipScreenshots,
    [string]$Output,
    [string]$GameDir
)

$ErrorActionPreference = "Stop"
$env:PYTHONIOENCODING = "utf-8"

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
    # ------------------------------------------------------------- 环境
    Write-Step "检查构建环境"

    $pythonCmd = Get-Command python -ErrorAction SilentlyContinue
    if (-not $pythonCmd) { Fail "未找到 python，请确认 Python 已加入 PATH。" }
    $python = $pythonCmd.Source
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

    & $python -c "import PIL; print('Pillow', PIL.__version__)"
    if ($LASTEXITCODE -ne 0) { Fail "缺少 Pillow，请先安装：python -m pip install pillow" }

    # --------------------------------------------------------- payload
    Write-Step "检查内置 payload"

    $payloadPath = Join-Path $root "dist\payload.zip"
    if (-not (Test-Path $payloadPath)) {
        Fail "未找到 dist\payload.zip。请先由主任务生成汉化 payload（dist\gamefiles + dist\manifest.json）。"
    }
    $payloadJson = (& $python -c @"
import json, sys, zipfile
path = sys.argv[1]
with zipfile.ZipFile(path) as z:
    names = set(z.namelist())
    if 'manifest.json' not in names:
        raise SystemExit('payload.zip 缺少 manifest.json')
    manifest = json.loads(z.read('manifest.json').decode('utf-8-sig'))
print(manifest.get('version', ''))
print(len(manifest.get('files') or []))
"@ $payloadPath)
    if ($LASTEXITCODE -ne 0) { Fail "payload.zip 无效或缺少 manifest.json。" }
    $payloadVersion = @($payloadJson)[0].Trim()
    $payloadFiles = @($payloadJson)[1].Trim()
    if (-not $payloadVersion) { Fail "payload manifest 缺少 version。" }
    Write-Info "payload: $payloadPath"
    Write-Info "payload 版本: $payloadVersion · 文件数: $payloadFiles"

    $manifestPath = Join-Path $root "dist\manifest.json"
    if (Test-Path $manifestPath) {
        $manifestVersion = (& $python -c "import json,sys; print(json.load(open(sys.argv[1],encoding='utf-8-sig')).get('version',''))" $manifestPath).Trim()
        Write-Info "dist\manifest.json 版本: $manifestVersion"
        if ($manifestVersion -and $manifestVersion -ne $payloadVersion) {
            Write-Host "    [提示] manifest.json 与 payload.zip 版本不一致；管理器显示的是 payload 内版本。" -ForegroundColor Yellow
            Write-Host "           发布前请由主任务重建 payload，使两者一致。" -ForegroundColor Yellow
        }
    }

    # ------------------------------------------------------------ 版本
    Write-Step "检查版本号"
    $corePath = Join-Path $root "mod_manager\mm_core.py"
    if (-not (Test-Path $corePath)) { Fail "缺少 mod_manager\mm_core.py。" }
    $versionMatch = Select-String -Path $corePath -Pattern '^APP_VERSION\s*=\s*"([^"]+)"' |
        Select-Object -First 1
    if (-not $versionMatch) { Fail "mm_core.py 中找不到 APP_VERSION。" }
    $appVersion = $versionMatch.Matches[0].Groups[1].Value
    if ($appVersion -ne "1.2.0") {
        Fail "管理器版本号应为 1.2.0，当前为 $appVersion。"
    }
    Write-Info "APP_VERSION: $appVersion"

    # ------------------------------------------------------- 版本资源
    $buildRoot = Join-Path $root ".build\mod_manager_test\build"
    $workPath = Join-Path $buildRoot "work"
    $specPath = Join-Path $buildRoot "spec"
    $distPath = Join-Path $root "dist"
    if (Test-Path $buildRoot) { Remove-Item -Recurse -Force $buildRoot }
    New-Item -ItemType Directory -Force -Path $workPath, $specPath, $distPath | Out-Null

    $versionFile = Join-Path $buildRoot "version_info.txt"
    $versionText = @"
# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=(1, 2, 0, 0),
    prodvers=(1, 2, 0, 0),
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable(
        '080404b0',
        [StringStruct('CompanyName', 'Wavetale CHS Project'),
         StringStruct('FileDescription', 'Wavetale Mod 管理器'),
         StringStruct('FileVersion', '1.2.0.0'),
         StringStruct('InternalName', 'Wavetale_Mod_Manager'),
         StringStruct('LegalCopyright', '仅供个人汉化交流使用'),
         StringStruct('OriginalFilename', 'Wavetale_Mod_Manager.exe'),
         StringStruct('ProductName', 'Wavetale Mod 管理器'),
         StringStruct('ProductVersion', '1.2.0.0')])
    ]),
    VarFileInfo([VarStruct('Translation', [2052, 1200])])
  ]
)
"@
    Set-Content -Path $versionFile -Value $versionText -Encoding UTF8
    Write-Info "版本资源: $versionFile"

    # ------------------------------------------------------------ 图标
    $iconPath = Join-Path $root "installer\icon.ico"
    if (-not (Test-Path $iconPath)) {
        Write-Host "    [提示] 未找到 installer\icon.ico，将使用默认图标。" -ForegroundColor Yellow
        $iconPath = $null
    } else {
        Write-Info "图标: $iconPath"
    }

    # ---------------------------------------------------- PyInstaller
    Write-Step "PyInstaller 构建"
    $entry = Join-Path $root "mod_manager\main.py"
    $exeName = "Wavetale_Mod_Manager"
    $finalExe = Join-Path $distPath "$exeName.exe"

    $pyArgs = @(
        "--noconfirm", "--clean", "--onefile", "--windowed",
        "--name", $exeName,
        "--distpath", $distPath,
        "--workpath", $workPath,
        "--specpath", $specPath,
        "--add-data", "$payloadPath;payload",
        "--paths", (Join-Path $root "installer"),
        "--hidden-import", "install_core",
        "--hidden-import", "PIL.ImageTk",
        "--hidden-import", "PIL._tkinter_finder",
        "--version-file", $versionFile,
        "--log-level", "WARN"
    )
    if ($iconPath) {
        $pyArgs += @("--icon", $iconPath)
        $pyArgs += @("--add-data", "$iconPath;assets")
    }
    $pyArgs += $entry

    Write-Info "命令行：pyinstaller $($pyArgs -join ' ')"
    & $pyinstaller @pyArgs
    if ($LASTEXITCODE -ne 0) { Fail "PyInstaller 构建失败（退出码 $LASTEXITCODE）。" }
    if (-not (Test-Path $finalExe)) { Fail "未生成 exe：$finalExe" }
    Write-Info "已生成：$finalExe"

    # ------------------------------------------------------------ 测试
    if (-not $SkipTests) {
        Write-Step "运行自动化测试（假游戏）"
        & $python (Join-Path $root ".build\mod_manager_test\run_tests.py") `
            --payload $payloadPath
        if ($LASTEXITCODE -ne 0) { Fail "自动化测试失败（退出码 $LASTEXITCODE）。" }
        Write-Info "自动化测试全部通过。"
    } else {
        Write-Info "已跳过自动化测试（-SkipTests）。"
    }

    # -------------------------------------------------------- exe 自检
    $selftestResult = $null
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
            foreach ($warning in $selftestResult.warnings) {
                Write-Host "    [提示] $warning" -ForegroundColor Yellow
            }
        }
    } else {
        Write-Info "已跳过 exe 自检（-SkipExeSelftest）。"
    }

    # ------------------------------------------------------------ 截图
    $screenshotPaths = @()
    if (-not $SkipScreenshots) {
        Write-Step "生成文档截图"
        $shotDir = Join-Path $root "docs\assets"
        New-Item -ItemType Directory -Force -Path $shotDir | Out-Null
        $shotArgs = "--screenshot `"$shotDir`""
        if ($GameDir) { $shotArgs += " --game `"$GameDir`"" }
        $proc = Start-Process -FilePath $finalExe `
            -ArgumentList $shotArgs `
            -PassThru -Wait -WindowStyle Hidden
        foreach ($page in @("main", "mods", "backups", "settings")) {
            $shot = Join-Path $shotDir "manager-$page.png"
            if (-not (Test-Path $shot)) {
                Write-Host "    [提示] 未生成截图：$shot" -ForegroundColor Yellow
            } else {
                $screenshotPaths += $shot
                Write-Info ("截图: {0}  ({1:N0} KB)" -f $shot, ((Get-Item $shot).Length / 1KB))
            }
        }
        if ($screenshotPaths.Count -eq 0) {
            Fail "exe 未能生成任何截图（退出码 $($proc.ExitCode)）。"
        }
    } else {
        Write-Info "已跳过文档截图（-SkipScreenshots）。"
    }

    # ------------------------------------------------------------ 产物
    if ($Output) {
        $outputPath = [System.IO.Path]::GetFullPath($Output)
        $outputDir = Split-Path -Parent $outputPath
        if ($outputDir -and -not (Test-Path $outputDir)) {
            New-Item -ItemType Directory -Force -Path $outputDir | Out-Null
        }
        Copy-Item -Force $finalExe $outputPath
        Write-Info "已复制到：$outputPath"
    }

    Write-Step "构建完成"
    $exeItem = Get-Item $finalExe
    $exeHash = (Get-FileHash -Algorithm SHA256 -Path $finalExe).Hash.ToLower()
    $payloadItem = Get-Item $payloadPath
    $payloadHash = (Get-FileHash -Algorithm SHA256 -Path $payloadPath).Hash.ToLower()

    $summary = [ordered]@{
        "产物"            = $finalExe
        "大小"            = ("{0:N0} bytes ({1:N2} MB)" -f $exeItem.Length, ($exeItem.Length / 1MB))
        "SHA256"          = $exeHash
        "管理器版本"      = $appVersion
        "payload"         = $payloadPath
        "payload 版本"    = $payloadVersion
        "payload 大小"    = ("{0:N2} MB" -f ($payloadItem.Length / 1MB))
        "payload SHA256"  = $payloadHash
        "exe 自检"        = if ($selftestResult) { "通过 ($(@($selftestResult.checks).Count) 项)" } else { "(未运行)" }
        "截图"            = if ($screenshotPaths.Count) { "$($screenshotPaths.Count) 张" } else { "(未生成)" }
    }
    $summary.GetEnumerator() | ForEach-Object {
        Write-Host ("    {0,-14} {1}" -f ($_.Key + ":"), $_.Value)
    }

    $summaryPath = Join-Path $buildRoot "build_summary.json"
    $summary | ConvertTo-Json -Depth 3 | Set-Content -Path $summaryPath -Encoding UTF8
    Write-Info "构建摘要: $summaryPath"

    Write-Host ""
    Write-Host "发布产物：$finalExe" -ForegroundColor Green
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
