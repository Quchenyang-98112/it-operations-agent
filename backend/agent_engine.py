"""智能运维Agent系统 - 核心Agent引擎 (LLM增强版 + SSH真执行)

负责:
1. LLM驱动的故障自动检测与分析
2. LLM生成解决方案
3. 向管理员提交审批请求
4. 根据管理员决策执行操作（SSH真实执行）
5. 管理员拒绝时，LLM理解反馈并调整方案
6. 命令安全校验 + 回滚机制
"""
import asyncio
import json
from datetime import datetime
from typing import Optional, Dict, Any, List
from dataclasses import dataclass, field

from loguru import logger

from models import (
    get_db, SessionLocal, Device, FaultEvent, ApprovalRecord,
    ActionLog, FaultStatus, ApprovalStatus, FaultSeverity, ApprovalAction
)
from llm_client import llm_client
from ssh_executor import ssh_executor, SSHConnectionConfig
from command_validator import command_validator


class AgentDecisionStep:
    """Agent决策步骤 - 用于管理员审批"""
    def __init__(
        self,
        step_number: int,
        action: str,
        reasoning: str,
        command: str,
        risk_level: str = "medium",
        expected_impact: str = ""
    ):
        self.step_number = step_number
        self.action = action
        self.reasoning = reasoning
        self.command = command
        self.risk_level = risk_level
        self.expected_impact = expected_impact

    def to_dict(self) -> dict:
        return {
            "step_number": self.step_number,
            "action": self.action,
            "reasoning": self.reasoning,
            "command": self.command,
            "risk_level": self.risk_level,
            "expected_impact": self.expected_impact
        }


@dataclass
class FaultAnalysis:
    """故障分析结果"""
    severity: str
    root_cause: str
    fault_type: str = "other"
    affected_components: List[str] = field(default_factory=list)
    decision_steps: List[AgentDecisionStep] = field(default_factory=list)
    recommended_solution: str = ""
    confidence: float = 0.0
    alternatives: List[str] = field(default_factory=list)
    llm_analysis_raw: Optional[Dict[str, Any]] = None  # LLM原始返回


