"""智能运维Agent系统 - REST API路由"""
from datetime import datetime, timedelta
from typing import Optional, List
from fastapi import APIRouter, Depends, HTTPException, Query, BackgroundTasks, Response
from sqlalchemy.orm import Session
from sqlalchemy import func, desc
from pydantic import BaseModel
from loguru import logger

from models import (
    get_db, Device, FaultEvent, ApprovalRecord, ActionLog, 
    Report, SystemLog, DeviceMetric, DeviceType, FaultSeverity, FaultStatus
)
from agent_engine import agent
from monitoring_service import get_prometheus_metrics
from ssh_executor import ssh_executor
from command_validator import command_validator

router = APIRouter()


# ==================== 请求/响应模型 ====================

class DeviceCreate(BaseModel):
    name: str
    device_type: str
    ip_address: str
    location: Optional[str] = ""
    manufacturer: Optional[str] = ""
    model: Optional[str] = ""
    snmp_community: Optional[str] = ""
    metrics_endpoint: Optional[str] = ""
    tags: Optional[dict] = {}
    is_active: bool = True


class DeviceUpdate(BaseModel):
    name: Optional[str] = None
    device_type: Optional[str] = None
    ip_address: Optional[str] = None
    location: Optional[str] = None
    manufacturer: Optional[str] = None
    model: Optional[str] = None
    snmp_community: Optional[str] = None
    metrics_endpoint: Optional[str] = None
    ssh_port: Optional[int] = None
    ssh_username: Optional[str] = None
    ssh_password: Optional[str] = None
    ssh_key_path: Optional[str] = None
    ssh_enabled: Optional[bool] = None
    tags: Optional[dict] = None
    is_active: Optional[bool] = None


class ApprovalResponse(BaseModel):
    approval_id: int
    decision: str  # approve / reject / modify
    feedback: Optional[str] = ""
    reasoning: Optional[str] = ""
    admin_action: Optional[str] = ""


class MetricSubmit(BaseModel):
    device_id: int
    metrics: dict


class ReportGenerateRequest(BaseModel):
    report_type: str = "daily"  # daily / weekly / monthly / fault
    start_date: Optional[str] = None
    end_date: Optional[str] = None


class AgentChatRequest(BaseModel):
    fault_id: int
    message: str


# ==================== 设备管理API ====================

@router.get("/devices")
async def list_devices(
    device_type: Optional[str] = Query(None),
    is_active: Optional[bool] = Query(None),
    db: Session = Depends(get_db)
):
    """获取设备列表"""
    query = db.query(Device)
    if device_type:
        query = query.filter(Device.device_type == device_type)
    if is_active is not None:
        query = query.filter(Device.is_active == is_active)
    
    devices = query.order_by(Device.name).all()
    return {
        "total": len(devices),
        "devices": [_device_to_dict(d) for d in devices]
    }


@router.get("/devices/{device_id}")
async def get_device(device_id: int, db: Session = Depends(get_db)):
    """获取设备详情"""
    device = db.query(Device).filter(Device.id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="设备不存在")
    return _device_to_dict(device)


@router.post("/devices")
async def create_device(device: DeviceCreate, db: Session = Depends(get_db)):
    """创建设备"""
    db_device = Device(**device.model_dump())
    db.add(db_device)
    db.commit()
    db.refresh(db_device)
    logger.info(f"设备已创建: {db_device.name} ({db_device.ip_address})")
    return _device_to_dict(db_device)


@router.put("/devices/{device_id}")
async def update_device(device_id: int, updates: DeviceUpdate, db: Session = Depends(get_db)):
    """更新设备"""
    device = db.query(Device).filter(Device.id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="设备不存在")
    
    update_data = updates.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(device, key, value)
    device.updated_at = datetime.now()
    db.commit()
    
    return _device_to_dict(device)


