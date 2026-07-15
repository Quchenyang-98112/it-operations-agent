"""故障场景模拟器 — 无需接入真实服务器即可测试Agent故障处理能力
================================================================
涵盖机房中10+种典型故障场景，每个场景都包含：
  - 真实可感的指标异常数据
  - 清晰的业务背景描述
  - 预期的故障类型

用法:
  python fault_simulator.py                    # 交互式菜单
  python fault_simulator.py --all               # 一键运行全部场景
  python fault_simulator.py --scenario 1        # 运行指定场景
  python fault_simulator.py --interactive       # 逐步测试(含审批交互)
"""
import httpx
import json
import asyncio
import sys
import io
import time
from datetime import datetime
from typing import Dict, Any, List, Optional
from dataclasses import dataclass, field

# Windows兼容: 强制UTF-8输出
if sys.platform == 'win32':
    try:
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
    except Exception:
        pass

API_BASE = "http://localhost:8000/api/v1"

# ==================== 场景定义 ====================

@dataclass
class FaultScenario:
    """单个故障场景"""
    id: int
    name: str                    # 场景名称
    category: str                # 分类: cpu/memory/disk/network/service/cascade/temperature/power
    device_id: int               # 目标设备ID
    description: str             # 场景描述（背景故事）
    metrics: Dict[str, Any]      # 要发送的指标
    expected: str                # 预期Agent会识别到什么
    difficulty: str = "medium"   # easy/medium/hard


# ========== 全部10个故障场景 ==========

