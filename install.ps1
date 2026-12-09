param(
    [ValidateSet("auto", "conda", "venv")]
    [string]$EnvType = "auto",
    [string]$EnvName = "docverify-gpu",
    [ValidateSet("auto", "gpu", "cpu")]
    [string]$Mode = "auto",
    [string]$PipIndex = "",
    [switch]$SkipFrontend,
    [switch]$RebuildFrontend,
    [switch]$SkipEnvCheck,
    [switch]$NoAutoBootstrap,
    [switch]$CheckOnly
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectRoot

function Write-Info($msg) { Write-Host "[INFO] $msg" -ForegroundColor Cyan }
function Write-Warn($msg) { Write-Host "[WARN] $msg" -ForegroundColor Yellow }
function Write-Ok($msg)   { Write-Host "[OK]   $msg" -ForegroundColor Green }

function Write-Utf8NoBom([string]$Path, [string]$Text) {
    $enc = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($Path, $Text, $enc)
}

function Invoke-Native([string]$Exe, [string[]]$ArgList) {
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $Exe @ArgList
        return $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prev
    }
}

function Refresh-ProcessPath {
    $machinePath = [Environment]::GetEnvironmentVariable("Path", "Machine")
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    $extraDirs = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Python\Python311"),
        (Join-Path $env:LOCALAPPDATA "Programs\Python\Python311\Scripts"),
        "C:\Python311",
        "C:\Python311\Scripts",
        "C:\Program Files\Python311",
        "C:\Program Files\Python311\Scripts",
        "C:\Program Files\nodejs",
        (Join-Path $env:LOCALAPPDATA "Programs\nodejs"),
        (Join-Path $env:APPDATA "npm")
    )
    $parts = @()
    foreach ($chunk in @($env:PATH, $machinePath, $userPath)) {
        if ($chunk) { $parts += ($chunk -split ";") }
    }
    $parts += $extraDirs
    $seen = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
    $clean = New-Object 'System.Collections.Generic.List[string]'
    foreach ($p in $parts) {
        $trimmed = ""
        if ($p) { $trimmed = $p.Trim() }
        if ($trimmed -and (Test-Path $trimmed) -and $seen.Add($trimmed)) {
            $clean.Add($trimmed)
        }
    }
    $env:PATH = ($clean -join ";")
}

function Set-PythonEnvPath([string]$PythonExe) {
    $pyDir = Split-Path -Parent $PythonExe
    if ((Split-Path -Leaf $pyDir) -ieq "Scripts") {
        $envRoot = Split-Path -Parent $pyDir
    } else {
        $envRoot = $pyDir
    }
    $prepend = @(
        $envRoot,
        (Join-Path $envRoot "Scripts"),
        (Join-Path $envRoot "Library\bin"),
        (Join-Path $envRoot "Library\usr\bin"),
        (Join-Path $envRoot "Library\mingw-w64\bin")
    ) | Where-Object { $_ -and (Test-Path $_) }
    if ($prepend.Count -gt 0) {
        $env:PATH = (($prepend -join ";") + ";" + $env:PATH)
    }
    $env:PYTHONUTF8 = "1"
    $env:PYTHONPATH = $ProjectRoot
}

function Get-PythonMinorVersion([string]$Exe, [string[]]$Prefix) {
    if (-not $Exe) { return $null }
    if ($Exe -like "*\WindowsApps\*") { return $null }
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $argsList = @()
        if ($Prefix) { $argsList += $Prefix }
        $argsList += @("-c", "import sys; print(f'{sys.version_info[0]}.{sys.version_info[1]}')")
        $out = & $Exe @argsList 2>$null
        if ($LASTEXITCODE -eq 0 -and $out) {
            return ($out | Select-Object -First 1).ToString().Trim()
        }
    } catch {} finally {
        $ErrorActionPreference = $prev
    }
    return $null
}

function Find-CondaExe {
    if ($env:CONDA_EXE -and (Test-Path $env:CONDA_EXE)) { return $env:CONDA_EXE }
    $cmd = Get-Command conda -ErrorAction SilentlyContinue
    if ($cmd -and ($cmd.Source -notlike "*\WindowsApps\*")) { return $cmd.Source }
    $candidates = @(
        (Join-Path $env:USERPROFILE "miniconda3\Scripts\conda.exe"),
        (Join-Path $env:USERPROFILE "anaconda3\Scripts\conda.exe"),
        (Join-Path $env:USERPROFILE "miniforge3\Scripts\conda.exe"),
        (Join-Path $env:LOCALAPPDATA "miniconda3\Scripts\conda.exe"),
        (Join-Path $env:LOCALAPPDATA "anaconda3\Scripts\conda.exe"),
        (Join-Path $env:LOCALAPPDATA "miniforge3\Scripts\conda.exe"),
        "C:\ProgramData\miniconda3\Scripts\conda.exe",
        "C:\ProgramData\anaconda3\Scripts\conda.exe",
        "D:\miniconda3\Scripts\conda.exe",
        "D:\anaconda3\Scripts\conda.exe",
        "D:\conda\Scripts\conda.exe"
    )
    foreach ($p in $candidates) {
        if ($p -and (Test-Path $p)) { return $p }
    }
    return $null
}