@router.delete("/devices/{device_id}")
async def delete_device(device_id: int, db: Session = Depends(get_db)):
    """删除设备"""
    device = db.query(Device).filter(Device.id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="设备不存在")
    db.delete(device)
    db.commit()
    return {"message": "设备已删除"}


# ==================== 监控指标API ====================

@router.get("/metrics/current/{device_id}")
async def get_current_metrics(device_id: int, db: Session = Depends(get_db)):
    """获取设备当前指标"""
    device = db.query(Device).filter(Device.id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="设备不存在")
    
    # 获取最近5分钟的指标
    cutoff = datetime.now() - timedelta(minutes=5)
    metrics = db.query(DeviceMetric).filter(
        DeviceMetric.device_id == device_id,
        DeviceMetric.timestamp >= cutoff
    ).order_by(desc(DeviceMetric.timestamp)).all()
    
    # 聚合为最新值
    latest = {}
    for m in metrics:
        if m.metric_name not in latest:
            latest[m.metric_name] = {
                "value": m.metric_value,
                "unit": m.unit,
                "timestamp": m.timestamp.isoformat()
            }
    
    return {
        "device_id": device_id,
        "device_name": device.name,
        "metrics": latest
    }


@router.post("/metrics/submit")
async def submit_metrics(data: MetricSubmit, db: Session = Depends(get_db)):
    """提交指标数据"""
    device = db.query(Device).filter(Device.id == data.device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="设备不存在")
    
    now = datetime.now()
    for name, value in data.metrics.items():
        if isinstance(value, (int, float)):
            metric = DeviceMetric(
                device_id=data.device_id,
                metric_name=name,
                metric_value=float(value),
                timestamp=now
            )
            db.add(metric)
    
    db.commit()
    
    # 提交指标后自动触发故障检测
    from main import ws_manager
    # 在后台检测故障
    try:
        fault = await agent.detect_fault(data.device_id, {"metrics": data.metrics})
        if fault:
            return {
                "message": "指标已提交，已检测到故障",
                "fault_id": fault.id,
                "fault_title": fault.title
            }
    except Exception as e:
        logger.warning(f"故障检测异常(不影响指标提交): {e}")
    
    return {"message": "指标已提交"}


# ==================== 故障管理API ====================

@router.get("/faults")
async def list_faults(
    status: Optional[str] = Query(None),
    severity: Optional[str] = Query(None),
    device_id: Optional[int] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db)
):
    """获取故障列表"""
    query = db.query(FaultEvent)
    if status:
        query = query.filter(FaultEvent.status == status)
    if severity:
        query = query.filter(FaultEvent.severity == severity)
    if device_id:
        query = query.filter(FaultEvent.device_id == device_id)
    
    faults = query.order_by(desc(FaultEvent.detected_at)).limit(limit).all()
    return {
        "total": len(faults),
        "faults": [_fault_to_dict(f) for f in faults]
    }


@router.get("/faults/{fault_id}")
async def get_fault_detail(fault_id: int, db: Session = Depends(get_db)):
    """获取故障详情(含审批记录)"""
    fault = db.query(FaultEvent).filter(FaultEvent.id == fault_id).first()
    if not fault:
        raise HTTPException(status_code=404, detail="故障不存在")
    
    # 获取审批记录
    approvals = db.query(ApprovalRecord).filter(
        ApprovalRecord.fault_event_id == fault_id
    ).order_by(ApprovalRecord.step_number).all()
    
    # 获取操作日志
    actions = db.query(ActionLog).filter(
        ActionLog.fault_event_id == fault_id
    ).order_by(ActionLog.executed_at).all()
    
    result = _fault_to_dict(fault)
    result["device"] = _device_to_dict(fault.device) if fault.device else None
    result["approvals"] = [
        {
            "id": a.id,
            "step_number": a.step_number,
            "agent_proposal": a.agent_proposal,
            "agent_reasoning": a.agent_reasoning,
            "agent_action": a.agent_action,
            "risk_level": a.risk_level,
            "expected_impact": a.expected_impact,
            "admin_decision": a.admin_decision,
            "admin_feedback": a.admin_feedback,
            "admin_reasoning": a.admin_reasoning,
            "admin_action": a.admin_action,
            "status": a.status,
            "created_at": a.created_at.isoformat() if a.created_at else None,
            "responded_at": a.responded_at.isoformat() if a.responded_at else None
        }
        for a in approvals
    ]
    result["actions"] = [
        {
            "id": a.id,
            "action_type": a.action_type,
            "action_command": a.action_command,
            "action_result": a.action_result,
            "success": a.success,
            "executed_at": a.executed_at.isoformat() if a.executed_at else None
        }
        for a in actions
    ]
    
    return result