SCENARIOS: List[FaultScenario] = [
    # ──── CPU故障类 ────
    FaultScenario(
        id=1, name="【场景1】Web服务器CPU飙满",
        category="cpu", device_id=1,
        description="""
背景: 核心Web服务器-01 (192.168.1.101) 正在处理突发流量峰值。
14:35开始，CPU使用率从60%飙升至98.7%，同时Nginx Worker进程数激增，
服务器响应延迟从50ms上升到3200ms。
运维收到大量"首页加载缓慢"的用户投诉。""",
        metrics={
            "cpu_usage_percent": 98.7,
            "memory_usage_percent": 64.2,
            "disk_usage_percent": 42.1,
            "cpu_temperature": 82.3,
            "network_in_bytes": 9.8e8,
            "network_out_bytes": 3.2e8,
            "load_avg_1min": 16.5,
            "load_avg_5min": 12.3,
            "service_status": {"nginx": "degraded", "app": "slow"},
        },
        expected="[CRITICAL] CPU过载 → 需排查进程 + 限流/扩容",
        difficulty="medium"
    ),
    FaultScenario(
        id=2, name="【场景2】数据库主节点CPU持续高负载",
        category="cpu", device_id=3,
        description="""
背景: 数据库主节点 (192.168.1.103) CPU已维持95%+超过30分钟。
慢查询日志显示有未加索引的批量查询在反复执行，导致MySQL进程占满CPU。
从库复制延迟已增加到15秒。若不处理，可能导致主从数据不一致。""",
        metrics={
            "cpu_usage_percent": 96.8,
            "memory_usage_percent": 78.5,
            "disk_usage_percent": 66.3,
            "cpu_temperature": 79.1,
            "mysql_connections": 452,
            "mysql_slow_queries": 127,
            "mysql_replication_lag_seconds": 15.3,
            "disk_io_wait_percent": 23.5,
            "load_avg_1min": 22.1,
            "service_status": {"mysql": "overloaded", "replication": "lagging"},
        },
        expected="[CRITICAL] 数据库CPU过载 + 复制延迟 → 需杀掉慢查询 + 优化索引",
        difficulty="hard"
    ),

    # ──── 内存故障类 ────
    FaultScenario(
        id=3, name="【场景3】核心Web服务器内存泄漏",
        category="memory", device_id=2,
        description="""
背景: 核心Web服务器-02 (192.168.1.102) 部署了新版本的应用后，
内存使用率从正常的45%持续上升到92.3%。监控显示JVM堆内存已接近上限，
Full GC频繁触发但无法回收。同时Swap使用率已达78%，
服务器响应明显变慢，预计30分钟内会触发OOM Killer。""",
        metrics={
            "cpu_usage_percent": 45.3,
            "memory_usage_percent": 92.3,
            "disk_usage_percent": 38.7,
            "swap_usage_percent": 78.1,
            "jvm_heap_used_percent": 96.5,
            "gc_pause_time_ms": 850,
            "oom_score": 892,
            "service_status": {"nginx": "up", "app": "degraded", "java": "leaking"},
        },
        expected="[CRITICAL] JVM内存泄漏 + Swap告急 → 需dump分析 + 重启应用",
        difficulty="medium"
    ),
    FaultScenario(
        id=4, name="【场景4】数据库从节点内存不足",
        category="memory", device_id=4,
        description="""
背景: 数据库从节点 (192.168.1.104) 内存使用率达到91%，
innodb_buffer_pool已占用80%内存，剩余内存不足以应对新查询。
操作系统开始使用Swap，导致查询响应时间从3ms增加到450ms。
该从库负责支撑报表系统和BI查询，业务影响正在扩大。""",
        metrics={
            "cpu_usage_percent": 58.2,
            "memory_usage_percent": 91.0,
            "disk_usage_percent": 47.5,
            "swap_usage_percent": 42.3,
            "innodb_buffer_pool_hit_ratio": 0.72,
            "mysql_query_time_ms": 450,
            "disk_io_wait_percent": 34.1,
            "service_status": {"mysql": "degraded", "replication": "normal"},
        },
        expected="[CRITICAL/WARNING] 内存不足导致buffer pool命中率下降 → 需扩容内存或优化查询",
        difficulty="medium"
    ),

    # ──── 磁盘故障类 ────
    FaultScenario(
        id=5, name="【场景5】NAS存储磁盘空间告急",
        category="disk", device_id=8,
        description="""
背景: NAS存储-01 (192.168.1.200) 磁盘使用率已达96.3%，仅剩不到200GB空间。
该NAS为整个A机房提供共享存储，包括虚拟机镜像、数据库备份、日志归档。
近3天日志量激增（因Web服务器CPU故障产生的调试日志），
备份任务因空间不足已连续失败2天。如果不紧急清理，核心业务将受影响。""",
        metrics={
            "cpu_usage_percent": 22.1,
            "memory_usage_percent": 35.6,
            "disk_usage_percent": 96.3,
            "disk_free_gb": 185,
            "disk_total_gb": 5000,
            "disk_write_iops": 1280,
            "disk_read_iops": 450,
            "inode_usage_percent": 84.2,
            "service_status": {"nfs": "degraded", "smb": "degraded"},
        },
        expected="[CRITICAL] 磁盘空间即将耗尽 → 需清理日志 + 扩容",
        difficulty="hard"
    ),
    FaultScenario(
        id=6, name="【场景6】Web服务器日志盘IO打满",
        category="disk", device_id=1,
        description="""
背景: 核心Web服务器-01 的日志分区IO使用率达到100%，
大量应用日志在短时间内写入，磁盘IO队列深度超过200，
应用写日志操作被阻塞，导致请求处理线程池积压。
access.log已增长到80GB，logrotate未正常工作。""",
        metrics={
            "cpu_usage_percent": 72.4,
            "memory_usage_percent": 55.8,
            "disk_usage_percent": 88.9,
            "disk_io_utilization": 99.7,
            "disk_write_iops": 8500,
            "disk_queue_depth": 215,
            "disk_write_latency_ms": 45,
            "service_status": {"nginx": "degraded", "app": "blocked"},
        },
        expected="[CRITICAL] 磁盘IO过载 + 日志积压 → 需修复logrotate + 清理日志",
        difficulty="hard"
    ),

    # ──── 网络故障类 ────
    FaultScenario(
        id=7, name="【场景7】核心交换机端口故障",
        category="network", device_id=5,
        description="""
背景: 核心交换机-01 (192.168.1.1) 的Gi1/0/24上行端口出现大量错误包，
端口CRC错误计数从0飙升到35万/分钟。该端口连接出口路由器，
影响整个A机房到外网的通信。部分用户报告"系统间歇性无法访问"。
可能原因：光纤模块老化、光缆弯折、或端口协商问题。""",
        metrics={
            "cpu_usage_percent": 48.5,
            "memory_usage_percent": 61.3,
            "port_errors_per_min": 350000,
            "port_crc_errors": 1200000,
            "port_discards": 85000,
            "bandwidth_utilization_percent": 92.5,
            "packet_loss_percent": 8.3,
            "service_status": {"uplink": "degraded", "vlan_routing": "normal"},
        },
        expected="[CRITICAL] 网络端口错误 → 需检查光纤模块 + 切换备用端口",
        difficulty="hard"
    ),
    FaultScenario(
        id=8, name="【场景8】出口路由器带宽耗尽",
        category="network", device_id=6,
        description="""
背景: 出口路由器-01 (10.0.0.1) 的外网带宽使用率达到99.6%，
某台内部服务器疑似被DDoS攻击当作肉鸡，持续向外发送大量UDP包。
NAT表项已接近上限（65535/65536），新连接无法建立。
外部用户访问公司网站全部超时。""",
        metrics={
            "cpu_usage_percent": 88.2,
            "memory_usage_percent": 73.5,
            "bandwidth_utilization_percent": 99.6,
            "nat_connections": 65535,
            "nat_max": 65536,
            "udp_pps": 420000,
            "tcp_pps": 18000,
            "packet_loss_percent": 35.7,
            "service_status": {"routing": "degraded", "nat": "exhausted", "firewall": "normal"},
        },
        expected="[CRITICAL] NAT表耗尽 + 带宽打满 → 需封禁异常IP + 启用限流",
        difficulty="hard"
    ),

    # ──── 服务故障类 ────
    FaultScenario(
        id=9, name="【场景9】数据库主从复制中断",
        category="service", device_id=3,
        description="""
背景: 数据库主节点 (192.168.1.103) 与从节点之间的复制链路中断。
主节点MySQL正常运行但binlog无法同步到从库。
从库已停止更新超过5分钟，数据不一致风险正在累积。
同时主库CPU和磁盘IO也异常偏高（可能有异常写入）。""",
        metrics={
            "cpu_usage_percent": 91.4,
            "memory_usage_percent": 76.2,
            "disk_usage_percent": 71.5,
            "mysql_connections": 380,
            "mysql_replication_lag_seconds": 320,
            "mysql_binlog_size_gb": 12.5,
            "disk_io_utilization": 88.3,
            "service_status": {"mysql": "up", "replication": "broken"},
        },
        expected="[CRITICAL] 复制中断 + CPU高 → 需检查网络/修复复制 + 排查异常写入",
        difficulty="hard"
    ),

    # ──── 级联故障场景 ────
    FaultScenario(
        id=10, name="【场景10】空调故障导致机房过热",
        category="temperature", device_id=10,
        description="""
背景: 精密空调-01 (192.168.1.249) 的制冷压缩机故障，回风温度已升至34°C。
A机房内所有服务器的CPU温度普遍偏高（75~85°C），
核心交换机的温度告警灯已亮。如果不紧急修复，服务器将自动触发过热保护关机。
同时UPS负载也异常升高（空调风扇全速运转）。""",
        metrics={
            "cpu_usage_percent": 35.2,
            "memory_usage_percent": 42.8,
            "return_air_temp": 34.5,
            "supply_air_temp": 28.1,
            "humidity_percent": 62.3,
            "compressor_status": "failed",
            "fan_speed_percent": 100,
            "power_consumption_watts": 12800,
            "service_status": {"cooling": "failed", "compressor": "error"},
        },
        expected="[CRITICAL] 空调压缩机故障 → 需立即切换备用空调 + 通知机房管理人员",
        difficulty="easy"
    ),
    FaultScenario(
        id=11, name="【场景11】Web服务器Redis宕机+连接池耗尽",
        category="service", device_id=1,
        description="""
背景: 核心Web服务器-01 上运行的Redis实例突然宕机（进程退出），
Web应用的Session全部丢失，所有用户被迫重新登录。
同时Nginx到后端的连接池因超时等待全部耗尽（1024/1024），
新的HTTP请求直接返回502 Bad Gateway。
运维团队收到大量P0级告警。""",
        metrics={
            "cpu_usage_percent": 78.9,
            "memory_usage_percent": 71.4,
            "disk_usage_percent": 45.2,
            "nginx_connections": 1024,
            "nginx_conn_max": 1024,
            "http_502_count": 3400,
            "redis_memory_bytes": 0,
            "redis_connected_clients": 0,
            "service_status": {"nginx": "overloaded", "redis": "down", "app": "degraded"},
        },
        expected="[CRITICAL] Redis宕机 + 连接池耗尽 → 需重启Redis + 恢复Session + 扩容连接池",
        difficulty="hard"
    ),
    FaultScenario(
        id=12, name="【场景12】防火墙规则异常拦截正常流量",
        category="network", device_id=7,
        description="""
背景: 防火墙-01 (192.168.1.254) 在某安全规则更新后，误将数据库主从同步端口(3306)拦截。
导致主从复制中断的同时，部分内部监控系统的API调用也被误拦。
安全团队紧急排查发现是新规则的正则匹配过于宽泛，
影响了正常业务流量。大量DROP日志正在产生。""",
        metrics={
            "cpu_usage_percent": 65.2,
            "memory_usage_percent": 55.8,
            "connections_active": 28500,
            "packets_dropped_per_min": 128000,
            "rules_hit_count": 5800000,
            "throughput_mbps": 3200,
            "service_status": {"firewall": "active", "blocking_rules": "over-match"},
        },
        expected="[CRITICAL/WARNING] 防火墙规则误拦 → 需回滚规则 + 审计安全策略",
        difficulty="medium"
    ),
]