function Find-BasePython {
    $candidates = New-Object 'System.Collections.Generic.List[hashtable]'
    $pyCmd = Get-Command py -ErrorAction SilentlyContinue
    if ($pyCmd -and ($pyCmd.Source -notlike "*\WindowsApps\*")) {
        $candidates.Add(@{ Exe = $pyCmd.Source; Prefix = @("-3.11"); Label = "py -3.11" })
    }
    foreach ($name in @("python3.11", "python")) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if ($cmd -and ($cmd.Source -notlike "*\WindowsApps\*")) {
            $candidates.Add(@{ Exe = $cmd.Source; Prefix = @(); Label = $cmd.Source })
        }
    }
    $explicit = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Python\Python311\python.exe"),
        "C:\Python311\python.exe",
        "C:\Program Files\Python311\python.exe"
    )
    foreach ($p in $explicit) {
        if ($p -and (Test-Path $p)) {
            $candidates.Add(@{ Exe = $p; Prefix = @(); Label = $p })
        }
    }

    $incompatible = @()
    foreach ($cand in $candidates) {
        $ver = Get-PythonMinorVersion $cand.Exe $cand.Prefix
        if ($ver -eq "3.11") {
            return @{ Exe = $cand.Exe; Prefix = $cand.Prefix; Version = $ver; Incompatible = $incompatible }
        } elseif ($ver) {
            $incompatible += "$($cand.Label) ($ver)"
        }
    }
    return @{ Exe = $null; Prefix = @(); Version = $null; Incompatible = $incompatible }
}

function Resolve-InstalledCondaPython([string]$condaExe, [string]$envName) {
    $explicit = @(
        "D:\conda_envs\$envName\python.exe",
        (Join-Path $env:USERPROFILE ".conda\envs\$envName\python.exe"),
        (Join-Path $env:USERPROFILE "miniconda3\envs\$envName\python.exe"),
        (Join-Path $env:USERPROFILE "anaconda3\envs\$envName\python.exe"),
        (Join-Path $env:LOCALAPPDATA "miniconda3\envs\$envName\python.exe"),
        "C:\ProgramData\miniconda3\envs\$envName\python.exe"
    )
    foreach ($p in $explicit) {
        if ($p -and (Test-Path $p)) { return $p }
    }
    if ($condaExe) {
        $condaRoot = Split-Path (Split-Path $condaExe -Parent) -Parent
        $envDir = Join-Path $condaRoot "envs\$envName\python.exe"
        if (Test-Path $envDir) { return $envDir }
        $prev = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        try {
            $jsonRaw = & $condaExe info --json 2>$null
            if ($LASTEXITCODE -eq 0 -and $jsonRaw) {
                $jsonOut = $jsonRaw | ConvertFrom-Json
                foreach ($dir in $jsonOut.envs) {
                    if ((Split-Path $dir -Leaf) -eq $envName) {
                        $py = Join-Path $dir "python.exe"
                        if (Test-Path $py) { return $py }
                    }
                }
            }
        } catch {} finally {
            $ErrorActionPreference = $prev
        }
    }
    return $null
}

function Install-Python311Bootstrap {
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if ($winget) {
        Write-Info "尝试通过 winget 自动安装 Python 3.11..."
        $rc = Invoke-Native $winget.Source @(
            "install", "--id", "Python.Python.3.11", "--exact",
            "--silent", "--accept-package-agreements", "--accept-source-agreements"
        )
        Refresh-ProcessPath
        $probe = Find-BasePython
        if ($probe.Exe) { return $probe }
        Write-Warn "winget 安装未能立即提供 Python 3.11 (exit=$rc)，尝试官方安装包..."
    }

    $installerUrl = "https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe"
    $installerPath = Join-Path $env:TEMP "python-3.11.9-amd64.exe"
    try {
        Write-Info "正在下载官方 Python 3.11.9 安装包 ($installerUrl)..."
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -Uri $installerUrl -OutFile $installerPath -UseBasicParsing -TimeoutSec 180
        Write-Info "静默安装 Python 3.11.9（含 pip 并加入 PATH）..."
        $rc = Invoke-Native $installerPath @("/quiet", "InstallAllUsers=0", "PrependPath=1", "Include_pip=1", "Include_test=0")
        if ($rc -ne 0) {
            Write-Warn "官方安装器返回退出码 $rc"
        }
    } catch {
        Write-Warn "自动下载/安装 Python 3.11 失败: $($_.Exception.Message)"
    } finally {
        if (Test-Path $installerPath) { Remove-Item $installerPath -Force -ErrorAction SilentlyContinue }
    }
    Refresh-ProcessPath
    return (Find-BasePython)
}