@router.get("/faults/{fault_id}/timeline")
async def get_fault_timeline(fault_id: int, db: Session = Depends(get_db)):
    """获取故障处理时间线"""
    fault = db.query(FaultEvent).filter(FaultEvent.id == fault_id).first()
    if not fault:
        raise HTTPException(status_code=404, detail="故障不存在")
    
    timeline = []
    
    # 故障检测
    if fault.detected_at:
        timeline.append({
            "time": fault.detected_at.isoformat(),
            "event": "故障检测",
            "detail": f"检测到{fault.severity}级别故障: {fault.title}",
            "type": "detection"
        })
    
    # 审批记录
    approvals = db.query(ApprovalRecord).filter(
        ApprovalRecord.fault_event_id == fault_id
    ).order_by(ApprovalRecord.created_at).all()
    for a in approvals:
        timeline.append({
            "time": a.created_at.isoformat(),
            "event": f"步骤{a.step_number}: Agent提交方案",
            "detail": a.agent_proposal,
            "type": "approval_request"
        })
        if a.responded_at:
            decision_label = {
                "approved": "批准",
                "rejected": "拒绝",
                "modified": "修改方案"
            }.get(a.status, a.status)
            timeline.append({
                "time": a.responded_at.isoformat(),
                "event": f"步骤{a.step_number}: 管理员{decision_label}",
                "detail": a.admin_feedback or a.admin_action or "",
                "type": "approval_response"
            })
    
    # 操作日志
    actions = db.query(ActionLog).filter(
        ActionLog.fault_event_id == fault_id
    ).order_by(ActionLog.executed_at).all()
    for a in actions:
        timeline.append({
            "time": a.executed_at.isoformat() if a.executed_at else None,
            "event": f"执行操作: {a.action_type}",
            "detail": a.action_result or "",
            "type": "action",
            "success": a.success
        })
    
    # 故障解决
    if fault.resolved_at:
        timeline.append({
            "time": fault.resolved_at.isoformat(),
            "event": "故障处理完成",
            "detail": fault.resolution_summary or "",
            "type": "resolution"
        })
    
    timeline.sort(key=lambda x: x.get("time", ""))
    return {"fault_id": fault_id, "timeline": timeline}


# ==================== 审批管理API(核心接口) ====================

@router.get("/approvals/pending")
async def get_pending_approvals(db: Session = Depends(get_db)):
    """获取待审批列表"""
    approvals = db.query(ApprovalRecord).filter(
        ApprovalRecord.status == "pending"
    ).order_by(ApprovalRecord.created_at).all()
    
    results = []
    for a in approvals:
        fault = db.query(FaultEvent).filter(FaultEvent.id == a.fault_event_id).first()
        results.append({
            "approval_id": a.id,
            "fault_id": a.fault_event_id,
            "device_name": fault.device.name if fault and fault.device else "Unknown",
            "fault_title": fault.title if fault else "",
            "fault_severity": fault.severity if fault else "",
            "step_number": a.step_number,
            "agent_proposal": a.agent_proposal,
            "agent_reasoning": a.agent_reasoning,
            "agent_action": a.agent_action,
            "risk_level": a.risk_level,
            "expected_impact": a.expected_impact,
            "created_at": a.created_at.isoformat()
        })
    
    return {"total": len(results), "pending_approvals": results}