class IntelligentAgent:
    """智能运维Agent核心引擎 (LLM增强)"""

    def __init__(self):
        self.running = False
        self.pending_approvals: Dict[int, List[AgentDecisionStep]] = {}
        # 对话历史缓存 (fault_id -> conversation)
        self.conversations: Dict[int, List[Dict]] = {}

    # ==================== 故障检测 (LLM驱动) ====================

    async def detect_fault(self, device_id: int, metric_data: Dict[str, Any]) -> Optional[FaultEvent]:
        """检测设备是否存在故障"""
        db = SessionLocal()
        try:
            device = db.query(Device).filter(Device.id == device_id).first()
            if not device or not device.is_active:
                return None

            # LLM驱动的指标分析 ⬅️ 核心升级
            analysis = await self._llm_analyze_metrics(device, metric_data)

            if not analysis or analysis.severity == FaultSeverity.INFO.value:
                return None

            # 创建故障事件
            fault = FaultEvent(
                device_id=device_id,
                title=self._generate_fault_title(device, analysis),
                description=self._generate_fault_description(device, analysis),
                severity=analysis.severity,
                status=FaultStatus.DETECTED.value,
                metric_snapshot=metric_data,
                analysis_result=json.dumps({
                    "root_cause": analysis.root_cause,
                    "fault_type": analysis.fault_type,
                    "affected_components": analysis.affected_components,
                    "confidence": analysis.confidence,
                    "llm_raw": analysis.llm_analysis_raw
                }, ensure_ascii=False)
            )
            db.add(fault)
            db.commit()
            db.refresh(fault)

            logger.info(f"[Agent] LLM检测到故障: {fault.title} (ID: {fault.id}, 置信度: {analysis.confidence})")

            # 初始化对话历史
            self.conversations[fault.id] = []

            # 异步启动处理流程
            asyncio.create_task(self._handle_fault(fault.id, analysis))

            return fault
        except Exception as e:
            logger.error(f"[Agent] 故障检测异常: {e}")
            db.rollback()
            return None
        finally:
            db.close()

    async def _llm_analyze_metrics(self, device: Device, metric_data: Dict[str, Any]) -> Optional[FaultAnalysis]:
        """使用LLM分析指标数据 ⬅️ 核心升级点"""
        metrics = metric_data.get("metrics", {})

        # 提取纯数值指标
        numeric_metrics = {}
        for k, v in metrics.items():
            if isinstance(v, (int, float)):
                numeric_metrics[k] = float(v)
            elif isinstance(v, dict):
                # 展开子指标
                for sk, sv in v.items():
                    if isinstance(sv, (int, float)):
                        numeric_metrics[f"{k}.{sk}"] = float(sv)

        if not numeric_metrics:
            logger.debug(f"[Agent] 设备 {device.name} 无有效指标数据")
            return None

        device_info = {
            "name": device.name,
            "device_type": device.device_type,
            "ip_address": device.ip_address,
            "location": device.location or "",
            "manufacturer": device.manufacturer or "",
            "model": device.model or "",
        }

        # 调用LLM进行智能分析
        llm_result = await llm_client.analyze_fault(device_info, numeric_metrics)

        has_fault = llm_result.get("has_fault", False)
        if not has_fault:
            logger.debug(f"[Agent] LLM判断设备 {device.name} 无故障")
            return None

        # 解析LLM返回的决策步骤
        steps = []
        for s in llm_result.get("decision_steps", []):
            steps.append(AgentDecisionStep(
                step_number=s.get("step_number", len(steps) + 1),
                action=s.get("action", ""),
                reasoning=s.get("reasoning", ""),
                command=s.get("command", ""),
                risk_level=s.get("risk_level", "medium"),
                expected_impact=s.get("expected_impact", "")
            ))

        analysis = FaultAnalysis(
            severity=llm_result.get("severity", "warning"),
            root_cause=llm_result.get("root_cause", "未知"),
            fault_type=llm_result.get("fault_type", "other"),
            affected_components=llm_result.get("affected_components", []),
            decision_steps=steps,
            recommended_solution=llm_result.get("recommended_solution", ""),
            confidence=llm_result.get("confidence", 0.5),
            alternatives=llm_result.get("alternatives", []),
            llm_analysis_raw=llm_result
        )

        logger.info(
            f"[Agent] LLM分析完成: 故障类型={analysis.fault_type}, "
            f"严重级别={analysis.severity}, 置信度={analysis.confidence}, "
            f"步骤数={len(steps)}"
        )
        return analysis

    # ==================== 故障处理流程 (含管理员审批) ====================

    async def _handle_fault(self, fault_id: int, analysis: FaultAnalysis):
        """处理故障 - 核心流程：分析 → 审批 → 执行(SSH) → 回滚(如需)"""
        db = SessionLocal()
        from ws_manager import ws_manager

        try:
            fault = db.query(FaultEvent).filter(FaultEvent.id == fault_id).first()
            if not fault:
                return

            logger.info(f"[Agent] 开始处理故障 #{fault_id}: {fault.title}")

            # 更新状态为分析中
            fault.status = FaultStatus.ANALYZING.value
            db.commit()

            # 开启回滚会话（故障处理过程中记录所有操作）
            ssh_executor.begin_rollback_session(fault_id)

            # 逐步骤处理，每个步骤都需管理员审批
            all_steps_passed = True
            step_results: List[Dict[str, Any]] = []

            for step in analysis.decision_steps:
                if not all_steps_passed:
                    break

                # 创建审批记录
                approval = ApprovalRecord(
                    fault_event_id=fault_id,
                    step_number=step.step_number,
                    agent_proposal=step.action,
                    agent_reasoning=step.reasoning,
                    agent_action=step.command,
                    risk_level=step.risk_level,
                    expected_impact=step.expected_impact,
                    status=ApprovalStatus.PENDING.value
                )
                db.add(approval)
                db.commit()
                db.refresh(approval)

                # 更新故障状态为等待审批
                fault.status = FaultStatus.PENDING_APPROVAL.value
                db.commit()

                # WebSocket推送审批请求给管理员
                await ws_manager.broadcast_approval_request({
                    "type": "approval_request",
                    "fault_id": fault_id,
                    "approval_id": approval.id,
                    "device_name": fault.device.name,
                    "fault_title": fault.title,
                    "step_number": step.step_number,
                    "total_steps": len(analysis.decision_steps),
                    "agent_proposal": step.action,
                    "agent_reasoning": step.reasoning,
                    "agent_command": step.command,
                    "risk_level": step.risk_level,
                    "expected_impact": step.expected_impact,
                    "timestamp": datetime.now().isoformat()
                })

                # 等待管理员决策 (5分钟超时)
                decision = await self._wait_for_admin_decision(approval.id, timeout=300)

                # ──── 批准：执行 ────
                if decision == "approve":
                    logger.info(f"[Agent] 管理员批准步骤 #{step.step_number}")
                    result = await self._execute_approved_action(fault_id, step, approval.id)

                    action_log = ActionLog(
                        fault_event_id=fault_id,
                        approval_id=approval.id,
                        action_type=step.action,
                        action_command=step.command,
                        action_result=json.dumps(result, ensure_ascii=False),
                        success=result.get("success", False)
                    )
                    db.add(action_log)
                    fault.status = FaultStatus.RESOLVING.value
                    db.commit()

                    step_results.append(result)

                    # SSH执行失败 → 触发回滚
                    if not result.get("success") and result.get("execution_mode") == "ssh":
                        logger.critical(f"[Agent] 步骤 #{step.step_number} SSH执行失败，触发回滚!")
                        await self._trigger_rollback(fault_id, fault, db, ws_manager)
                        all_steps_passed = False
                        break

                # ──── 修改：按管理员方案执行 ────
                elif decision == "modify":
                    approval_record = db.query(ApprovalRecord).filter(
                        ApprovalRecord.id == approval.id
                    ).first()

                    if approval_record:
                        modified_command = approval_record.admin_action
                        modified_reasoning = approval_record.admin_reasoning or step.reasoning

                        logger.info(f"[Agent] 管理员修改步骤 #{step.step_number}: {modified_command[:100]}")

                        modified_step = AgentDecisionStep(
                            step_number=step.step_number,
                            action=step.action,
                            reasoning=modified_reasoning,
                            command=modified_command,
                            risk_level=step.risk_level,
                            expected_impact=step.expected_impact
                        )
                        result = await self._execute_approved_action(fault_id, modified_step, approval.id)

                        action_log = ActionLog(
                            fault_event_id=fault_id,
                            approval_id=approval.id,
                            action_type=f"[管理员修改] {step.action}",
                            action_command=modified_command,
                            action_result=json.dumps(result, ensure_ascii=False),
                            success=result.get("success", False)
                        )
                        db.add(action_log)
                        fault.status = FaultStatus.RESOLVING.value
                        db.commit()

                        step_results.append(result)

                        # SSH执行失败 → 触发回滚
                        if not result.get("success") and result.get("execution_mode") == "ssh":
                            logger.critical(f"[Agent] 修改方案执行失败，触发回滚!")
                            await self._trigger_rollback(fault_id, fault, db, ws_manager)
                            all_steps_passed = False
                            break

                # ──── 拒绝 ────
                elif decision == "reject":
                    logger.info(f"[Agent] 管理员拒绝步骤 #{step.step_number}")
                    approval_record = db.query(ApprovalRecord).filter(
                        ApprovalRecord.id == approval.id
                    ).first()

                    feedback = ""
                    if approval_record and approval_record.admin_feedback:
                        feedback = approval_record.admin_feedback
                        logger.info(f"[Agent] 管理员反馈: {feedback}")

                        # LLM理解管理员反馈
                        llm_feedback = await self._llm_process_admin_feedback(
                            fault_id, step, analysis, feedback,
                            approval_record.admin_reasoning or ""
                        )

                        if approval_record.admin_feedback:
                            approval_record.admin_feedback = (
                                f"{feedback}\n\n[Agent理解]: {llm_feedback.get('understood_feedback', '')}"
                            )
                            db.commit()

                    all_steps_passed = False
                    action_log = ActionLog(
                        fault_event_id=fault_id,
                        approval_id=approval.id,
                        action_type="REJECTED",
                        action_command=f"管理员拒绝执行: {feedback}",
                        action_result=json.dumps(
                            {"reason": feedback, "llm_understanding": llm_feedback if feedback else {}},
                            ensure_ascii=False
                        ),
                        success=False
                    )
                    db.add(action_log)
                    fault.status = FaultStatus.REJECTED.value
                    db.commit()

                # ──── 超时 ────
                else:
                    logger.warning(f"[Agent] 步骤 #{step.step_number} 等待管理员决策超时")
                    fault.status = FaultStatus.DETECTED.value
                    db.commit()
                    all_steps_passed = False

            # 处理完成
            final_fault = db.query(FaultEvent).filter(FaultEvent.id == fault_id).first()
            if final_fault and final_fault.status not in [FaultStatus.REJECTED.value, FaultStatus.ROLLINGBACK.value]:
                final_fault.status = FaultStatus.RESOLVED.value
                final_fault.resolved_at = datetime.now()
                final_fault.resolution_summary = analysis.recommended_solution
                db.commit()

                # 全部通过 → 清理回滚会话（不需要回滚）
                ssh_executor.rollback_stack.pop(fault_id, None)
                logger.info(f"[Agent] 故障 #{fault_id} 全部步骤执行成功，清除回滚记录")

            # WebSocket推送处理结果
            await ws_manager.broadcast_fault_update({
                "type": "fault_resolved" if all_steps_passed else "fault_rejected",
                "fault_id": fault_id,
                "status": "resolved" if all_steps_passed else "rejected",
                "execution_mode": step_results[0].get("execution_mode", "unknown") if step_results else "unknown",
                "timestamp": datetime.now().isoformat()
            })

            logger.info(f"[Agent] 故障 #{fault_id} 处理完成")

        except Exception as e:
            logger.error(f"[Agent] 故障处理异常: {e}")
            db.rollback()
            # 异常时也尝试回滚
            try:
                await self._trigger_rollback(fault_id, None, None, ws_manager)
            except Exception:
                pass
        finally:
            db.close()

    async def _trigger_rollback(self, fault_id: int, fault, db, ws_manager) -> None:
        """触发回滚操作"""
        if fault_id not in ssh_executor.rollback_stack:
            logger.warning(f"[Agent:回滚] 故障 #{fault_id} 无回滚记录，跳过")
            return

        logger.warning(f"[Agent:回滚] 开始回滚故障 #{fault_id} 的所有操作...")

        # 更新故障状态
        if fault and db:
            try:
                fault.status = "rollingback"
                db.query(FaultEvent).filter(FaultEvent.id == fault_id).update(
                    {"status": "rollingback"}
                )
                db.commit()
            except Exception:
                pass

        # 推送回滚通知
        await ws_manager.broadcast({
            "type": "rollback_started",
            "fault_id": fault_id,
            "actions_count": len(ssh_executor.rollback_stack.get(fault_id, [])),
            "message": "检测到执行失败，正在自动回滚...",
            "timestamp": datetime.now().isoformat()
        })

        # 获取设备SSH配置（需要连接设备执行回滚）
        if fault and fault.device:
            device = fault.device
            ssh_config = self._get_device_ssh_config(device)
            if ssh_config:
                rollback_results = await ssh_executor.rollback(fault_id, ssh_config)
            else:
                # 本地模式无法回滚
                logger.warning(f"[Agent:回滚] 设备未配置SSH，无法执行远程回滚")
                ssh_executor.rollback_stack.pop(fault_id, None)
                rollback_results = []
        else:
            ssh_executor.rollback_stack.pop(fault_id, None)
            rollback_results = []

        # 推送回滚完成
        all_rollback_ok = all(r.success for r in rollback_results)
        await ws_manager.broadcast({
            "type": "rollback_completed",
            "fault_id": fault_id,
            "success": all_rollback_ok,
            "results": [
                {"command": r.command, "success": r.success, "output": r.stdout[:200]}
                for r in rollback_results
            ],
            "timestamp": datetime.now().isoformat()
        })

        # 更新故障状态
        if fault and db:
            try:
                fault.status = "rolled_back" if all_rollback_ok else "rollback_failed"
                db.commit()
            except Exception:
                pass

        logger.info(f"[Agent:回滚] 故障 #{fault_id} 回滚{'成功' if all_rollback_ok else '失败'}")

    async def _llm_process_admin_feedback(
        self,
        fault_id: int,
        step: AgentDecisionStep,
        analysis: FaultAnalysis,
        admin_feedback: str,
        admin_reasoning: str,
    ) -> Dict[str, Any]:
        """LLM处理管理员反馈 ⬅️ 新增能力"""
        original_analysis = {
            "fault_type": analysis.fault_type,
            "root_cause": analysis.root_cause,
            "step_action": step.action,
            "step_reasoning": step.reasoning,
            "step_command": step.command,
            "risk_level": step.risk_level,
        }

        return await llm_client.process_admin_feedback(
            original_analysis=original_analysis,
            admin_feedback=admin_feedback,
            admin_reasoning=admin_reasoning,
        )

    async def _wait_for_admin_decision(self, approval_id: int, timeout: int = 300) -> str:
        """等待管理员决策 - 轮询数据库"""
        start_time = datetime.now()
        db = SessionLocal()
        try:
            while (datetime.now() - start_time).seconds < timeout:
                approval = db.query(ApprovalRecord).filter(
                    ApprovalRecord.id == approval_id
                ).first()
                
                if approval and approval.status != ApprovalStatus.PENDING.value:
                    status_map = {
                        ApprovalStatus.APPROVED.value: "approve",
                        ApprovalStatus.REJECTED.value: "reject",
                        ApprovalStatus.MODIFIED.value: "modify",
                    }
                    return status_map.get(approval.status, "timeout")
                
                await asyncio.sleep(1)
            return "timeout"
        finally:
            db.close()

    def _get_device_ssh_config(self, device: Device) -> Optional[SSHConnectionConfig]:
        """从设备记录提取SSH连接配置"""
        if not device.ssh_enabled:
            logger.warning(f"[Agent] 设备 {device.name} 未启用SSH远程执行")
            return None

        if not device.ip_address:
            logger.error(f"[Agent] 设备 {device.name} 没有IP地址")
            return None

        return SSHConnectionConfig(
            host=device.ip_address,
            port=getattr(device, 'ssh_port', None) or 22,
            username=getattr(device, 'ssh_username', None) or "root",
            password=getattr(device, 'ssh_password', None),
            key_path=getattr(device, 'ssh_key_path', None),
        )

    async def _execute_approved_action(self, fault_id: int, step: AgentDecisionStep, 
                                       approval_id: int) -> Dict[str, Any]:
        """执行已批准的操作 — 真正SSH连接到目标服务器执行命令"""
        logger.info(f"[Agent] 执行操作: {step.action}")
        logger.info(f"[Agent] 执行命令: {step.command}")

        db = SessionLocal()
        try:
            fault = db.query(FaultEvent).filter(FaultEvent.id == fault_id).first()
            if not fault or not fault.device:
                return self._mock_result(step, "故障记录或关联设备不存在")

            device = fault.device
            ssh_config = self._get_device_ssh_config(device)

            # ----- 路径A: SSH远程执行 -----
            if ssh_config:
                return await self._execute_via_ssh(fault_id, step, approval_id, ssh_config, device)

            # ----- 路径B: 本地模拟执行(开发/演示模式) -----
            else:
                return await self._execute_local_mock(fault_id, step, approval_id, device)

        except Exception as e:
            logger.error(f"[Agent] 操作执行异常: {e}")
            return {
                "success": False,
                "step_number": step.step_number,
                "action": step.action,
                "command": step.command,
                "error": str(e),
                "executed_at": datetime.now().isoformat(),
                "execution_mode": "error"
            }
        finally:
            db.close()

    async def _execute_via_ssh(self, fault_id: int, step: AgentDecisionStep,
                                approval_id: int, ssh_config: SSHConnectionConfig,
                                device: Device) -> Dict[str, Any]:
        """路径A: 通过SSH在目标服务器上真实执行命令"""
        from ws_manager import ws_manager

        # 1. 命令安全校验
        if command_validator:
            validation = command_validator.validate(
                command=step.command,
                device_type=device.device_type,
                admin_approved=True  # 已通过管理员审批
            )
            if not validation.safe:
                logger.error(f"[Agent] 命令安全校验失败: {validation.reason}")
                return {
                    "success": False,
                    "step_number": step.step_number,
                    "action": step.action,
                    "command": step.command,
                    "output": "",
                    "error": f"安全校验拒绝: {validation.reason}",
                    "risk_level": validation.risk_level,
                    "executed_at": datetime.now().isoformat(),
                    "execution_mode": "ssh_blocked"
                }

        # 2. 推送执行开始通知
        await ws_manager.broadcast({
            "type": "execution_started",
            "fault_id": fault_id,
            "step_number": step.step_number,
            "device_name": device.name,
            "command": step.command[:200],
            "timestamp": datetime.now().isoformat()
        })

        # 3. 真正SSH执行
        result = await ssh_executor.execute(
            config=ssh_config,
            command=step.command,
            use_sudo=("sudo" in step.command.lower() or "systemctl" in step.command.lower()),
        )

        # 4. 注册回滚操作（如果命令失败）
        if not result.success:
            logger.warning(f"[Agent] SSH执行失败，退出码: {result.exit_code}")

        # 5. 推送执行结果
        await ws_manager.broadcast({
            "type": "execution_completed",
            "fault_id": fault_id,
            "step_number": step.step_number,
            "device_name": device.name,
            "command": step.command[:200],
            "success": result.success,
            "exit_code": result.exit_code,
            "stdout": result.stdout[:500] if result.stdout else "",
            "stderr": result.stderr[:500] if result.stderr else "",
            "duration_ms": result.duration_ms,
            "timestamp": datetime.now().isoformat()
        })

        return {
            "success": result.success,
            "step_number": step.step_number,
            "action": step.action,
            "command": step.command,
            "output": result.stdout[:2000] if result.stdout else "",
            "error": result.stderr[:2000] if result.stderr else result.error,
            "exit_code": result.exit_code,
            "duration_ms": result.duration_ms,
            "executed_at": datetime.now().isoformat(),
            "execution_mode": "ssh",
            "host": ssh_config.host
        }

    async def _execute_local_mock(self, fault_id: int, step: AgentDecisionStep,
                                   approval_id: int, device: Device) -> Dict[str, Any]:
        """路径B: 本地模拟执行（未配置SSH的设备）"""
        from ws_manager import ws_manager

        logger.warning(f"[Agent] 设备 '{device.name}' 未配置SSH，使用本地模拟执行")

        # 推送模拟执行通知
        await ws_manager.broadcast({
            "type": "execution_simulated",
            "fault_id": fault_id,
            "step_number": step.step_number,
            "device_name": device.name,
            "command": step.command[:200],
            "reason": "设备未启用SSH远程执行，命令仅在本地记录",
            "timestamp": datetime.now().isoformat()
        })

        return {
            "success": True,
            "step_number": step.step_number,
            "action": step.action,
            "command": step.command,
            "output": f"[模拟执行] 操作 '{step.action}' 已记录（设备未配置SSH连接）",
            "error": "",
            "executed_at": datetime.now().isoformat(),
            "execution_mode": "mock",
            "warning": "设备未启用SSH，命令未在目标服务器上实际执行"
        }

    def _mock_result(self, step: AgentDecisionStep, error: str) -> Dict[str, Any]:
        """快速生成失败结果"""
        return {
            "success": False,
            "step_number": step.step_number,
            "action": step.action,
            "command": step.command,
            "error": error,
            "executed_at": datetime.now().isoformat()
        }

    # ==================== LLM对话交互 ⬅️ 新增 ====================

    async def chat_with_admin(
        self, fault_id: int, admin_message: str
    ) -> str:
        """管理员与Agent对话"""
        if fault_id not in self.conversations:
            self.conversations[fault_id] = []

        context = {"conversation_history": self.conversations[fault_id]}

        reply = await llm_client.chat_with_admin(context, admin_message)

        # 记录对话历史
        self.conversations[fault_id].append({"role": "user", "content": admin_message})
        self.conversations[fault_id].append({"role": "assistant", "content": reply})

        # 限制对话历史长度
        if len(self.conversations[fault_id]) > 20:
            self.conversations[fault_id] = self.conversations[fault_id][-20:]

        return reply

    # ==================== 辅助方法 ====================

    def _generate_fault_title(self, device: Device, analysis: FaultAnalysis) -> str:
        severity_emoji = {"critical": "🔴", "warning": "🟡", "info": "🔵"}
        emoji = severity_emoji.get(analysis.severity, "")
        cause = analysis.root_cause[:80] if analysis.root_cause else "未知异常"
        return f"{emoji} [{analysis.severity.upper()}] {device.name} - {cause}"

    def _generate_fault_description(self, device: Device, analysis: FaultAnalysis) -> str:
        lines = [
            f"**设备**: {device.name} ({device.ip_address})",
            f"**类型**: {device.device_type}",
            f"**位置**: {device.location or '未指定'}",
            f"**故障类型**: {analysis.fault_type}",
            f"**根因**: {analysis.root_cause}",
            f"**影响组件**: {', '.join(analysis.affected_components)}",
            f"**置信度**: {analysis.confidence * 100:.1f}%",
            f"**建议方案**: {analysis.recommended_solution}",
        ]
        if analysis.alternatives:
            lines.append(f"**备选方案**: {'; '.join(analysis.alternatives)}")
        return "\n".join(lines)


# 全局Agent实例
agent = IntelligentAgent()