function Install-NodeLtsBootstrap {
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if (-not $winget) { return $false }
    Write-Info "尝试通过 winget 自动安装 Node.js LTS..."
    $rc = Invoke-Native $winget.Source @(
        "install", "--id", "OpenJS.NodeJS.LTS", "--exact",
        "--silent", "--accept-package-agreements", "--accept-source-agreements"
    )
    Refresh-ProcessPath
    return ($rc -eq 0 -and (Get-Command npm -ErrorAction SilentlyContinue))
}

Write-Host "==========================================================" -ForegroundColor White
Write-Host "  校准证书智能核验系统 - Windows 安装与部署脚本" -ForegroundColor White
Write-Host "  项目目录: $ProjectRoot"
Write-Host "==========================================================" -ForegroundColor White

$condaExe = Find-CondaExe
$basePyInfo = Find-BasePython
$nvidiaSmi = Get-Command nvidia-smi -ErrorAction SilentlyContinue
$nodeExe = Get-Command node -ErrorAction SilentlyContinue
$npmExe = Get-Command npm -ErrorAction SilentlyContinue
$wingetExe = Get-Command winget -ErrorAction SilentlyContinue

$detectedMode = $Mode
if ($Mode -eq "auto") {
    if ($nvidiaSmi) {
        $nvRc = Invoke-Native $nvidiaSmi.Source @("-L")
        if ($nvRc -eq 0) { $detectedMode = "gpu" } else { $detectedMode = "cpu" }
    } else {
        $detectedMode = "cpu"
    }
}

$detectedEnvType = $EnvType
if ($EnvType -eq "auto") {
    if ($condaExe) { $detectedEnvType = "conda" }
    elseif ($basePyInfo.Exe) { $detectedEnvType = "venv" }
    else { $detectedEnvType = "missing" }
}

Write-Info "环境探测: EnvType=$detectedEnvType ($EnvName), Mode=$detectedMode"
if ($condaExe) { Write-Ok "Conda: $condaExe" } else { Write-Warn "未检测到 Conda，将优先使用 Python 3.11 venv" }
if ($basePyInfo.Exe) {
    Write-Ok "Python 3.11: $($basePyInfo.Exe)"
} elseif ($basePyInfo.Incompatible.Count -gt 0) {
    Write-Warn "仅检测到非 3.11 的 Python: $($basePyInfo.Incompatible -join ', ')；本系统依赖 Torch 2.8 / MinerU 3.0.5，需 Python 3.11。"
} elseif (-not $condaExe) {
    Write-Warn "未检测到 Python 3.11"
}
if ($nodeExe -and $npmExe) {
    Write-Ok "Node/npm: $($nodeExe.Source)"
} elseif (Test-Path (Join-Path $ProjectRoot "frontend\dist\index.html")) {
    Write-Ok "未检测到 Node.js，但已存在预构建 frontend\dist\index.html（单端口运行无需 Node.js）"
} else {
    Write-Warn "未检测到 Node.js / npm，且缺少预构建 frontend\dist\index.html"
}

if ($CheckOnly) {
    $modelOk = Test-Path (Join-Path $ProjectRoot "models\config.json")
    $rarOk = Test-Path (Join-Path $ProjectRoot "bge-m3.rar")
    $dbReady = Test-Path (Join-Path $ProjectRoot "vector_db\cnas_calibration\chroma.sqlite3")
    $distReady = Test-Path (Join-Path $ProjectRoot "frontend\dist\index.html")
    $pdfMdOk = Test-Path (Join-Path $ProjectRoot "pdf_md.py")
    $mdParserOk = Test-Path (Join-Path $ProjectRoot "md_parser_no_llm.py")
    $wingetOk = [bool]$wingetExe
    Write-Info "资源预检: models/config.json=$modelOk, bge-m3.rar=$rarOk, cnas_db=$dbReady, frontend_dist=$distReady, pdf_md=$pdfMdOk, md_parser=$mdParserOk, winget=$wingetOk"
    if ($detectedEnvType -eq "missing") {
        Write-Warn "CheckOnly 结束: 尚未安装 Conda 或 Python 3.11（正式运行 install.bat 将自动尝试安装 Python 3.11）。"
        exit 1
    }
    Write-Ok "CheckOnly 预检通过（未做任何文件修改）。"
    exit 0
}