# 关联场景的设备名映射
DEVICE_NAMES = {
    1: "核心Web服务器-01", 2: "核心Web服务器-02",
    3: "数据库主节点", 4: "数据库从节点",
    5: "核心交换机-01", 6: "出口路由器-01",
    7: "防火墙-01", 8: "NAS存储-01",
    9: "UPS电源-01", 10: "精密空调-01",
}


# ==================== 模拟器核心 ====================

class FaultSimulator:
    def __init__(self, verbose: bool = True):
        self.client = None
        self.verbose = verbose
        self.results: List[Dict] = []

    def _log(self, *args, **kwargs):
        """条件打印，静默模式跳过"""
        if self.verbose:
            self._log(*args, **kwargs)

    async def __aenter__(self):
        self.client = httpx.AsyncClient(timeout=120)
        return self

    async def __aexit__(self, *args):
        if self.client:
            await self.client.aclose()

    # ──── 基础操作 ────

    async def check_server(self) -> bool:
        """检查后端服务是否在线"""
        try:
            r = await self.client.get(f"{API_BASE}/dashboard/stats")
            return r.status_code == 200
        except Exception:
            return False

    async def reset_database(self):
        """重置数据库（清空历史故障数据用于全新测试）"""
        try:
            # 获取所有故障ID并删除
            r = await self.client.get(f"{API_BASE}/faults?limit=200")
            faults = r.json().get("faults", [])
            for f in faults:
                try:
                    await self.client.delete(f"{API_BASE}/faults/{f['id']}")
                except Exception:
                    pass
            self._log(f"  ✓ 已清理 {len(faults)} 条历史故障记录")
        except Exception as e:
            self._log(f"  ⚠ 清理故障记录时出错: {e}")

    async def get_devices(self) -> List[Dict]:
        """获取所有设备"""
        r = await self.client.get(f"{API_BASE}/devices")
        return r.json().get("devices", [])

    # ──── 场景执行 ────

    async def run_scenario(self, scenario: FaultScenario, wait_analysis: bool = True) -> Dict:
        """执行单个故障场景"""
        result = {
            "scenario_id": scenario.id,
            "scenario_name": scenario.name,
            "device_id": scenario.device_id,
            "category": scenario.category,
            "difficulty": scenario.difficulty,
            "success": False,
            "fault_detected": False,
            "fault_id": None,
            "fault_title": None,
            "fault_severity": None,
            "analysis_raw": None,
            "approvals": [],
            "errors": [],
            "timing": {},
        }

        self._log(f"\n{'='*65}")
        self._log(f"  {scenario.name}")
        self._log(f"{'='*65}")
        self._log(f"  目标设备: {DEVICE_NAMES.get(scenario.device_id, 'Unknown')} (ID={scenario.device_id})")
        self._log(f"  难度: {scenario.difficulty} | 分类: {scenario.category}")
        self._log(f"  描述: {scenario.description.strip()}")
        self._log(f"  预期: {scenario.expected}")
        self._log(f"{'─'*65}")

        # Step 1: 提交指标
        t0 = time.time()
        try:
            r = await self.client.post(
                f"{API_BASE}/metrics/submit",
                json={"device_id": scenario.device_id, "metrics": scenario.metrics}
            )
            data = r.json()
            result["timing"]["submit"] = round(time.time() - t0, 2)
            self._log(f"  [1] 指标已提交 ({result['timing']['submit']}秒)")

            if "fault_id" in data:
                result["fault_detected"] = True
                result["fault_id"] = data["fault_id"]
                result["fault_title"] = data.get("fault_title", "")
                self._log(f"  [2] ✓ Agent已检测到故障! 故障ID: {data['fault_id']}")
                self._log(f"      标题: {data['fault_title']}")
            else:
                self._log(f"  [2] - Agent未检测到故障")
                result["success"] = True
                return result

        except Exception as e:
            result["errors"].append(f"提交指标失败: {e}")
            self._log(f"  ✗ 提交指标失败: {e}")
            return result

        # Step 2: 等待并获取故障详情
        if wait_analysis and result["fault_id"]:
            t_wait = time.time()
            await asyncio.sleep(3)  # 等LLM分析完成

            try:
                fault_detail = await self._get_fault_detail(result["fault_id"])
                result["timing"]["analysis"] = round(time.time() - t_wait, 2)

                if fault_detail:
                    result["fault_severity"] = fault_detail.get("severity", "")
                    result["analysis_raw"] = fault_detail.get("analysis_result", "")

                    self._log(f"  [3] Agent分析完成 ({result['timing']['analysis']}秒)")
                    self._log(f"      严重级别: {fault_detail.get('severity', 'unknown')}")

                    # 显示分析结果
                    if fault_detail.get("analysis_result"):
                        try:
                            analysis = json.loads(fault_detail["analysis_result"])
                            self._log(f"      故障类型: {analysis.get('fault_type', 'unknown')}")
                            self._log(f"      置信度: {analysis.get('confidence', 0)*100:.0f}%")
                            self._log(f"      根因: {analysis.get('root_cause', '')[:120]}")
                        except Exception:
                            self._log(f"      分析: {str(fault_detail['analysis_result'])[:150]}")

                    # 显示审批记录
                    approvals = fault_detail.get("approvals", [])
                    result["approvals"] = approvals
                    if approvals:
                        self._log(f"  [4] Agent生成了 {len(approvals)} 个处理步骤:")
                        for a in approvals:
                            risk_icon = {"high": "🔴", "medium": "🟡", "low": "🟢"}.get(a.get("risk_level", ""), "")
                            self._log(f"      步骤{a.get('step_number')}: {a.get('agent_proposal', '')}")
                            self._log(f"        └ 推理: {a.get('agent_reasoning', '')[:120]}")
                            self._log(f"        └ 命令: {a.get('agent_action', '')[:100]}")
                            self._log(f"        └ 风险: {risk_icon} {a.get('risk_level', 'medium')}")

            except Exception as e:
                result["errors"].append(f"获取故障详情失败: {e}")
                self._log(f"  ⚠ 获取故障详情失败: {e}")

        result["success"] = True
        self.results.append(result)
        return result

    async def _get_fault_detail(self, fault_id: int) -> Optional[Dict]:
        """获取故障详情（重试3次）"""
        for attempt in range(3):
            try:
                r = await self.client.get(f"{API_BASE}/faults/{fault_id}")
                return r.json()
            except Exception as e:
                if attempt < 2:
                    await asyncio.sleep(1)
                else:
                    raise e
        return None

    # ──── 审批交互 ────

    async def respond_approval(self, approval_id: int, decision: str,
                                feedback: str = "", action: str = "") -> Dict:
        """响应审批请求"""
        payload = {"approval_id": approval_id, "decision": decision}
        if decision in ("reject", "modify"):
            payload["feedback"] = feedback
            payload["reasoning"] = feedback
        if decision == "modify" and action:
            payload["admin_action"] = action

        r = await self.client.post(
            f"{API_BASE}/approvals/respond",
            json=payload
        )
        return r.json()

    async def chat_with_agent(self, fault_id: int, message: str) -> str:
        """与Agent对话"""
        r = await self.client.post(
            f"{API_BASE}/agent/chat",
            json={"fault_id": fault_id, "message": message}
        )
        return r.json().get("reply", "无回复")

    # ──── 报告展示 ────

    async def print_summary(self):
        """打印测试总结"""
        self._log(f"\n{'='*65}")
        self._log(f"  测试总结")
        self._log(f"{'='*65}")

        total = len(self.results)
        detected = sum(1 for r in self.results if r["fault_detected"])
        by_severity = {}
        by_category = {}

        for r in self.results:
            sev = r.get("fault_severity", "none")
            by_severity[sev] = by_severity.get(sev, 0) + 1
            cat = r.get("category", "unknown")
            by_category[cat] = by_category.get(cat, 0) + 1

        self._log(f"  总场景数: {total}")
        self._log(f"  Agent成功检测: {detected}/{total}")
        self._log(f"\n  按严重级别分布:")
        for sev, count in sorted(by_severity.items()):
            emoji = {"critical": "🔴", "warning": "🟡", "info": "🔵"}.get(sev, "⚪")
            self._log(f"    {emoji} {sev}: {count}")

        self._log(f"\n  按故障类型分布:")
        for cat, count in sorted(by_category.items()):
            cat_names = {
                "cpu": "CPU故障", "memory": "内存故障", "disk": "磁盘故障",
                "network": "网络故障", "service": "服务故障",
                "temperature": "环境故障", "cascade": "级联故障",
            }
            self._log(f"    • {cat_names.get(cat, cat)}: {count}")

        # 列出所有故障
        self._log(f"\n  故障列表:")
        for r in self.results:
            if r["fault_detected"]:
                sev_icon = {"critical": "🔴", "warning": "🟡", "info": "🔵"}.get(r.get("fault_severity", ""), "")
                self._log(f"    {sev_icon} #{r['fault_id']} [{r.get('fault_severity', '?')}] {r['scenario_name']}")


