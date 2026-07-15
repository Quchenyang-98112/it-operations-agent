"""智能运维Agent系统 - 主入口"""
import asyncio
import json
import os
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Dict, Set, Optional

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Depends, HTTPException, BackgroundTasks
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session
from loguru import logger

from config import settings
from models import init_db, get_db, Device, FaultEvent, ApprovalRecord, ActionLog
from agent_engine import agent
from api_routes import router as api_router
from monitoring_service import MonitoringService
from report_service import ReportService
from ws_manager import ws_manager
from ssh_executor import ssh_executor

# 配置日志
logger.add(
    "data/logs/itops_{time:YYYY-MM-DD}.log",
    rotation="00:00",
    retention=f"{settings.DATA_RETENTION_DAYS} days",
    level="INFO",
    encoding="utf-8"
)


# ==================== 应用生命周期 ====================

@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用启动和关闭时的操作"""
    # 启动时
    logger.info("=" * 60)
    logger.info(f"  {settings.APP_NAME} v{settings.APP_VERSION} 启动中...")
    logger.info("=" * 60)

    # 初始化数据库
    os.makedirs("data", exist_ok=True)
    os.makedirs("data/logs", exist_ok=True)
    os.makedirs("data/reports", exist_ok=True)
    init_db()
    logger.info("数据库初始化完成")

    # 启动监控服务
    monitoring_service = MonitoringService()
    monitoring_task = asyncio.create_task(monitoring_service.start())
    logger.info("监控服务已启动")

    # 启动报告服务
    report_service = ReportService()
    report_task = asyncio.create_task(report_service.start())
    logger.info("报告服务已启动")

    # 启动SSH连接池空闲清理任务
    ssh_cleaner_task = asyncio.create_task(ssh_executor.start_idle_cleaner(interval=60))
    logger.info("SSH连接池管理已启动")

    # 存储全局引用
    app.state.monitoring_service = monitoring_service
    app.state.report_service = report_service
    app.state.monitoring_task = monitoring_task
    app.state.report_task = report_task
    app.state.ssh_cleaner_task = ssh_cleaner_task

    logger.info(f"服务已就绪: http://{settings.APP_HOST}:{settings.APP_PORT}")
    logger.info(f"WebSocket: ws://{settings.APP_HOST}:{settings.APP_PORT}/ws")
    logger.info("=" * 60)

    yield

    # 关闭时
    logger.info("正在关闭服务...")
    monitoring_task.cancel()
    report_task.cancel()
    app.state.ssh_cleaner_task.cancel()
    try:
        await monitoring_task
    except asyncio.CancelledError:
        pass
    try:
        await report_task
    except asyncio.CancelledError:
        pass
    try:
        await app.state.ssh_cleaner_task
    except asyncio.CancelledError:
        pass
    # 关闭所有SSH连接
    await ssh_executor.cleanup()
    logger.info("服务已关闭")


# ==================== FastAPI应用 ====================

app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    lifespan=lifespan,
    docs_url="/api/docs",
    redoc_url="/api/redoc"
)

# CORS中间件
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 注册API路由
app.include_router(api_router, prefix="/api/v1")


# ==================== WebSocket端点 ====================

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    """WebSocket连接 - 实时通信"""
    client_id = f"client_{id(websocket)}"
    is_admin = False  # 生产中应通过token验证

    # 检查是否为管理员连接
    token = websocket.query_params.get("token")
    if token == settings.SECRET_KEY:
        is_admin = True

    await ws_manager.connect(websocket, client_id, is_admin)

    try:
        while True:
            data = await websocket.receive_json()
            msg_type = data.get("type")

            if msg_type == "ping":
                await websocket.send_json({"type": "pong", "timestamp": datetime.now().isoformat()})

            elif msg_type == "approval_response":
                # 管理员对审批请求的响应
                await handle_approval_response(data)

            elif msg_type == "manual_detect":
                # 手动触发故障检测
                device_id = data.get("device_id")
                if device_id:
                    result = await agent.detect_fault(device_id, data.get("metrics", {}))
                    await websocket.send_json({
                        "type": "detect_result",
                        "fault": result.to_dict() if result else None
                    })

            elif msg_type == "query_devices":
                # 查询设备列表
                db = next(get_db())
                try:
                    devices = db.query(Device).all()
                    device_list = []
                    for d in devices:
                        device_list.append({
                            "id": d.id,
                            "name": d.name,
                            "device_type": d.device_type,
                            "ip_address": d.ip_address,
                            "location": d.location,
                            "is_active": d.is_active
                        })
                    await websocket.send_json({
                        "type": "device_list",
                        "devices": device_list
                    })
                finally:
                    db.close()

            elif msg_type == "query_faults":
                # 查询故障列表
                db = next(get_db())
                try:
                    faults = db.query(FaultEvent).order_by(
                        FaultEvent.detected_at.desc()
                    ).limit(50).all()
                    fault_list = []
                    for f in faults:
                        fault_list.append({
                            "id": f.id,
                            "device_id": f.device_id,
                            "title": f.title,
                            "severity": f.severity,
                            "status": f.status,
                            "detected_at": f.detected_at.isoformat() if f.detected_at else None,
                            "resolved_at": f.resolved_at.isoformat() if f.resolved_at else None
                        })
                    await websocket.send_json({
                        "type": "fault_list",
                        "faults": fault_list
                    })
                finally:
                    db.close()

    except WebSocketDisconnect:
        ws_manager.disconnect(client_id)
    except Exception as e:
        logger.error(f"WebSocket异常: {e}")
        ws_manager.disconnect(client_id)


async def handle_approval_response(data: dict):
    """处理管理员的审批响应"""
    approval_id = data.get("approval_id")
    decision = data.get("decision")  # approve / reject / modify
    admin_feedback = data.get("feedback", "")
    admin_reasoning = data.get("reasoning", "")
    admin_action = data.get("admin_action", "")

    if not approval_id or not decision:
        return

    db = next(get_db())
    try:
        approval = db.query(ApprovalRecord).filter(
            ApprovalRecord.id == approval_id
        ).first()

        if not approval:
            return

        approval.admin_decision = decision
        approval.admin_feedback = admin_feedback
        approval.admin_reasoning = admin_reasoning
        approval.admin_action = admin_action
        approval.responded_at = datetime.now()

        if decision == "approve":
            approval.status = "approved"
        elif decision == "reject":
            approval.status = "rejected"
        elif decision == "modify":
            approval.status = "modified"

        # 同步更新故障状态
        fault = db.query(FaultEvent).filter(
            FaultEvent.id == approval.fault_event_id
        ).first()
        if fault:
            if decision == "approve" or decision == "modify":
                fault.status = "resolving"
            elif decision == "reject":
                fault.status = "rejected"

        db.commit()

        logger.info(f"[审批] #{approval_id}: 管理员 {decision} (反馈: {admin_feedback[:100]})")

    except Exception as e:
        logger.error(f"[审批] 处理失败: {e}")
        db.rollback()
    finally:
        db.close()


# ==================== 根路径 - Dashboard页面 ====================

@app.get("/", response_class=HTMLResponse)
async def root():
    """返回Dashboard首页"""
    frontend_path = os.path.join(os.path.dirname(__file__), "..", "frontend", "index.html")
    if os.path.exists(frontend_path):
        with open(frontend_path, "r", encoding="utf-8") as f:
            return f.read()
    return """
    <html>
        <body>
            <h1>IT运维Agent系统</h1>
            <p>服务已启动。请访问 <a href="/api/docs">API文档</a></p>
        </body>
    </html>
    """


@app.get("/test", response_class=HTMLResponse)
async def test_panel():
    """返回故障模拟测试面板"""
    panel_path = os.path.join(os.path.dirname(__file__), "..", "frontend", "test_panel.html")
    if os.path.exists(panel_path):
        with open(panel_path, "r", encoding="utf-8") as f:
            return f.read()
    return "<h1>测试面板文件未找到</h1>"


# ==================== 健康检查 ====================

@app.get("/health")
async def health_check():
    return {
        "status": "healthy",
        "app": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "timestamp": datetime.now().isoformat()
    }


# ==================== 启动入口 ====================

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "main:app",
        host=settings.APP_HOST,
        port=settings.APP_PORT,
        reload=settings.DEBUG,
        log_level="info"
    )