if ($detectedEnvType -eq "missing") {
    if ($NoAutoBootstrap -or $EnvType -eq "conda") {
        throw "未找到 Conda 或 Python 3.11，请先安装 Miniconda 或 Python 3.11 并加入 PATH。"
    }
    Write-Warn "当前电脑未检测到 Conda 或 Python 3.11，尝试自动引导安装 Python 3.11..."
    $basePyInfo = Install-Python311Bootstrap
    if (-not $basePyInfo.Exe) {
        throw "自动安装 Python 3.11 失败（可能处于离线环境）。请手动安装 Python 3.11.9 或 Miniconda3 后重新运行 install.bat。"
    }
    Write-Ok "自动安装 Python 3.11 成功: $($basePyInfo.Exe)"
    $detectedEnvType = "venv"
}

# 1. 创建或定位 Python 环境
$targetPython = $null
if ($detectedEnvType -eq "conda") {
    $targetPython = Resolve-InstalledCondaPython $condaExe $EnvName
    if (-not $targetPython) {
        Write-Info "创建 Conda 环境 $EnvName (python=3.11)..."
        $rc = Invoke-Native $condaExe @("create", "-n", $EnvName, "python=3.11", "-y")
        if ($rc -ne 0) { throw "Conda 创建环境失败 (exit=$rc)。" }
        $targetPython = Resolve-InstalledCondaPython $condaExe $EnvName
    } else {
        Write-Ok "复用已有 Conda 环境: $targetPython"
    }
    if (-not $targetPython) { throw "无法定位 Conda 环境 $EnvName 的 python.exe。" }
    $targetVer = Get-PythonMinorVersion $targetPython @()
    if ($targetVer -and $targetVer -ne "3.11") {
        Write-Warn "现有环境 $EnvName 的 Python 版本为 $targetVer（推荐 3.11），若出现依赖冲突可更换 -EnvName 重建。"
    }
} else {
    if (-not $basePyInfo.Exe) {
        throw "选择了 venv 模式，但未找到 Python 3.11。"
    }
    $venvDir = Join-Path $ProjectRoot ".venv"
    $venvPython = Join-Path $venvDir "Scripts\python.exe"
    if (-not (Test-Path $venvPython)) {
        Write-Info "创建 Python 3.11 虚拟环境 $venvDir..."
        $rc = Invoke-Native $basePyInfo.Exe ($basePyInfo.Prefix + @("-m", "venv", $venvDir))
        if ($rc -ne 0) { throw "创建 .venv 失败 (exit=$rc)。" }
    } else {
        Write-Ok "复用已有虚拟环境: $venvPython"
    }
    $targetPython = $venvPython
}

Set-PythonEnvPath $targetPython

# 2. 安装 Python 依赖
Write-Info "升级 pip / wheel..."
$pipCommon = @("-m", "pip", "install", "--upgrade", "pip", "wheel")
if ($PipIndex) { $pipCommon += @("-i", $PipIndex) }
$pipUpRc = Invoke-Native $targetPython $pipCommon
if ($pipUpRc -ne 0) {
    Write-Warn "升级 pip 返回退出码 $pipUpRc，继续尝试安装主依赖清单..."
}