# ==================== 交互式菜单 ====================

async def interactive_mode():
    """交互式测试模式"""
    async with FaultSimulator() as sim:
        # 检查服务
        self._log("正在检查后端服务...")
        if not await sim.check_server():
            self._log("❌ 后端服务未运行！请先执行: cd backend && python main.py")
            return
        self._log("✓ 后端服务已连接\n")

        while True:
            self._log(f"\n{'='*55}")
            self._log(f"  故障场景模拟器 - 交互模式")
            self._log(f"{'='*55}")
            self._log(f"  共 {len(SCENARIOS)} 个故障场景可供选择:\n")
            self._log(f"  ┌──────┬──────────────────────────────────────────┐")
            for s in SCENARIOS:
                icon = {"cpu": "🔥", "memory": "🧠", "disk": "💾", "network": "🌐",
                        "service": "⚙️", "temperature": "❄️", "power": "⚡"}.get(s.category, "📌")
                diff = {"easy": "⭐", "medium": "⭐⭐", "hard": "⭐⭐⭐"}.get(s.difficulty, "")
                self._log(f"  │ {s.id:>2} {icon} │ {s.name[:38]:<38} {diff:<3}│")
            self._log(f"  ├──────┼──────────────────────────────────────────┤")
            self._log(f"  │  A   │ 🚀 一键运行全部场景                       │")
            self._log(f"  │  I   │ 🎮 交互测试(逐个审批+对话)               │")
            self._log(f"  │  R   │ 🔄 重置测试数据                          │")
            self._log(f"  │  S   │ 📊 显示统计摘要                          │")
            self._log(f"  │  Q   │ ❌ 退出                                  │")
            self._log(f"  └──────┴──────────────────────────────────────────┘")

            choice = input("\n  请选择 > ").strip().upper()

            if choice == "Q":
                self._log("再见!")
                break

            elif choice == "A":
                self._log("\n⚠ 将依次执行全部12个故障场景，耗时约2-3分钟...")
                confirm = input("  确认? (y/N) > ").strip().lower()
                if confirm == "y":
                    self._log("\n先清理历史数据...")
                    await sim.reset_database()
                    for i, s in enumerate(SCENARIOS):
                        self._log(f"\n▶ 进度: {i+1}/{len(SCENARIOS)}")
                        await sim.run_scenario(s)
                        if i < len(SCENARIOS) - 1:
                            await asyncio.sleep(2)
                    await sim.print_summary()

            elif choice == "R":
                confirm = input("  确认重置所有测试数据? (y/N) > ").strip().lower()
                if confirm == "y":
                    await sim.reset_database()
                    self._log("✓ 测试数据已重置")

            elif choice == "S":
                await sim.print_summary()

            elif choice == "I":
                await interactive_test_flow(sim)

            else:
                try:
                    scenario_id = int(choice)
                    scenario = next((s for s in SCENARIOS if s.id == scenario_id), None)
                    if scenario:
                        result = await sim.run_scenario(scenario)

                        # 交互: 询问是否需要审批
                        if result["fault_detected"] and result["approvals"]:
                            self._log(f"\n  ── 审批操作 ──")
                            self._log(f"  该故障有 {len(result['approvals'])} 个待审批步骤")
                            action = input("  是否进行审批交互? (y/N) > ").strip().lower()
                            if action == "y":
                                await approval_flow(sim, result)

                    else:
                        self._log(f"  无效的场景编号: {scene_id}")
                except ValueError:
                    self._log(f"  无效输入，请输入数字或菜单选项")


