"""智能运维Agent系统 - 数据模型"""
from datetime import datetime
from enum import Enum
from typing import Optional, List, Dict, Any
from sqlalchemy import (
    Column, Integer, String, Float, DateTime, Text, Boolean, 
    JSON, ForeignKey, Enum as SAEnum, create_engine
)
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, relationship
import os

# 确保data目录存在
os.makedirs("data", exist_ok=True)

DATABASE_URL = "sqlite:///./data/itops.db"
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


# ==================== 枚举定义 ====================

class FaultSeverity(str, Enum):
    """故障严重级别"""
    CRITICAL = "critical"    # 严重
    WARNING = "warning"      # 警告
    INFO = "info"           # 信息


class FaultStatus(str, Enum):
    """故障处理状态"""
    DETECTED = "detected"           # 已检测
    ANALYZING = "analyzing"         # 分析中
    PENDING_APPROVAL = "pending_approval"  # 等待管理员审批
    APPROVED = "approved"           # 已批准,执行中
    REJECTED = "rejected"           # 已拒绝
    RESOLVING = "resolving"         # 处理中
    RESOLVED = "resolved"           # 已解决
    CLOSED = "closed"              # 已关闭
    ROLLINGBACK = "rollingback"    # 回滚中
    ROLLED_BACK = "rolled_back"    # 已回滚
    ROLLBACK_FAILED = "rollback_failed"  # 回滚失败


class ApprovalAction(str, Enum):
    """审批动作"""
    APPROVE = "approve"     # 批准
    REJECT = "reject"       # 拒绝
    MODIFY = "modify"       # 修改方案


class ApprovalStatus(str, Enum):
    """审批状态"""
    PENDING = "pending"     # 待审批
    APPROVED = "approved"   # 已批准
    REJECTED = "rejected"   # 已拒绝
    MODIFIED = "modified"   # 已修改(管理员提供新方案)


class DeviceType(str, Enum):
    """设备类型"""
    SERVER = "server"
    ROUTER = "router"
    SWITCH = "switch"
    FIREWALL = "firewall"
    STORAGE = "storage"
    UPS = "ups"
    COOLING = "cooling"
    OTHER = "other"


# ==================== 数据表模型 ====================

class Device(Base):
    """设备信息表"""
    __tablename__ = "devices"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(255), nullable=False, comment="设备名称")
    device_type = Column(String(50), nullable=False, comment="设备类型")
    ip_address = Column(String(50), nullable=False, comment="IP地址")
    location = Column(String(255), comment="位置(机房/机柜)")
    manufacturer = Column(String(100), comment="制造商")
    model = Column(String(100), comment="型号")
    snmp_community = Column(String(100), comment="SNMP社区字符串")
    metrics_endpoint = Column(String(255), comment="指标采集端点(exporter)")
    # SSH远程执行配置
    ssh_port = Column(Integer, default=22, comment="SSH端口")
    ssh_username = Column(String(100), default="root", comment="SSH用户名")
    ssh_password = Column(String(255), comment="SSH密码(加密存储)")
    ssh_key_path = Column(String(500), comment="SSH私钥路径")
    ssh_enabled = Column(Boolean, default=False, comment="是否启用SSH远程执行")
    tags = Column(JSON, default={}, comment="标签")
    is_active = Column(Boolean, default=True, comment="是否活跃")
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    metrics = relationship("DeviceMetric", back_populates="device")
    faults = relationship("FaultEvent", back_populates="device")


class DeviceMetric(Base):
    """设备指标数据表"""
    __tablename__ = "device_metrics"

    id = Column(Integer, primary_key=True, autoincrement=True)
    device_id = Column(Integer, ForeignKey("devices.id"), nullable=False)
    metric_name = Column(String(100), nullable=False, comment="指标名称")
    metric_value = Column(Float, nullable=False, comment="指标值")
    unit = Column(String(20), comment="单位")
    labels = Column(JSON, default={}, comment="标签")
    timestamp = Column(DateTime, default=datetime.now, index=True)

    device = relationship("Device", back_populates="metrics")


