"""智能运维Agent系统 - 报告服务

负责:
1. 自动生成日报/周报/月报
2. 故障分析报告
3. 统计图表生成
"""
import asyncio
import os
from datetime import datetime, timedelta
from typing import Dict, Any, List
from jinja2 import Template

from sqlalchemy import func, desc, and_
from loguru import logger

from config import settings
from models import SessionLocal, Device, FaultEvent, DeviceMetric, Report, SystemLog
from llm_client import llm_client


# ==================== 报告模板 ====================

DAILY_REPORT_TEMPLATE = """
# 📊 运维日报
**日期**: {{ date }}
**生成时间**: {{ generated_at }}

---

## 📋 概览
| 指标 | 数值 |
|------|------|
| 在线设备数 | {{ stats.active_devices }}/{{ stats.total_devices }} |
| 今日新增故障 | {{ stats.today_faults }} |
| 已处理故障 | {{ stats.resolved_faults }} |
| 待审批操作 | {{ stats.pending_approvals }} |

---

## 🔴 活跃故障
{% if active_faults %}
| ID | 设备 | 故障标题 | 严重级别 | 状态 | 检测时间 |
|----|------|----------|----------|------|----------|
{% for f in active_faults %}
| {{ f.id }} | {{ f.device_name }} | {{ f.title }} | {{ f.severity }} | {{ f.status }} | {{ f.detected_at }} |
{% endfor %}
{% else %}
> ✅ 当前无活跃故障
{% endif %}

---

## 📈 设备性能概况

### CPU使用率 TOP 5
{% if cpu_top5 %}
| 设备 | CPU使用率 | 内存使用率 |
|------|-----------|------------|
{% for d in cpu_top5 %}
| {{ d.name }} | {{ d.cpu }}% | {{ d.mem }}% |
{% endfor %}
{% else %}
暂无数据
{% endif %}

---

## 📝 今日操作日志
{% if actions %}
| 时间 | 类型 | 详情 | 结果 |
|------|------|------|------|
{% for a in actions %}
| {{ a.time }} | {{ a.type }} | {{ a.detail }} | {{ a.result }} |
{% endfor %}
{% else %}
暂无操作记录
{% endif %}

---

## 🤖 AI洞察
{{ ai_insights }}

---

*报告由智能运维Agent自动生成*
"""

WEEKLY_REPORT_TEMPLATE = """
# 📊 运维周报
**周期**: {{ period_start }} ~ {{ period_end }}
**生成时间**: {{ generated_at }}

---

## 📋 周度概览
| 指标 | 本周 | 上周 | 变化 |
|------|------|------|------|
| 故障总数 | {{ stats.total_faults }} | {{ stats.last_week_faults }} | {{ stats.fault_trend }} |
| 严重故障 | {{ stats.critical_faults }} | {{ stats.last_critical }} | {{ stats.critical_trend }} |
| 平均处理时间 | {{ stats.avg_resolution_time }} | {{ stats.last_avg_time }} | {{ stats.time_trend }} |
| 解决率 | {{ stats.resolution_rate }}% | {{ stats.last_resolution_rate }}% | {{ stats.rate_trend }}% |

---

## 🔴 本周重点故障
{% for f in critical_faults %}
### {{ loop.index }}. {{ f.title }}
- **设备**: {{ f.device_name }}
- **检测时间**: {{ f.detected_at }}
- **处理耗时**: {{ f.resolution_time }}
- **处理方案**: {{ f.resolution_summary or "待处理" }}
- **状态**: {{ f.status }}

{% endfor %}

---

## 📈 趋势分析

### 每日故障趋势
| 日期 | 故障数 | 已解决 | 解决率 |
|------|--------|--------|--------|
{% for d in daily_trend %}
| {{ d.date }} | {{ d.total }} | {{ d.resolved }} | {{ d.rate }}% |
{% endfor %}

### 故障类型分布
{% for t in fault_type_dist %}
- {{ t.type }}: {{ t.count }}次 ({{ t.percent }}%)
{% endfor %}

---

## 💡 改善建议
{% for sug in suggestions %}
{{ loop.index }}. **{{ sug.title }}**: {{ sug.detail }}
{% endfor %}

## 🤖 AI洞察
{{ ai_insights }}

---

## 📎 附件
- 详细故障清单: 见故障报告
- 设备性能报表: 见Grafana面板
"""


