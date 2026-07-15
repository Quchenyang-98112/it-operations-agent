@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo ===================================================
echo   智能运维Agent系统 - 快速启动
echo ===================================================
echo.

REM 检查 Python
python --version >nul 2>&1
if errorlevel 1 (
    echo [错误] 未找到 Python，请先安装 Python 3.9+
    pause
    exit /b 1
)

REM 安装依赖
echo [1/3] 检查依赖...
pip show fastapi >nul 2>&1
if errorlevel 1 (
    echo   正在安装依赖...
    pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
)

REM 初始化数据库和种子数据
echo [2/3] 初始化数据库和演示数据...
cd backend
python -c "from seed_data import seed_devices; seed_devices()"

REM 启动服务
echo [3/3] 启动服务...
echo.
echo   Agent Dashboard: http://localhost:8000
echo   API文档:         http://localhost:8000/api/docs
echo   Prometheus指标:  http://localhost:8000/api/v1/metrics
echo.
echo   按 Ctrl+C 停止服务
echo ===================================================
echo.
python main.py

pause
