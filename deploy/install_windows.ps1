# ============================================
# 智能运维Agent系统 - Windows部署脚本
# PowerShell
# ============================================

Write-Host "=========================================" -ForegroundColor Cyan
Write-Host "  智能运维Agent系统 - Windows部署" -ForegroundColor Cyan
Write-Host "=========================================" -ForegroundColor Cyan
Write-Host ""

$PROJECT_DIR = "C:\itops-agent"
$PYTHON_CMD = "python"

# [1] 检查Python
Write-Host "[1/5] 检查Python环境..." -ForegroundColor Yellow
try {
    $ver = & $PYTHON_CMD --version 2>&1
    Write-Host "  $ver" -ForegroundColor Green
} catch {
    Write-Host "错误: 未找到Python，请从 https://www.python.org/downloads/ 安装Python 3.9+" -ForegroundColor Red
    exit 1
}

# [2] 创建目录
Write-Host "[2/5] 创建项目目录..." -ForegroundColor Yellow
New-Item -ItemType Directory -Force -Path "$PROJECT_DIR\backend", "$PROJECT_DIR\frontend", "$PROJECT_DIR\prometheus", "$PROJECT_DIR\grafana", "$PROJECT_DIR\config", "$PROJECT_DIR\data\logs", "$PROJECT_DIR\data\reports", "$PROJECT_DIR\deploy" | Out-Null
Write-Host "  目录已创建: $PROJECT_DIR" -ForegroundColor Green

# [3] 安装Python依赖
Write-Host "[3/5] 安装Python依赖..." -ForegroundColor Yellow
Set-Location $PROJECT_DIR
& $PYTHON_CMD -m pip install --upgrade pip
& $PYTHON_CMD -m pip install -r requirements.txt
Write-Host "  依赖安装完成" -ForegroundColor Green

# [4] 下载Prometheus (Windows)
Write-Host "[4/5] 下载Prometheus..." -ForegroundColor Yellow
$PROM_VERSION = "2.48.1"
$PROM_URL = "https://github.com/prometheus/prometheus/releases/download/v$PROM_VERSION/prometheus-$PROM_VERSION.windows-amd64.zip"

if (-not (Test-Path "$PROJECT_DIR\prometheus\prometheus.exe")) {
    try {
        $zipPath = "$env:TEMP\prometheus.zip"
        Invoke-WebRequest -Uri $PROM_URL -OutFile $zipPath
        Expand-Archive -Path $zipPath -DestinationPath "$env:TEMP\prometheus_extract" -Force
        Copy-Item -Path "$env:TEMP\prometheus_extract\prometheus-$PROM_VERSION.windows-amd64\*" -Destination "$PROJECT_DIR\prometheus\" -Recurse
        Remove-Item -Path $zipPath, "$env:TEMP\prometheus_extract" -Recurse -Force
        Write-Host "  Prometheus 已下载到 $PROJECT_DIR\prometheus\" -ForegroundColor Green
    } catch {
        Write-Host "  下载Prometheus失败，请手动下载: https://prometheus.io/download/" -ForegroundColor Red
    }
} else {
    Write-Host "  Prometheus 已存在" -ForegroundColor Green
}

# [5] 创建启动脚本
Write-Host "[5/5] 创建Windows启动脚本..." -ForegroundColor Yellow

# Agent启动脚本
$agentBat = @"
@echo off
cd /d $PROJECT_DIR\backend
echo =========================================
echo   智能运维Agent系统 v1.0.0
echo =========================================
echo.
echo Agent WebUI:      http://localhost:8000
echo API Docs:         http://localhost:8000/api/docs
echo.
python main.py
pause
"@
$agentBat | Out-File -FilePath "$PROJECT_DIR\start_agent.bat" -Encoding Default

# Prometheus启动脚本
$promBat = @"
@echo off
cd /d $PROJECT_DIR\prometheus
echo 启动Prometheus (端口: 9090)...
prometheus.exe --config.file=prometheus.yml --web.listen-address=:9090
pause
"@
$promBat | Out-File -FilePath "$PROJECT_DIR\start_prometheus.bat" -Encoding Default

# 一键启动脚本
$allBat = @"
@echo off
echo =========================================
echo   智能运维Agent系统 - 一键启动
echo =========================================
echo.
echo 启动Prometheus (端口: 9090)...
start "Prometheus" cmd /c "$PROJECT_DIR\prometheus\prometheus.exe --config.file=$PROJECT_DIR\prometheus\prometheus.yml --web.listen-address=:9090"

echo 等待Prometheus启动...
timeout /t 5 /nobreak >nul

echo 启动Agent系统 (端口: 8000)...
cd /d $PROJECT_DIR\backend
python main.py
pause
"@
$allBat | Out-File -FilePath "$PROJECT_DIR\start_all.bat" -Encoding Default

Write-Host ""
Write-Host "=========================================" -ForegroundColor Green
Write-Host "  部署完成!" -ForegroundColor Green
Write-Host "=========================================" -ForegroundColor Green
Write-Host ""
Write-Host "启动方式:" -ForegroundColor Yellow
Write-Host "  一键启动:   $PROJECT_DIR\start_all.bat" -ForegroundColor White
Write-Host "  只启动Agent: $PROJECT_DIR\start_agent.bat" -ForegroundColor White
Write-Host "  只启动Prometheus: $PROJECT_DIR\start_prometheus.bat" -ForegroundColor White
Write-Host ""
Write-Host "访问地址:" -ForegroundColor Yellow
Write-Host "  Agent系统:  http://localhost:8000" -ForegroundColor White
Write-Host "  Prometheus: http://localhost:9090" -ForegroundColor White
Write-Host "  API文档:    http://localhost:8000/api/docs" -ForegroundColor White
Write-Host ""
Write-Host "注意: Grafana需要单独安装" -ForegroundColor Yellow
Write-Host "  下载Grafana: https://grafana.com/grafana/download" -ForegroundColor White
Write-Host "  安装后导入仪表盘: $PROJECT_DIR\grafana\dashboard-itops.json" -ForegroundColor White
Write-Host ""