@router.get("/approvals/{approval_id}")
async def get_approval_detail(approval_id: int, db: Session = Depends(get_db)):
    """获取审批详情"""
    approval = db.query(ApprovalRecord).filter(ApprovalRecord.id == approval_id).first()
    if not approval:
        raise HTTPException(status_code=404, detail="审批记录不存在")
    
    fault = db.query(FaultEvent).filter(FaultEvent.id == approval.fault_event_id).first()
    
    return {
        "approval_id": approval.id,
        "fault_id": approval.fault_event_id,
        "device_name": fault.device.name if fault and fault.device else "Unknown",
        "fault_title": fault.title if fault else "",
        "fault_description": fault.description if fault else "",
        "step_number": approval.step_number,
        "agent_proposal": approval.agent_proposal,
        "agent_reasoning": approval.agent_reasoning,
        "agent_action": approval.agent_action,
        "risk_level": approval.risk_level,
        "expected_impact": approval.expected_impact,
        "admin_decision": approval.admin_decision,
        "admin_feedback": approval.admin_feedback,
        "status": approval.status,
        "created_at": approval.created_at.isoformat(),
        "responded_at": approval.responded_at.isoformat() if approval.responded_at else None
    }


@router.post("/approvals/respond")
async def respond_to_approval(response: ApprovalResponse, db: Session = Depends(get_db)):
    """管理员响应审批请求 (批准/拒绝/修改方案)
    
    这是管理员与Agent交互的核心API:
    - approve: 同意Agent的方案，Agent继续执行
    - reject: 拒绝，管理员需提供feedback说明原因
    - modify: 管理员提供自己的方案，Agent按管理员方案执行
    """
    approval = db.query(ApprovalRecord).filter(
        ApprovalRecord.id == response.approval_id
    ).first()
    
    if not approval:
        raise HTTPException(status_code=404, detail="审批记录不存在")
    
    if approval.status != "pending":
        raise HTTPException(status_code=400, detail="该审批已被处理")
    
    # 验证决策合法性
    if response.decision not in ["approve", "reject", "modify"]:
        raise HTTPException(status_code=400, detail="无效的决策，请使用 approve/reject/modify")
    
    if response.decision == "reject" and not response.feedback:
        raise HTTPException(status_code=400, detail="拒绝时必须提供反馈说明(feedback)")
    
    if response.decision == "modify" and not response.admin_action:
        raise HTTPException(status_code=400, detail="修改方案时必须提供admin_action")
    
    # 更新审批记录
    approval.admin_decision = response.decision
    approval.admin_feedback = response.feedback or ""
    approval.admin_reasoning = response.reasoning or ""
    approval.admin_action = response.admin_action or ""
    approval.responded_at = datetime.now()
    
    if response.decision == "approve":
        approval.status = "approved"
    elif response.decision == "reject":
        approval.status = "rejected"
    elif response.decision == "modify":
        approval.status = "modified"
    
    # 更新故障状态
    fault = db.query(FaultEvent).filter(
        FaultEvent.id == approval.fault_event_id
    ).first()
    if fault:
        if response.decision in ["approve", "modify"]:
            fault.status = "resolving"
        elif response.decision == "reject":
            fault.status = "rejected"
    
    db.commit()
    
    logger.info(
        f"[API] 管理员响应审批 #{response.approval_id}: "
        f"{response.decision} (反馈: {response.feedback[:50] if response.feedback else 'N/A'})"
    )
    
    return {
        "message": "审批已处理",
        "approval_id": response.approval_id,
        "decision": response.decision,
        "fault_status": fault.status if fault else None
    }


# ==================== 报告API ====================

