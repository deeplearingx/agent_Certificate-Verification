param(
    [int]$Port = 8000,
    [int]$FrontendPort = 5190,
    [string]$HostAddr = "127.0.0.1",
    [switch]$Dev,
    [switch]$NoBrowser
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectRoot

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

function Resolve-ProjectPython {
    $metaPath = Join-Path $ProjectRoot ".runtime\install_meta.json"
    if (Test-Path $metaPath) {
        try {
            $raw = [System.IO.File]::ReadAllText($metaPath, [System.Text.Encoding]::UTF8).TrimStart([char]0xFEFF)
            $meta = $raw | ConvertFrom-Json
            if ($meta.python_exe -and (Test-Path $meta.python_exe)) {
                return $meta.python_exe
            }
        } catch {}
    }
    $candidates = @(
        "D:\conda_envs\docverify-gpu\python.exe",
        (Join-Path $ProjectRoot ".venv\Scripts\python.exe"),
        (Join-Path $env:USERPROFILE ".conda\envs\docverify-gpu\python.exe"),
        (Join-Path $env:USERPROFILE "miniconda3\envs\docverify-gpu\python.exe"),
        (Join-Path $env:USERPROFILE "anaconda3\envs\docverify-gpu\python.exe"),
        (Join-Path $env:LOCALAPPDATA "miniconda3\envs\docverify-gpu\python.exe"),
        "C:\ProgramData\miniconda3\envs\docverify-gpu\python.exe"
    )
    foreach ($p in $candidates) {
        if ($p -and (Test-Path $p)) { return $p }
    }
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd -and ($cmd.Source -notlike "*\WindowsApps\*")) { return $cmd.Source }
    throw "未找到项目 Python 环境，请先运行 install.bat 或 install.ps1。"
}

function Test-PortOccupied([string]$BindHost, [int]$CheckPort) {
    $probeHost = if ($BindHost -eq "0.0.0.0") { "127.0.0.1" } else { $BindHost }
    $client = $null
    try {
        $client = New-Object System.Net.Sockets.TcpClient
        $async = $client.BeginConnect($probeHost, $CheckPort, $null, $null)
        if ($async.AsyncWaitHandle.WaitOne(250, $false)) {
            $client.EndConnect($async)
            return $true
        }
    } catch {
    } finally {
        if ($client) { $client.Dispose() }
    }
    $listener = $null
    try {
        $ip = [System.Net.IPAddress]::Parse($probeHost)
        $listener = New-Object System.Net.Sockets.TcpListener($ip, $CheckPort)
        $listener.Start()
        return $false
    } catch {
        return $true
    } finally {
        if ($listener) { $listener.Stop() }
    }
}

$pythonExe = Resolve-ProjectPython
Set-PythonEnvPath $pythonExe
Write-Host "[INFO] 使用 Python: $pythonExe" -ForegroundColor Cyan

if (-not (Test-Path (Join-Path $ProjectRoot ".env"))) {
    $initScript = Join-Path $ProjectRoot "scripts\init_env.py"
    if (Test-Path $initScript) {
        $prev = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        & $pythonExe $initScript
        $ErrorActionPreference = $prev
        Write-Host "[WARN] 未检测到 .env，已初始化默认配置与加密密钥；请在网页“系统设置”中填写 API Key。" -ForegroundColor Yellow
    } elseif (Test-Path (Join-Path $ProjectRoot ".env.example")) {
        Copy-Item (Join-Path $ProjectRoot ".env.example") (Join-Path $ProjectRoot ".env")
        Write-Host "[WARN] 未检测到 .env，已从 .env.example 复制；请在网页“系统设置”中填写 API Key。" -ForegroundColor Yellow
    }
}

$distIndex = Join-Path $ProjectRoot "frontend\dist\index.html"
if (-not $Dev -and -not (Test-Path $distIndex)) {
    Write-Host "[WARN] 未检测到 frontend\dist\index.html，自动切换为 -Dev 开发双端口模式。" -ForegroundColor Yellow
    $Dev = $true
}

