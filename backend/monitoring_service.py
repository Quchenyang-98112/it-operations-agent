"""智能运维Agent系统 - 监控服务

负责:
1. 采集Prometheus指标数据
2. 轮询检测设备故障
3. 提交告警事件
"""
import asyncio
import random
from datetime import datetime
from typing import Dict, Any, Optional

import httpx
from loguru import logger

from config import settings
from models import SessionLocal, Device, DeviceMetric, SystemLog
from agent_engine import agent


class MonitoringService:
    """监控服务 - 集成Prometheus + 主动探测"""

    def __init__(self):
        self.prometheus_url = settings.PROMETHEUS_URL
        self.scrape_interval = settings.PROMETHEUS_SCRAPE_INTERVAL
        self.alert_check_interval = settings.ALERT_CHECK_INTERVAL
        self.running = False

    async def start(self):
        """启动监控服务"""
        self.running = True
        logger.info(f"[监控服务] 启动 (指标采集间隔: {self.scrape_interval}s, 告警检查间隔: {self.alert_check_interval}s)")
        
        # 两个并行任务
        await asyncio.gather(
            self._collect_metrics_loop(),
            self._fault_detection_loop()
        )

    async def _collect_metrics_loop(self):
        """指标采集循环"""
        while self.running:
            try:
                await self._collect_all_devices_metrics()
            except Exception as e:
                logger.error(f"[监控服务] 指标采集异常: {e}")
            
            await asyncio.sleep(self.scrape_interval)

    async def _fault_detection_loop(self):
        """故障检测循环"""
        while self.running:
            try:
                await self._check_all_devices()
            except Exception as e:
                logger.error(f"[监控服务] 故障检测异常: {e}")
            
            await asyncio.sleep(self.alert_check_interval)

    async def _collect_all_devices_metrics(self):
        """采集所有活跃设备的指标"""
        db = SessionLocal()
        try:
            devices = db.query(Device).filter(Device.is_active == True).all()
            
            for device in devices:
                try:
                    metrics = await self._scrape_device_metrics(device)
                    if metrics:
                        await self._store_metrics(device.id, metrics, db)
                except Exception as e:
                    logger.warning(f"[监控服务] 设备 {device.name} 指标采集失败: {e}")
            
            db.commit()
            logger.debug(f"[监控服务] 指标采集完成: {len(devices)} 台设备")
        finally:
            db.close()

    async def _scrape_device_metrics(self, device: Device) -> Optional[Dict[str, Any]]:
        """从Prometheus或exporter端点采集指标"""
        
        # 优先尝试从Prometheus查询
        if self.prometheus_url:
            try:
                return await self._query_prometheus(device)
            except Exception:
                pass

        # 从设备exporter端点采集
        if device.metrics_endpoint:
            try:
                return await self._query_exporter(device.metrics_endpoint)
            except Exception:
                pass

        # 回退: 生成模拟指标 (生产环境应移除)
        return self._generate_simulated_metrics(device)

    async def _query_prometheus(self, device: Device) -> Optional[Dict[str, Any]]:
        """从Prometheus查询指标"""
        queries = {
            "cpu_usage_percent": f'100 - (avg(rate(node_cpu_seconds_total{{instance="{device.ip_address}:9100",mode="idle"}}[1m])) * 100)',
            "memory_usage_percent": f'(1 - node_memory_MemAvailable_bytes{{instance="{device.ip_address}:9100"}} / node_memory_MemTotal_bytes{{instance="{device.ip_address}:9100"}}) * 100',
            "disk_usage_percent": f'max(node_filesystem_avail_bytes{{instance="{device.ip_address}:9100",mountpoint="/"}} / node_filesystem_size_bytes{{instance="{device.ip_address}:9100",mountpoint="/"}}) * 100',
            "network_in_errors": f'rate(node_network_receive_errs_total{{instance="{device.ip_address}:9100"}}[5m])',
            "network_out_errors": f'rate(node_network_transmit_errs_total{{instance="{device.ip_address}:9100"}}[5m])',
            "cpu_temperature": f'node_hwmon_temp_celsius{{instance="{device.ip_address}:9100"}}',
        }

        metrics = {}
        async with httpx.AsyncClient(timeout=10) as client:
            for name, query in queries.items():
                try:
                    resp = await client.get(
                        f"{self.prometheus_url}/api/v1/query",
                        params={"query": query}
                    )
                    data = resp.json()
                    if data["status"] == "success" and data["data"]["result"]:
                        metrics[name] = float(data["data"]["result"][0]["value"][1])
                except Exception:
                    continue

        return metrics if metrics else None

    async def _query_exporter(self, endpoint: str) -> Optional[Dict[str, Any]]:
        """从node_exporter等端点采集"""
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(endpoint)
            # 解析Prometheus格式的指标
            metrics = {}
            for line in resp.text.split("\n"):
                if line.startswith("#") or not line.strip():
                    continue
                try:
                    name_val = line.split()
                    if len(name_val) >= 2:
                        name = name_val[0].replace("node_", "").replace("_", " ")
                        val = float(name_val[1])
                        # 简化映射
                        if "cpu" in name.lower() and "seconds" not in name.lower():
                            metrics["cpu_usage_percent"] = val * 100
                        elif "memory" in name.lower():
                            metrics["memory_usage_percent"] = val
                except (ValueError, IndexError):
                    continue
            return metrics if metrics else None

    def _generate_simulated_metrics(self, device: Device) -> Dict[str, Any]:
        """生成模拟指标 (演示用，生产环境应移除)"""
        base_hash = hash(device.ip_address) % 100
        
        return {
            "cpu_usage_percent": round(random.gauss(45, 20) + base_hash * 0.1, 1),
            "memory_usage_percent": round(random.gauss(60, 15) + base_hash * 0.05, 1),
            "disk_usage_percent": round(random.gauss(55, 10), 1),
            "cpu_temperature": round(random.gauss(55, 10), 1),
            "network_in_errors": max(0, round(random.gauss(5, 10))),
            "network_out_errors": max(0, round(random.gauss(3, 8))),
            "ping_loss_percent": max(0, round(random.gauss(1, 3), 1)),
            "uptime_hours": round(random.uniform(0, 720), 1),
            "service_status": {
                f"service_{i}": random.choice(["up", "up", "up", "up", "down"])
                for i in range(3)
            }
        }

    async def _store_metrics(self, device_id: int, metrics: Dict[str, Any], db):
        """存储指标到数据库"""
        now = datetime.now()
        for name, value in metrics.items():
            if isinstance(value, (int, float)):
                metric = DeviceMetric(
                    device_id=device_id,
                    metric_name=name,
                    metric_value=float(value),
                    unit=self._get_metric_unit(name),
                    timestamp=now
                )
                db.add(metric)

    def _get_metric_unit(self, metric_name: str) -> str:
        unit_map = {
            "cpu_usage_percent": "%",
            "memory_usage_percent": "%",
            "disk_usage_percent": "%",
            "cpu_temperature": "°C",
            "network_in_errors": "errors/s",
            "network_out_errors": "errors/s",
            "ping_loss_percent": "%",
            "uptime_hours": "hours"
        }
        return unit_map.get(metric_name, "")

    async def _check_all_devices(self):
        """检查所有设备是否存在故障"""
        db = SessionLocal()
        try:
            devices = db.query(Device).filter(Device.is_active == True).all()
            
            for device in devices:
                # 获取最近指标
                from sqlalchemy import desc
                recent_metrics = db.query(DeviceMetric).filter(
                    DeviceMetric.device_id == device.id,
                    DeviceMetric.timestamp >= datetime.now()
                ).order_by(desc(DeviceMetric.timestamp)).limit(20).all()
                
                if not recent_metrics:
                    continue
                
                # 构建指标字典
                metric_dict = {}
                seen = set()
                for m in recent_metrics:
                    if m.metric_name not in seen:
                        metric_dict[m.metric_name] = m.metric_value
                        seen.add(m.metric_name)
                
                # 故障检测
                fault = await agent.detect_fault(device.id, {"metrics": metric_dict})
                
                if fault:
                    # 记录系统日志
                    log = SystemLog(
                        level="WARNING" if fault.severity == "warning" else "ERROR",
                        module="MonitoringService",
                        message=f"检测到故障: {fault.title}",
                        detail={"fault_id": fault.id, "severity": fault.severity}
                    )
                    db.add(log)
                    db.commit()
                    
                    logger.warning(f"[监控服务] #{fault.id}: {fault.title}")
            
        except Exception as e:
            logger.error(f"[监控服务] 设备检查异常: {e}")
        finally:
            db.close()


# ==================== Prometheus指标导出 ====================

from prometheus_client import Counter, Gauge, Histogram, generate_latest, REGISTRY

# 自定义Prometheus指标
faults_total = Counter(
    'itops_faults_total', 
    '故障总数', 
    ['severity', 'device_type']
)

active_faults = Gauge(
    'itops_active_faults', 
    '当前活跃故障数'
)

pending_approvals = Gauge(
    'itops_pending_approvals', 
    '待审批操作数'
)

device_status = Gauge(
    'itops_device_status', 
    '设备在线状态',
    ['device_name', 'device_type']
)

metric_collection_duration = Histogram(
    'itops_metric_collection_seconds',
    '指标采集耗时',
    buckets=[0.1, 0.5, 1, 2, 5, 10, 30]
)

approval_response_time = Histogram(
    'itops_approval_response_seconds',
    '审批响应时间',
    buckets=[10, 30, 60, 120, 300, 600, 1800]
)


def get_prometheus_metrics():
    """获取所有Prometheus指标"""
    return generate_latest(REGISTRY)