class FaultEvent(Base):
    """故障事件表"""
    __tablename__ = "fault_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    device_id = Column(Integer, ForeignKey("devices.id"), nullable=False)
    title = Column(String(255), nullable=False, comment="故障标题")
    description = Column(Text, comment="故障描述")
    severity = Column(String(20), nullable=False, comment="严重级别")
    status = Column(String(30), default=FaultStatus.DETECTED.value, comment="处理状态")
    detected_at = Column(DateTime, default=datetime.now, comment="检测时间")
    resolved_at = Column(DateTime, comment="解决时间")
    metric_snapshot = Column(JSON, default={}, comment="故障时的指标快照")
    analysis_result = Column(Text, comment="分析结果")
    resolution_summary = Column(Text, comment="解决总结")

    device = relationship("Device", back_populates="faults")
    approvals = relationship("ApprovalRecord", back_populates="fault_event")
    actions = relationship("ActionLog", back_populates="fault_event")


class ApprovalRecord(Base):
    """审批记录表 - 管理员与Agent交互的核心"""
    __tablename__ = "approval_records"

    id = Column(Integer, primary_key=True, autoincrement=True)
    fault_event_id = Column(Integer, ForeignKey("fault_events.id"), nullable=False)
    step_number = Column(Integer, nullable=False, comment="步骤编号")
    agent_proposal = Column(Text, nullable=False, comment="Agent提出的解决方案")
    agent_reasoning = Column(Text, nullable=False, comment="Agent的解决思路/推理过程")
    agent_action = Column(Text, nullable=False, comment="Agent计划执行的具体操作命令")
    risk_level = Column(String(20), default="medium", comment="风险级别")
    expected_impact = Column(Text, comment="预期影响")

    # 管理员反馈
    admin_decision = Column(String(30), nullable=True, comment="管理员决策: approve/reject/modify")
    admin_feedback = Column(Text, nullable=True, comment="管理员反馈/修改意见")
    admin_reasoning = Column(Text, nullable=True, comment="管理员提出的替代思路")
    admin_action = Column(Text, nullable=True, comment="管理员指定的操作")

    status = Column(String(30), default=ApprovalStatus.PENDING.value)
    created_at = Column(DateTime, default=datetime.now)
    responded_at = Column(DateTime, comment="管理员响应时间")

    fault_event = relationship("FaultEvent", back_populates="approvals")


class ActionLog(Base):
    """操作日志表"""
    __tablename__ = "action_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    fault_event_id = Column(Integer, ForeignKey("fault_events.id"), nullable=False)
    approval_id = Column(Integer, ForeignKey("approval_records.id"), nullable=True)
    action_type = Column(String(50), nullable=False, comment="操作类型")
    action_command = Column(Text, comment="执行命令")
    action_result = Column(Text, comment="执行结果")
    success = Column(Boolean, default=False)
    executed_at = Column(DateTime, default=datetime.now)

    fault_event = relationship("FaultEvent", back_populates="actions")


class Report(Base):
    """报告表"""
    __tablename__ = "reports"

    id = Column(Integer, primary_key=True, autoincrement=True)
    report_type = Column(String(30), nullable=False, comment="日报/周报/月报/故障报告")
    title = Column(String(255), nullable=False)
    content = Column(Text, comment="报告内容(Markdown)")
    file_path = Column(String(500), comment="导出文件路径")
    period_start = Column(DateTime, comment="统计周期开始")
    period_end = Column(DateTime, comment="统计周期结束")
    generated_at = Column(DateTime, default=datetime.now)


class SystemLog(Base):
    """系统日志表"""
    __tablename__ = "system_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    level = Column(String(20), default="INFO")
    module = Column(String(100), comment="模块名")
    message = Column(Text, nullable=False)
    detail = Column(JSON, default={})
    created_at = Column(DateTime, default=datetime.now, index=True)


# ==================== 工具函数 ====================

def init_db():
    """初始化数据库，创建所有表"""
    Base.metadata.create_all(bind=engine)


def get_db():
    """获取数据库会话"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