async def interactive_test_flow(sim: FaultSimulator):
    """逐个场景深入交互测试"""
    self._log("\n先清理历史数据...")
    await sim.reset_database()

    for i, scenario in enumerate(SCENARIOS):
        self._log(f"\n▶ 进度: {i+1}/{len(SCENARIOS)}")
        result = await sim.run_scenario(scenario)

        if result["fault_detected"] and result["approvals"]:
            # 询问管理员想如何处理
            self._log(f"\n  ┌─ 审批操作 ─────────────────────────────┐")
            self._log(f"  │ 1. ✅ 全部批准执行                      │")
            self._log(f"  │ 2. ❌ 拒绝(体验LLM理解反馈)             │")
            self._log(f"  │ 3. ✏️ 修改方案(体验管理员覆盖)          │")
            self._log(f"  │ 4. 💬 与Agent对话(测试LLM交互)          │")
            self._log(f"  │ 5. ⏭ 跳过                                │")
            self._log(f"  └─────────────────────────────────────────┘")

            action = input(f"  选择 > ").strip()

            if action == "1":
                for a in result["approvals"]:
                    self._log(f"  → 批准步骤{a['step_number']}: {a['agent_proposal']}")
                    await sim.respond_approval(a["id"], "approve")
                    await asyncio.sleep(0.5)
                self._log(f"  ✓ 全部批准完成")

            elif action == "2":
                if result["approvals"]:
                    a = result["approvals"][0]
                    feedback = input(f"  拒绝理由 > ").strip() or "我认为这个方案风险过高，需要更换更安全的措施"
                    self._log(f"  → 拒绝并反馈: {feedback}")
                    await sim.respond_approval(a["id"], "reject", feedback)
                    self._log(f"  ✓ LLM将理解你的反馈并调整方案")

            elif action == "3":
                if result["approvals"]:
                    a = result["approvals"][0]
                    new_cmd = input(f"  你的修改指令 > ").strip() or "systemctl restart nginx && tail -f /var/log/nginx/error.log"
                    self._log(f"  → 管理员修改方案: {new_cmd}")
                    await sim.respond_approval(a["id"], "modify", feedback="管理员手动指定方案", action=new_cmd)
                    self._log(f"  ✓ 将按管理员方案执行")

            elif action == "4":
                if result["fault_id"]:
                    msg = input(f"  你想问Agent什么? > ").strip()
                    if msg:
                        self._log(f"  → 正在询问Agent...")
                        reply = await sim.chat_with_agent(result["fault_id"], msg)
                        self._log(f"  🤖 Agent回复: {reply[:400]}")

            elif action == "5":
                pass

        if i < len(SCENARIOS) - 1:
            cont = input(f"\n  继续下一个场景? (Y/n) > ").strip().lower()
            if cont == "n":
                break

    await sim.print_summary()