$reqFile = Join-Path $ProjectRoot "requirements.txt"
$tempReqFile = $null
try {
    if ($detectedMode -eq "cpu") {
        Write-Info "当前选择 CPU 模式安装，自动生成无 CUDA 依赖清单..."
        $tempReqFile = Join-Path $env:TEMP "docverify_req_cpu_$([guid]::NewGuid().ToString('N')).txt"
        $lines = Get-Content $reqFile -Encoding UTF8 | Where-Object {
            $_ -notmatch "^\s*--extra-index-url\s+https://download\.pytorch\.org" -and
            $_ -notmatch "^\s*lmdeploy==" -and
            $_ -notmatch "^\s*triton-windows=="
        } | ForEach-Object {
            if ($_ -match "^\s*torch==2\.8\.0\+cu126") { "torch==2.8.0" }
            elseif ($_ -match "^\s*torchvision==0\.23\.0\+cu126") { "torchvision==0.23.0" }
            else { $_ }
        }
        Write-Utf8NoBom $tempReqFile ($lines -join "`r`n")
        $installArgs = @("-m", "pip", "install", "-r", $tempReqFile)
    } else {
        Write-Info "当前选择 GPU (CUDA 12.6) 模式安装 requirements.txt..."
        $installArgs = @("-m", "pip", "install", "-r", $reqFile)
    }
    if ($PipIndex) { $installArgs += @("-i", $PipIndex) }
    $instRc = Invoke-Native $targetPython $installArgs
    if ($instRc -ne 0) { throw "pip 安装依赖失败 (exit=$instRc)，请检查网络或尝试传入 -PipIndex 镜像。" }
    Write-Ok "Python 依赖安装完成。"
} finally {
    if ($tempReqFile -and (Test-Path $tempReqFile)) { Remove-Item $tempReqFile -Force -ErrorAction SilentlyContinue }
}

# 3. 初始化 .env 与目录
$runtimeDir = Join-Path $ProjectRoot ".runtime"
if (-not (Test-Path $runtimeDir)) { New-Item -ItemType Directory -Path $runtimeDir | Out-Null }

$initRc = Invoke-Native $targetPython @((Join-Path $ProjectRoot "scripts\init_env.py"), "--extract-models")
if ($initRc -ne 0) { throw "初始化 .env 失败 (exit=$initRc)。" }

if (-not (Test-Path (Join-Path $ProjectRoot "vector_db\cnas_calibration\chroma.sqlite3"))) {
    Write-Warn "未检测到 vector_db\cnas_calibration\chroma.sqlite3，请确认已复制 vector_db\ 目录。"
}

# 4. 构建或复用前端静态资源
$distIndex = Join-Path $ProjectRoot "frontend\dist\index.html"
if ($SkipFrontend) {
    Write-Info "已指定 -SkipFrontend，跳过前端构建。"
} elseif ((Test-Path $distIndex) -and (-not $RebuildFrontend)) {
    Write-Ok "检测到预构建前端 frontend\dist\index.html，直接复用（无需安装 Node.js；如需重新构建请加 -RebuildFrontend）。"
} else {
    if (-not ($nodeExe -and $npmExe) -and (-not $NoAutoBootstrap)) {
        if (Install-NodeLtsBootstrap) {
            $nodeExe = Get-Command node -ErrorAction SilentlyContinue
            $npmExe = Get-Command npm -ErrorAction SilentlyContinue
        }
    }
    if (-not ($nodeExe -and $npmExe)) {
        Write-Warn "未检测到 Node.js / npm 且无预构建 frontend\dist\index.html；请安装 Node.js 18+ 后运行 install.ps1 -RebuildFrontend，或直接从源机复制 frontend\dist\ 目录。"
    } else {
        Write-Info "安装前端依赖并构建 frontend\dist..."
        Push-Location (Join-Path $ProjectRoot "frontend")
        try {
            $feRc = 1
            if (Test-Path "package-lock.json") {
                $feRc = Invoke-Native $npmExe.Source @("ci")
                if ($feRc -ne 0) { $feRc = Invoke-Native $npmExe.Source @("install") }
            } else {
                $feRc = Invoke-Native $npmExe.Source @("install")
            }
            if ($feRc -ne 0) { throw "npm install 失败 (exit=$feRc)。" }
            $buildRc = Invoke-Native $npmExe.Source @("run", "build")
            if ($buildRc -ne 0) { throw "npm run build 失败 (exit=$buildRc)。" }
            Write-Ok "前端构建完成 (frontend\dist)。"
        } finally {
            Pop-Location
        }
    }
}

# 5. 保存安装元数据（UTF-8 无 BOM，兼容跨脚本读取）
$meta = @{
    installed_at = (Get-Date).ToString("o")
    env_type     = $detectedEnvType
    env_name     = $EnvName
    mode         = $detectedMode
    python_exe   = $targetPython
} | ConvertTo-Json -Depth 4
Write-Utf8NoBom (Join-Path $runtimeDir "install_meta.json") $meta

# 6. 环境自检
if (-not $SkipEnvCheck) {
    Write-Info "运行部署诊断检查 (scripts/check_env.py)..."
    $chkRc = Invoke-Native $targetPython @((Join-Path $ProjectRoot "scripts\check_env.py"))
    if ($chkRc -ne 0) {
        Write-Warn "环境自检发现未就绪项（例如缺少 API Key 或 models/），请按上方提示在网页系统设置中补齐。"
    }
}