@router.get("/reports")
async def list_reports(
    report_type: Optional[str] = Query(None),
    limit: int = Query(20),
    db: Session = Depends(get_db)
):
    """获取报告列表"""
    query = db.query(Report)
    if report_type:
        query = query.filter(Report.report_type == report_type)
    
    reports = query.order_by(desc(Report.generated_at)).limit(limit).all()
    return {
        "total": len(reports),
        "reports": [
            {
                "id": r.id,
                "report_type": r.report_type,
                "title": r.title,
                "period_start": r.period_start.isoformat() if r.period_start else None,
                "period_end": r.period_end.isoformat() if r.period_end else None,
                "file_path": r.file_path,
                "generated_at": r.generated_at.isoformat() if r.generated_at else None
            }
            for r in reports
        ]
    }


@router.post("/reports/generate")
async def generate_report(
    request: ReportGenerateRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db)
):
    """生成报告"""
    from report_service import ReportService
    rs = ReportService()
    
    if request.report_type == "daily":
        result = await rs.generate_daily_report(db)
    elif request.report_type == "weekly":
        result = await rs.generate_weekly_report(db)
    elif request.report_type == "monthly":
        result = await rs.generate_monthly_report(db)
    elif request.report_type == "fault":
        result = await rs.generate_fault_report(db)
    else:
        raise HTTPException(status_code=400, detail="不支持的报告类型")
    
    return result


@router.get("/reports/{report_id}")
async def get_report(report_id: int, db: Session = Depends(get_db)):
    """获取报告详情"""
    report = db.query(Report).filter(Report.id == report_id).first()
    if not report:
        raise HTTPException(status_code=404, detail="报告不存在")
    
    return {
        "id": report.id,
        "report_type": report.report_type,
        "title": report.title,
        "content": report.content,
        "period_start": report.period_start.isoformat() if report.period_start else None,
        "period_end": report.period_end.isoformat() if report.period_end else None,
        "file_path": report.file_path,
        "generated_at": report.generated_at.isoformat() if report.generated_at else None
    }


# ==================== Dashboard统计API ====================

@router.get("/dashboard/stats")
async def get_dashboard_stats(db: Session = Depends(get_db)):
    """获取Dashboard统计数据"""
    now = datetime.now()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    
    # 设备统计
    total_devices = db.query(func.count(Device.id)).scalar()
    active_devices = db.query(func.count(Device.id)).filter(Device.is_active == True).scalar()
    
    # 故障统计
    total_faults = db.query(func.count(FaultEvent.id)).scalar()
    active_faults = db.query(func.count(FaultEvent.id)).filter(
        FaultEvent.status.in_(["detected", "analyzing", "pending_approval", "resolving"])
    ).scalar()
    today_faults = db.query(func.count(FaultEvent.id)).filter(
        FaultEvent.detected_at >= today_start
    ).scalar()
    
    # 按严重级别统计
    severity_stats = {}
    for sev in [FaultSeverity.CRITICAL.value, FaultSeverity.WARNING.value, FaultSeverity.INFO.value]:
        count = db.query(func.count(FaultEvent.id)).filter(
            FaultEvent.severity == sev,
            FaultEvent.status.in_(["detected", "analyzing", "pending_approval", "resolving"])
        ).scalar()
        severity_stats[sev] = count
    
    # 待审批数量
    pending_approvals = db.query(func.count(ApprovalRecord.id)).filter(
        ApprovalRecord.status == "pending"
    ).scalar()
    
    # 设备类型分布
    type_dist = db.query(Device.device_type, func.count(Device.id)).group_by(Device.device_type).all()
    type_stats = {t: c for t, c in type_dist}
    
    return {
        "devices": {
            "total": total_devices,
            "active": active_devices,
            "by_type": type_stats
        },
        "faults": {
            "total": total_faults,
            "active": active_faults,
            "today": today_faults,
            "by_severity": severity_stats
        },
        "pending_approvals": pending_approvals,
        "timestamp": now.isoformat()
    }


# ==================== Prometheus指标端点 ====================