async def approval_flow(sim: FaultSimulator, result: Dict):
    """审批流程测试"""
    fault_id = result["fault_id"]
    for a in result["approvals"]:
        self._log(f"\n  ┌─ 步骤{a['step_number']} ────────────────────────────┐")
        self._log(f"  │ 操作: {a['agent_proposal']}")
        self._log(f"  │ 命令: {a['agent_action'][:80]}")
        self._log(f"  │ 风险: {a['risk_level']}")
        self._log(f"  │ 1. 批准  2. 拒绝  3. 修改方案  4. 与Agent对话  5. 跳过")
        self._log(f"  └──────────────────────────────────────────┘")
        choice = input(f"  选择 > ").strip()

        if choice == "1":
            await sim.respond_approval(a["id"], "approve")
            self._log(f"  ✓ 已批准")
        elif choice == "2":
            fb = input(f"  拒绝理由 > ").strip() or "方案风险过高"
            await sim.respond_approval(a["id"], "reject", fb)
            self._log(f"  ✓ 已拒绝，LLM将理解反馈")
        elif choice == "3":
            cmd = input(f"  替代命令 > ").strip()
            if cmd:
                await sim.respond_approval(a["id"], "modify", feedback="管理员修改", action=cmd)
                self._log(f"  ✓ 已按管理员方案执行")
        elif choice == "4":
            msg = input(f"  问Agent > ").strip()
            if msg:
                reply = await sim.chat_with_agent(fault_id, msg)
                self._log(f"  🤖 {reply[:300]}")
        else:
            self._log(f"  已跳过")