class ReportService:
    """报告服务"""

    def __init__(self):
        self.output_dir = settings.REPORT_OUTPUT_DIR
        os.makedirs(self.output_dir, exist_ok=True)
        self.generation_interval = 3600  # 1小时检查一次

    async def start(self):
        """启动定时报告生成"""
        logger.info(f"[报告服务] 启动 (输出目录: {self.output_dir})")
        
        while True:
            try:
                await self._auto_generate_reports()
            except Exception as e:
                logger.error(f"[报告服务] 自动生成异常: {e}")
            
            await asyncio.sleep(self.generation_interval)

    async def _auto_generate_reports(self):
        """自动检查并生成报告"""
        db = SessionLocal()
        try:
            now = datetime.now()
            
            # 每天凌晨生成日报
            today_report = db.query(Report).filter(
                Report.report_type == "daily",
                Report.generated_at >= now.replace(hour=0, minute=0, second=0, microsecond=0)
            ).first()
            
            if not today_report and now.hour >= 0:
                logger.info("[报告服务] 自动生成日报")
                await self.generate_daily_report(db)

            # 每周一生成周报
            if now.weekday() == 0:
                week_report = db.query(Report).filter(
                    Report.report_type == "weekly",
                    Report.generated_at >= now.replace(hour=0, minute=0, second=0, microsecond=0)
                ).first()
                
                if not week_report:
                    logger.info("[报告服务] 自动生成周报")
                    await self.generate_weekly_report(db)
                    
        finally:
            db.close()

    async def generate_daily_report(self, db) -> Dict[str, Any]:
        """生成日报"""
        now = datetime.now()
        today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        
        # 统计数据
        total_devices = db.query(func.count(Device.id)).scalar()
        active_devices = db.query(func.count(Device.id)).filter(Device.is_active == True).scalar()
        today_faults = db.query(func.count(FaultEvent.id)).filter(
            FaultEvent.detected_at >= today_start
        ).scalar()
        resolved_faults = db.query(func.count(FaultEvent.id)).filter(
            FaultEvent.resolved_at >= today_start
        ).scalar()
        pending_approvals = db.query(func.count(FaultEvent.id)).filter(
            FaultEvent.status == "pending_approval"
        ).scalar()
        
        # 活跃故障
        active_faults_list = db.query(FaultEvent).filter(
            FaultEvent.status.in_(["detected", "analyzing", "pending_approval", "resolving"])
        ).order_by(desc(FaultEvent.detected_at)).all()
        
        active_faults_data = []
        for f in active_faults_list:
            active_faults_data.append({
                "id": f.id,
                "device_name": f.device.name if f.device else "Unknown",
                "title": f.title,
                "severity": f.severity,
                "status": f.status,
                "detected_at": f.detected_at.strftime("%H:%M") if f.detected_at else ""
            })
        
        # 渲染报告
        template = Template(DAILY_REPORT_TEMPLATE)
        
        # LLM生成AI洞察
        ai_insights = "> 正在生成智能分析..."
        try:
            if llm_client.enabled:
                stats_for_llm = {
                    "total_devices": total_devices,
                    "active_devices": active_devices,
                    "today_faults": today_faults,
                    "resolved_faults": resolved_faults,
                    "pending_approvals": pending_approvals,
                }
                fault_summary = [{"title": f.title, "severity": f.severity, "status": f.status} for f in active_faults_list]
                ai_insights = await llm_client.generate_report_insights("daily", stats_for_llm, fault_summary)
                ai_insights = ai_insights.replace("\n", "\n> ")
        except Exception as e:
            logger.warning(f"[报告服务] AI洞察生成失败: {e}")
            ai_insights = "> AI洞察暂不可用，请稍后查看"
        
        content = template.render(
            date=now.strftime("%Y-%m-%d"),
            generated_at=now.strftime("%Y-%m-%d %H:%M:%S"),
            stats={
                "total_devices": total_devices,
                "active_devices": active_devices,
                "today_faults": today_faults,
                "resolved_faults": resolved_faults,
                "pending_approvals": pending_approvals
            },
            active_faults=active_faults_data,
            cpu_top5=[],
            actions=[],
            ai_insights=ai_insights
        )
        
        # 保存报告
        report = Report(
            report_type="daily",
            title=f"运维日报 - {now.strftime('%Y-%m-%d')}",
            content=content,
            period_start=today_start,
            period_end=now,
            generated_at=now
        )
        db.add(report)
        db.commit()
        db.refresh(report)
        
        return {
            "report_id": report.id,
            "report_type": "daily",
            "title": report.title,
            "content": content
        }

    async def generate_weekly_report(self, db) -> Dict[str, Any]:
        """生成周报"""
        now = datetime.now()
        week_start = now - timedelta(days=now.weekday())
        week_start = week_start.replace(hour=0, minute=0, second=0, microsecond=0)
        last_week_start = week_start - timedelta(days=7)

        # 本周故障
        week_faults = db.query(FaultEvent).filter(
            FaultEvent.detected_at >= week_start
        ).all()
        
        total_faults = len(week_faults)
        critical_faults = [f for f in week_faults if f.severity == "critical"]
        resolved = [f for f in week_faults if f.status == "resolved"]
        
        # 上周故障
        last_week_faults = db.query(func.count(FaultEvent.id)).filter(
            and_(
                FaultEvent.detected_at >= last_week_start,
                FaultEvent.detected_at < week_start
            )
        ).scalar()
        
        # 平均处理时间
        resolution_times = []
        for f in week_faults:
            if f.resolved_at and f.detected_at:
                delta = (f.resolved_at - f.detected_at).total_seconds() / 60
                resolution_times.append(delta)
        avg_time = sum(resolution_times) / len(resolution_times) if resolution_times else 0
        
        # 每日趋势
        daily_trend = []
        for i in range(7):
            day = week_start + timedelta(days=i)
            day_end = day + timedelta(days=1)
            day_faults = db.query(func.count(FaultEvent.id)).filter(
                and_(
                    FaultEvent.detected_at >= day,
                    FaultEvent.detected_at < day_end
                )
            ).scalar()
            day_resolved = db.query(func.count(FaultEvent.id)).filter(
                and_(
                    FaultEvent.resolved_at >= day,
                    FaultEvent.resolved_at < day_end
                )
            ).scalar()
            daily_trend.append({
                "date": day.strftime("%m/%d"),
                "total": day_faults,
                "resolved": day_resolved,
                "rate": round(day_resolved / day_faults * 100, 1) if day_faults else 100
            })
        
        # 故障类型分布
        from collections import Counter
        causes = [f.analysis_result for f in week_faults if f.analysis_result]
        cause_counter = Counter([c[:30] for c in causes])
        fault_type_dist = [
            {"type": t, "count": c, "percent": round(c / total_faults * 100, 1)}
            for t, c in cause_counter.most_common(5)
        ] if total_faults > 0 else []
        
        # 改善建议
        suggestions = self._generate_suggestions(week_faults, avg_time)
        
        critical_faults_data = [
            {
                "title": f.title,
                "device_name": f.device.name if f.device else "Unknown",
                "detected_at": f.detected_at.strftime("%Y-%m-%d %H:%M") if f.detected_at else "",
                "resolution_time": f"{round((f.resolved_at - f.detected_at).total_seconds()/60, 1)}分钟" if f.resolved_at and f.detected_at else "未解决",
                "resolution_summary": f.resolution_summary,
                "status": f.status
            }
            for f in critical_faults
        ]
        
        template = Template(WEEKLY_REPORT_TEMPLATE)
        
        # LLM生成AI洞察
        ai_insights = "> 正在生成智能分析..."
        try:
            if llm_client.enabled:
                stats_for_llm = {
                    "total_faults": total_faults,
                    "critical_faults": len(critical_faults),
                    "resolution_rate": f"{round(len(resolved) / total_faults * 100, 1) if total_faults else 100}%",
                    "avg_resolution_time": f"{avg_time:.1f}分钟",
                }
                fault_summary = [
                    {"title": f.title, "severity": f.severity, "status": f.status}
                    for f in week_faults
                ]
                ai_insights = await llm_client.generate_report_insights("weekly", stats_for_llm, fault_summary)
                ai_insights = ai_insights.replace("\n", "\n> ")
        except Exception as e:
            logger.warning(f"[报告服务] AI洞察生成失败: {e}")
            ai_insights = "> AI洞察暂不可用，请稍后查看"
        
        content = template.render(
            period_start=week_start.strftime("%Y-%m-%d"),
            period_end=now.strftime("%Y-%m-%d"),
            generated_at=now.strftime("%Y-%m-%d %H:%M:%S"),
            stats={
                "total_faults": total_faults,
                "last_week_faults": last_week_faults,
                "critical_faults": len(critical_faults),
                "last_critical": 0,
                "fault_trend": _trend_arrow(total_faults, last_week_faults) if last_week_faults else "N/A",
                "critical_trend": "-",
                "avg_resolution_time": f"{avg_time:.1f}分钟",
                "last_avg_time": "N/A",
                "time_trend": "-",
                "resolution_rate": round(len(resolved) / total_faults * 100, 1) if total_faults else 100,
                "last_resolution_rate": 100,
                "rate_trend": 0
            },
            critical_faults=critical_faults_data,
            daily_trend=daily_trend,
            fault_type_dist=fault_type_dist,
            suggestions=suggestions,
            ai_insights=ai_insights
        )
        
        report = Report(
            report_type="weekly",
            title=f"运维周报 - {week_start.strftime('%Y-%m-%d')} ~ {now.strftime('%Y-%m-%d')}",
            content=content,
            period_start=week_start,
            period_end=now,
            generated_at=now
        )
        db.add(report)
        db.commit()
        db.refresh(report)
        
        return {
            "report_id": report.id,
            "report_type": "weekly",
            "title": report.title,
            "content": content
        }

    async def generate_monthly_report(self, db) -> Dict[str, Any]:
        """生成月报"""
        # 简化实现，格式与周报类似但统计整月
        now = datetime.now()
        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        
        content = f"""# 运维月报 - {now.strftime('%Y年%m月')}
        
生成时间: {now.strftime('%Y-%m-%d %H:%M:%S')}

> 月度详细报告正在生成中，请稍后查看。
"""
        
        report = Report(
            report_type="monthly",
            title=f"运维月报 - {now.strftime('%Y年%m月')}",
            content=content,
            period_start=month_start,
            period_end=now,
            generated_at=now
        )
        db.add(report)
        db.commit()
        db.refresh(report)
        
        return {"report_id": report.id, "report_type": "monthly", "title": report.title}

    async def generate_fault_report(self, db) -> Dict[str, Any]:
        """生成故障专项报告"""
        now = datetime.now()
        week_ago = now - timedelta(days=7)
        
        faults = db.query(FaultEvent).filter(
            FaultEvent.detected_at >= week_ago
        ).order_by(desc(FaultEvent.detected_at)).all()
        
        fault_entries = []
        for f in faults:
            from models import ActionLog
            actions = db.query(ActionLog).filter(
                ActionLog.fault_event_id == f.id
            ).all()
            
            fault_entries.append({
                "id": f.id,
                "device": f.device.name if f.device else "Unknown",
                "title": f.title,
                "severity": f.severity,
                "status": f.status,
                "detected": f.detected_at.strftime("%m/%d %H:%M") if f.detected_at else "",
                "resolved": f.resolved_at.strftime("%m/%d %H:%M") if f.resolved_at else "未解决",
                "actions": len(actions),
                "resolution": f.resolution_summary or "N/A"
            })
        
        content = f"""# 故障分析报告
**周期**: {week_ago.strftime('%Y-%m-%d')} ~ {now.strftime('%Y-%m-%d')}

## 故障清单
| ID | 设备 | 标题 | 级别 | 状态 | 检测 | 解决 | 操作数 | 方案 |
|----|------|------|------|------|------|------|--------|------|
"""
        for e in fault_entries:
            content += f"| {e['id']} | {e['device']} | {e['title'][:30]} | {e['severity']} | {e['status']} | {e['detected']} | {e['resolved']} | {e['actions']} | {e['resolution'][:20]} |\n"
        
        report = Report(
            report_type="fault",
            title=f"故障分析报告 - {week_ago.strftime('%Y-%m-%d')} ~ {now.strftime('%Y-%m-%d')}",
            content=content,
            period_start=week_ago,
            period_end=now,
            generated_at=now
        )
        db.add(report)
        db.commit()
        db.refresh(report)
        
        return {"report_id": report.id, "report_type": "fault", "title": report.title}

    def _generate_suggestions(self, faults: List, avg_resolution_time: float) -> List[Dict]:
        """基于故障数据生成改善建议"""
        suggestions = []
        
        if avg_resolution_time > 120:
            suggestions.append({
                "title": "优化故障响应流程",
                "detail": f"平均处理时间 {avg_resolution_time:.0f} 分钟偏长，建议设置自动化工单流程减少审批等待"
            })
        
        cpu_faults = [f for f in faults if "CPU" in (f.title or "")]
        if len(cpu_faults) > 2:
            suggestions.append({
                "title": "关注CPU资源规划",
                "detail": f"本周有 {len(cpu_faults)} 起CPU相关故障，建议评估扩容需求"
            })
        
        mem_faults = [f for f in faults if "内存" in (f.title or "")]
        if mem_faults:
            suggestions.append({
                "title": "排查内存泄漏",
                "detail": "检测到内存相关故障，建议对各服务进行内存泄漏检测"
            })
        
        if not suggestions:
            suggestions.append({
                "title": "系统运行良好",
                "detail": "本周系统整体运行稳定，继续保持现有运维策略"
            })
        
        return suggestions


def _trend_arrow(current, previous) -> str:
    """趋势指示"""
    if previous == 0:
        return "↑ N/A"
    change = (current - previous) / previous * 100
    if change > 10:
        return f"↑ +{change:.0f}%"
    elif change < -10:
        return f"↓ {change:.0f}%"
    return f"→ {change:+.0f}%"