@router.get("/metrics")
async def prometheus_metrics():
    """Prometheus指标采集端点"""
    return Response(
        content=get_prometheus_metrics(),
        media_type="text/plain; charset=utf-8"
    )


# ==================== 系统日志API ====================

@router.get("/logs")
async def get_system_logs(
    level: Optional[str] = Query(None),
    limit: int = Query(100),
    db: Session = Depends(get_db)
):
    """获取系统日志"""
    query = db.query(SystemLog)
    if level:
        query = query.filter(SystemLog.level == level.upper())
    
    logs = query.order_by(desc(SystemLog.created_at)).limit(limit).all()
    return {
        "total": len(logs),
        "logs": [
            {
                "id": l.id,
                "level": l.level,
                "module": l.module,
                "message": l.message,
                "created_at": l.created_at.isoformat()
            }
            for l in logs
        ]
    }


# ==================== Agent对话API ⬅️ 新增LLM交互 ====================

@router.post("/agent/chat")
async def chat_with_agent(request: AgentChatRequest):
    """管理员与Agent对话（LLM驱动）
    
    管理员可以向Agent询问故障详情、表达自己的看法，Agent会用LLM理解并回复。
    """
    try:
        reply = await agent.chat_with_admin(request.fault_id, request.message)
        return {
            "fault_id": request.fault_id,
            "message": request.message,
            "reply": reply,
            "timestamp": datetime.now().isoformat()
        }
    except Exception as e:
        logger.error(f"[Agent对话] 异常: {e}")
        raise HTTPException(status_code=500, detail=f"Agent对话失败: {str(e)}")


@router.get("/agent/conversation/{fault_id}")
async def get_agent_conversation(fault_id: int):
    """获取Agent与管理员关于某个故障的对话历史"""
    history = agent.conversations.get(fault_id, [])
    return {
        "fault_id": fault_id,
        "messages": history,
        "total": len(history)
    }


# ==================== 故障模拟API (测试专用) ====================

@router.get("/simulator/scenarios")
async def get_simulator_scenarios():
    """获取所有可用的故障模拟场景"""
    from fault_simulator import SCENARIOS, DEVICE_NAMES
    return {
        "total": len(SCENARIOS),
        "scenarios": [
            {
                "id": s.id,
                "name": s.name,
                "category": s.category,
                "device_id": s.device_id,
                "device_name": DEVICE_NAMES.get(s.device_id, "Unknown"),
                "description": s.description.strip(),
                "expected": s.expected,
                "difficulty": s.difficulty,
                "metrics_keys": list(s.metrics.keys()),
            }
            for s in SCENARIOS
        ]
    }


@router.post("/simulator/run/{scenario_id}")
async def run_simulation_scenario(scenario_id: int):
    """运行指定故障场景模拟"""
    from fault_simulator import SCENARIOS, DEVICE_NAMES, FaultSimulator
    
    scenario = next((s for s in SCENARIOS if s.id == scenario_id), None)
    if not scenario:
        raise HTTPException(status_code=404, detail=f"场景 {scenario_id} 不存在，可选范围: 1-{len(SCENARIOS)}")

    async with FaultSimulator(verbose=False) as sim:
        result = await sim.run_scenario(scenario, wait_analysis=True)

    return {
        "scenario_id": scenario_id,
        "scenario_name": scenario.name,
        "device_id": scenario.device_id,
        "device_name": DEVICE_NAMES.get(scenario.device_id, "Unknown"),
        "fault_detected": result["fault_detected"],
        "fault_id": result["fault_id"],
        "fault_title": result["fault_title"],
        "fault_severity": result["fault_severity"],
        "approvals_count": len(result.get("approvals", [])),
        "approvals": [
            {
                "id": a.get("id"),
                "step_number": a.get("step_number"),
                "agent_proposal": a.get("agent_proposal"),
                "agent_reasoning": a.get("agent_reasoning", "")[:200],
                "agent_action": a.get("agent_action", "")[:200],
                "risk_level": a.get("risk_level"),
                "status": a.get("status"),
            }
            for a in result.get("approvals", [])
        ],
        "errors": result.get("errors", []),
        "timing": result.get("timing", {}),
    }