# ==================== 命令行入口 ====================

async def main():
    import argparse
    parser = argparse.ArgumentParser(description="故障场景模拟器")
    parser.add_argument("--all", action="store_true", help="一键运行全部场景")
    parser.add_argument("--scenario", type=int, help="运行指定场景编号(1-12)")
    parser.add_argument("--interactive", "-i", action="store_true", help="逐个场景交互测试")
    parser.add_argument("--reset", action="store_true", help="仅重置测试数据")
    args = parser.parse_args()

    async with FaultSimulator() as sim:
        if not await sim.check_server():
            self._log("❌ 后端服务未运行！请先执行: cd backend && python main.py")
            return

        if args.reset:
            await sim.reset_database()
            self._log("✓ 测试数据已重置")
            return

        if args.all:
            self._log("\n🚀 一键运行全部12个故障场景...")
            await sim.reset_database()
            for i, s in enumerate(SCENARIOS):
                self._log(f"\n▶ 进度: {i+1}/{len(SCENARIOS)}")
                await sim.run_scenario(s)
                if i < len(SCENARIOS) - 1:
                    await asyncio.sleep(2)
            await sim.print_summary()
            return

        if args.interactive:
            await interactive_test_flow(sim)
            return

        if args.scenario:
            s = next((s for s in SCENARIOS if s.id == args.scenario), None)
            if s:
                await sim.run_scenario(s)
            else:
                self._log(f"无效的场景编号: {args.scenario}")
            return

        # 默认进入交互菜单
        await interactive_mode()


if __name__ == "__main__":
    asyncio.run(main())