if (Test-PortOccupied $HostAddr $Port) {
    Write-Host "[ERROR] 端口 $Port 已被占用！请关闭占用该端口的程序，或改用: .\start.ps1 -Port $($Port + 1)" -ForegroundColor Red
    exit 1
}

$browserHost = if ($HostAddr -eq "0.0.0.0") { "127.0.0.1" } else { $HostAddr }

if (-not $Dev) {
    $env:DOC_VERIFICATION_SERVE_FRONTEND = "1"
    $targetUrl = "http://${browserHost}:${Port}/overview"
    Write-Host "[INFO] 启动单端口服务模式: $targetUrl（按 Ctrl+C 停止）" -ForegroundColor Green
    if (-not $NoBrowser) {
        Start-Job -ScriptBlock {
            param($healthUrl, $openUrl)
            for ($i = 0; $i -lt 45; $i++) {
                try {
                    $resp = Invoke-WebRequest -Uri $healthUrl -UseBasicParsing -TimeoutSec 2
                    if ($resp.StatusCode -eq 200) {
                        Start-Process $openUrl
                        return
                    }
                } catch {}
                Start-Sleep -Seconds 1
            }
        } -ArgumentList "http://${browserHost}:${Port}/api/v1/health", $targetUrl | Out-Null
    }
    & $pythonExe -m uvicorn api.app:APP --host $HostAddr --port $Port
    exit $LASTEXITCODE
} else {
    $npmCmd = Get-Command npm -ErrorAction SilentlyContinue
    if (-not $npmCmd) {
        Write-Host "[ERROR] 缺少 frontend\dist\index.html 且未安装 npm，无法启动开发模式。请安装 Node.js 18+ 后运行 install.ps1 -RebuildFrontend，或复制预构建的 frontend\dist\ 目录。" -ForegroundColor Red
        exit 1
    }
    if (Test-PortOccupied $HostAddr $FrontendPort) {
        Write-Host "[ERROR] 前端端口 $FrontendPort 已被占用！可改用: .\start.ps1 -Dev -FrontendPort $($FrontendPort + 1)" -ForegroundColor Red
        exit 1
    }
    $env:DOC_VERIFICATION_SERVE_FRONTEND = "0"
    $apiProc = Start-Process -FilePath $pythonExe -ArgumentList @("-m", "uvicorn", "api.app:APP", "--host", $HostAddr, "--port", "$Port") -WorkingDirectory $ProjectRoot -PassThru
    $targetUrl = "http://${browserHost}:${FrontendPort}/overview"
    Write-Host "[INFO] 后端 API 已启动 (PID=$($apiProc.Id)): http://${HostAddr}:${Port}" -ForegroundColor Green
    Write-Host "[INFO] 启动前端 Vite 开发服务: $targetUrl（按 Ctrl+C 停止）" -ForegroundColor Green
    try {
        if (-not $NoBrowser) {
            Start-Job -ScriptBlock {
                param($openUrl)
                for ($i = 0; $i -lt 30; $i++) {
                    try {
                        $resp = Invoke-WebRequest -Uri $openUrl -UseBasicParsing -TimeoutSec 2
                        if ($resp.StatusCode -eq 200) {
                            Start-Process $openUrl
                            return
                        }
                    } catch {}
                    Start-Sleep -Seconds 1
                }
            } -ArgumentList $targetUrl | Out-Null
        }
        Push-Location (Join-Path $ProjectRoot "frontend")
        try {
            $prev = $ErrorActionPreference
            $ErrorActionPreference = "Continue"
            & $npmCmd.Source run dev -- --host $HostAddr --port $FrontendPort
            $ErrorActionPreference = $prev
        } finally {
            Pop-Location
        }
    } finally {
        if ($apiProc -and -not $apiProc.HasExited) {
            Stop-Process -Id $apiProc.Id -Force -ErrorAction SilentlyContinue
        }
    }
}