@router.post("/simulator/run-all")
async def run_all_simulations():
    """一键运行全部12个故障场景"""
    from fault_simulator import SCENARIOS, FaultSimulator
    import asyncio as aio

    async with FaultSimulator(verbose=False) as sim:
        # 先清理
        await sim.reset_database()
        
        results = []
        for s in SCENARIOS:
            r = await sim.run_scenario(s, wait_analysis=True)
            results.append({
                "scenario_id": s.id,
                "scenario_name": s.name,
                "fault_detected": r["fault_detected"],
                "fault_id": r["fault_id"],
                "fault_severity": r["fault_severity"],
                "approvals_count": len(r.get("approvals", [])),
                "errors": r.get("errors", []),
            })
            if s.id < len(SCENARIOS):
                await aio.sleep(2)

    detected = sum(1 for r in results if r["fault_detected"])
    return {
        "total_scenarios": len(SCENARIOS),
        "detected": detected,
        "results": results,
    }


@router.post("/simulator/reset")
async def reset_simulation_data():
    """重置所有测试数据"""
    from fault_simulator import FaultSimulator

    async with FaultSimulator(verbose=False) as sim:
        await sim.reset_database()

    return {"message": "测试数据已重置"}


# ==================== SSH远程执行管理API ====================

class SSHConfigUpdate(BaseModel):
    """设备SSH配置更新"""
    ssh_enabled: Optional[bool] = None
    ssh_port: Optional[int] = None
    ssh_username: Optional[str] = None
    ssh_password: Optional[str] = None
    ssh_key_path: Optional[str] = None


@router.put("/devices/{device_id}/ssh")
async def update_device_ssh(device_id: int, config: SSHConfigUpdate, db: Session = Depends(get_db)):
    """更新设备SSH连接配置"""
    device = db.query(Device).filter(Device.id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="设备不存在")

    update_data = config.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(device, key, value)

    device.updated_at = datetime.now()
    db.commit()
    logger.info(f"[API] 设备 {device.name} SSH配置已更新")

    return {
        "message": "SSH配置已更新",
        "device": _device_to_dict(device)
    }


@router.post("/devices/{device_id}/ssh/test")
async def test_device_ssh(device_id: int, db: Session = Depends(get_db)):
    """测试设备SSH连接"""
    device = db.query(Device).filter(Device.id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="设备不存在")
    if not device.ssh_enabled:
        raise HTTPException(status_code=400, detail="设备未启用SSH")

    from ssh_executor import SSHConnectionConfig
    from agent_engine import agent as _agent

    ssh_config = _agent._get_device_ssh_config(device)
    if not ssh_config:
        raise HTTPException(status_code=400, detail="SSH配置不完整")

    result = await ssh_executor.check_connection(ssh_config)
    return {
        "device_id": device_id,
        "device_name": device.name,
        "ssh_test": result
    }


@router.get("/devices/{device_id}/ssh/info")
async def get_device_system_info(device_id: int, db: Session = Depends(get_db)):
    """获取远程设备系统信息"""
    device = db.query(Device).filter(Device.id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="设备不存在")
    if not device.ssh_enabled:
        raise HTTPException(status_code=400, detail="设备未启用SSH")

    from agent_engine import agent as _agent

    ssh_config = _agent._get_device_ssh_config(device)
    if not ssh_config:
        raise HTTPException(status_code=400, detail="SSH配置不完整")

    info = await ssh_executor.get_system_info(ssh_config)
    return {
        "device_id": device_id,
        "device_name": device.name,
        "system_info": info
    }


@router.post("/devices/{device_id}/ssh/execute")
async def execute_command_on_device(device_id: int, command: str, db: Session = Depends(get_db)):
    """在指定设备上执行命令（需管理员权限）"""
    device = db.query(Device).filter(Device.id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="设备不存在")
    if not device.ssh_enabled:
        raise HTTPException(status_code=400, detail="设备未启用SSH")

    # 安全校验
    safe, reason = command_validator.quick_check(command)
    if not safe:
        raise HTTPException(status_code=400, detail=f"命令安全校验失败: {reason}")

    from agent_engine import agent as _agent

    ssh_config = _agent._get_device_ssh_config(device)
    if not ssh_config:
        raise HTTPException(status_code=400, detail="SSH配置不完整")

    result = await ssh_executor.execute(ssh_config, command)
    return {
        "device_id": device_id,
        "device_name": device.name,
        "command": command,
        "success": result.success,
        "exit_code": result.exit_code,
        "stdout": result.stdout[:5000] if result.stdout else "",
        "stderr": result.stderr[:1000] if result.stderr else "",
        "duration_ms": result.duration_ms,
        "host": result.host
    }


@router.get("/faults/{fault_id}/rollback")
async def get_fault_rollback_status(fault_id: int):
    """获取故障的回滚状态"""
    actions = ssh_executor.get_rollback_actions(fault_id)
    return {
        "fault_id": fault_id,
        "has_rollback_stack": fault_id in ssh_executor.rollback_stack,
        "actions_count": len(actions),
        "actions": actions
    }


@router.post("/faults/{fault_id}/rollback/execute")
async def execute_fault_rollback(fault_id: int, db: Session = Depends(get_db)):
    """手动触发故障回滚"""
    fault = db.query(FaultEvent).filter(FaultEvent.id == fault_id).first()
    if not fault:
        raise HTTPException(status_code=404, detail="故障不存在")

    if fault_id not in ssh_executor.rollback_stack:
        raise HTTPException(status_code=400, detail="该故障无回滚记录")

    device = fault.device
    if not device or not device.ssh_enabled:
        raise HTTPException(status_code=400, detail="设备未配置SSH，无法远程回滚")

    from agent_engine import agent as _agent

    ssh_config = _agent._get_device_ssh_config(device)
    if not ssh_config:
        raise HTTPException(status_code=400, detail="SSH配置不完整")

    results = await ssh_executor.rollback(fault_id, ssh_config)
    all_ok = all(r.success for r in results)

    fault.status = "rolled_back" if all_ok else "rollback_failed"
    db.commit()

    return {
        "fault_id": fault_id,
        "success": all_ok,
        "results": [
            {"command": r.command, "success": r.success, "output": r.stdout[:200]}
            for r in results
        ]
    }


# ==================== 辅助函数 ====================

def _device_to_dict(device: Device) -> dict:
    return {
        "id": device.id,
        "name": device.name,
        "device_type": device.device_type,
        "ip_address": device.ip_address,
        "location": device.location,
        "manufacturer": device.manufacturer,
        "model": device.model,
        "metrics_endpoint": device.metrics_endpoint,
        "ssh_port": getattr(device, 'ssh_port', 22),
        "ssh_username": getattr(device, 'ssh_username', None),
        "ssh_enabled": getattr(device, 'ssh_enabled', False),
        "ssh_key_path": getattr(device, 'ssh_key_path', None),
        "tags": device.tags,
        "is_active": device.is_active,
        "created_at": device.created_at.isoformat() if device.created_at else None,
        "updated_at": device.updated_at.isoformat() if device.updated_at else None
    }


def _fault_to_dict(fault: FaultEvent) -> dict:
    return {
        "id": fault.id,
        "device_id": fault.device_id,
        "title": fault.title,
        "description": fault.description,
        "severity": fault.severity,
        "status": fault.status,
        "analysis_result": fault.analysis_result,
        "resolution_summary": fault.resolution_summary,
        "detected_at": fault.detected_at.isoformat() if fault.detected_at else None,
        "resolved_at": fault.resolved_at.isoformat() if fault.resolved_at else None
    }
