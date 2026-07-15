"""智能运维Agent系统 - LLM客户端
支持所有OpenAI兼容API的LLM调用
"""
import json
import httpx
from typing import Optional, Dict, Any, List, AsyncGenerator
from dataclasses import dataclass
from loguru import logger

from config import settings


@dataclass
class LLMMessage:
    role: str      # system / user / assistant
    content: str


class LLMClient:
    """统一的LLM客户端，兼容OpenAI API格式"""

    def __init__(self):
        self.api_key = settings.OPENAI_API_KEY
        self.base_url = settings.OPENAI_BASE_URL
        self.model = settings.LLM_MODEL
        self.max_tokens = getattr(settings, 'LLM_MAX_TOKENS', 4096)
        self.temperature = getattr(settings, 'LLM_TEMPERATURE', 0.7)
        self.enabled = bool(self.api_key and self.base_url and self.model and settings.LLM_ENABLED)

        if self.enabled:
            logger.info(f"[LLM] 已启用: {self.model} @ {self.base_url}")
        else:
            logger.warning("[LLM] 未启用，将使用规则引擎回退模式")

    @property
    def chat_endpoint(self) -> str:
        return f"{self.base_url.rstrip('/')}/chat/completions"

    async def chat(
        self,
        messages: List[Dict[str, str]],
        system_prompt: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        response_format: Optional[str] = None,
    ) -> str:
        """发送聊天请求，返回文本响应"""
        if not self.enabled:
            return self._fallback_response(messages, system_prompt)

        full_messages = []
        if system_prompt:
            full_messages.append({"role": "system", "content": system_prompt})
        full_messages.extend(messages)

        payload = {
            "model": self.model,
            "messages": full_messages,
            "temperature": temperature or self.temperature,
            "max_tokens": max_tokens or self.max_tokens,
        }
        if response_format == "json_object":
            payload["response_format"] = {"type": "json_object"}

        try:
            async with httpx.AsyncClient(timeout=60) as client:
                resp = await client.post(
                    self.chat_endpoint,
                    json=payload,
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                    },
                )
                resp.raise_for_status()
                data = resp.json()
                content = data["choices"][0]["message"]["content"]
                logger.debug(f"[LLM] 响应 ({len(content)} 字符): {content[:200]}...")
                return content.strip()

        except httpx.HTTPStatusError as e:
            logger.error(f"[LLM] HTTP错误 {e.response.status_code}: {e.response.text[:500]}")
            return self._fallback_response(messages, system_prompt)
        except Exception as e:
            logger.error(f"[LLM] 调用异常: {e}")
            return self._fallback_response(messages, system_prompt)

    async def chat_json(
        self,
        messages: List[Dict[str, str]],
        system_prompt: Optional[str] = None,
        default: Optional[Dict] = None,
        temperature: float = 0.3,
    ) -> Dict[str, Any]:
        """发送聊天请求，返回JSON解析结果"""
        raw = await self.chat(
            messages=messages,
            system_prompt=system_prompt,
            temperature=temperature,
            response_format="json_object",
        )
        try:
            # 尝试从文本中提取JSON
            json_start = raw.find("{")
            json_end = raw.rfind("}") + 1
            if json_start >= 0 and json_end > json_start:
                return json.loads(raw[json_start:json_end])
            return default or {}
        except (json.JSONDecodeError, Exception):
            logger.warning(f"[LLM] JSON解析失败，返回默认值。原始响应: {raw[:300]}")
            return default or {}

    async def chat_stream(
        self,
        messages: List[Dict[str, str]],
        system_prompt: Optional[str] = None,
    ) -> AsyncGenerator[str, None]:
        """流式聊天"""
        if not self.enabled:
            fallback = self._fallback_response(messages, system_prompt)
            yield fallback
            return

        full_messages = []
        if system_prompt:
            full_messages.append({"role": "system", "content": system_prompt})
        full_messages.extend(messages)

        payload = {
            "model": self.model,
            "messages": full_messages,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "stream": True,
        }

        try:
            async with httpx.AsyncClient(timeout=120) as client:
                async with client.stream(
                    "POST",
                    self.chat_endpoint,
                    json=payload,
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                    },
                ) as resp:
                    resp.raise_for_status()
                    async for line in resp.aiter_lines():
                        if line.startswith("data: "):
                            chunk = line[6:]
                            if chunk == "[DONE]":
                                break
                            try:
                                data = json.loads(chunk)
                                delta = data["choices"][0].get("delta", {})
                                content = delta.get("content", "")
                                if content:
                                    yield content
                            except (json.JSONDecodeError, KeyError):
                                continue
        except Exception as e:
            logger.error(f"[LLM] 流式调用异常: {e}")
            yield self._fallback_response(messages, system_prompt)

    # ==================== 智能运维专用方法 ====================

    async def analyze_fault(
        self, device_info: Dict[str, Any], metrics: Dict[str, float]
    ) -> Dict[str, Any]:
        """LLM驱动的故障分析"""
        system_prompt = """你是一个资深的服务器机房运维专家。根据设备信息和实时指标数据，分析是否存在故障。

严格按以下JSON格式输出（不要输出其他内容）：
{
    "has_fault": true/false,
    "severity": "critical" | "warning" | "info",
    "fault_type": "cpu" | "memory" | "disk" | "network" | "temperature" | "service" | "other",
    "root_cause": "根因分析（中文，简洁）",
    "confidence": 0.0~1.0,
    "affected_components": ["组件1", "组件2"],
    "recommended_solution": "建议的总体解决方案（中文）",
    "decision_steps": [
        {
            "step_number": 1,
            "action": "操作名称（中文）",
            "reasoning": "为什么需要这一步（中文，详细说明思路）",
            "command": "具体执行的命令",
            "risk_level": "low" | "medium" | "high",
            "expected_impact": "执行后的预期影响"
        }
    ],
    "alternatives": ["备选方案1", "备选方案2"]
}

分析原则：
- 故障判断标准：CPU>90%为警告，>95%为严重；内存>85%为警告，>90%为严重；磁盘>85%为警告，>95%为严重；CPU温度>75°C为警告，>85°C为严重
- 如果是正常范围，has_fault设为false，severity为info
- 每个decision_step的command必须是可以实际执行的shell命令
- rationale要详细说明你的诊断思路，帮助管理员理解你的判断
- 考虑指标之间的关联（如CPU高是否导致温度高）"""

        user_prompt = f"""请分析以下设备的状态：

设备信息：
- 名称：{device_info.get('name', 'Unknown')}
- 类型：{device_info.get('device_type', 'Unknown')}
- IP地址：{device_info.get('ip_address', 'Unknown')}
- 位置：{device_info.get('location', 'Unknown')}
- 型号：{device_info.get('manufacturer', '')} {device_info.get('model', '')}

当前指标（最新采集）：
{json.dumps(metrics, indent=2, ensure_ascii=False)}

请判断该设备是否存在故障，并给出完整的分析报告。"""

        result = await self.chat_json(
            messages=[{"role": "user", "content": user_prompt}],
            system_prompt=system_prompt,
            default={
                "has_fault": False,
                "severity": "info",
                "fault_type": "other",
                "root_cause": "",
                "confidence": 1.0,
                "affected_components": [],
                "recommended_solution": "",
                "decision_steps": [],
                "alternatives": [],
            },
            temperature=0.3,
        )
        return result

    async def process_admin_feedback(
        self,
        original_analysis: Dict[str, Any],
        admin_feedback: str,
        admin_reasoning: str,
    ) -> Dict[str, Any]:
        """处理管理员的反馈/修改意见，重新生成方案"""
        system_prompt = """你是一个服务器运维Agent。管理员看了你的故障处理建议后给出了反馈。
请根据管理员的反馈，重新生成一个修改后的操作步骤。

严格按以下JSON格式输出：
{
    "understood_feedback": "你对管理员反馈的理解（中文）",
    "revised_command": "修改后的具体执行命令",
    "revised_reasoning": "修改后的理由说明",
    "risk_reassessment": "重新评估的风险级别: low/medium/high",
    "notes": "补充说明"
}

原则：
- 完全按照管理员的意图执行，不要擅自修改
- 如果管理员给的是完整命令，直接使用
- 如果管理员给的是思路，将其转化为可执行命令
- 保留原有的安全原则"""

        user_prompt = f"""原始故障分析：
{json.dumps(original_analysis, indent=2, ensure_ascii=False)}

管理员反馈：{admin_feedback}
管理员思路：{admin_reasoning}

请根据管理员反馈，生成修改后的执行方案。"""

        result = await self.chat_json(
            messages=[{"role": "user", "content": user_prompt}],
            system_prompt=system_prompt,
            default={
                "understood_feedback": admin_feedback,
                "revised_command": admin_feedback,
                "revised_reasoning": admin_reasoning or admin_feedback,
                "risk_reassessment": "medium",
                "notes": "",
            },
            temperature=0.5,
        )
        return result

    async def generate_report_insights(
        self, report_type: str, stats: Dict[str, Any], faults: List[Dict]
    ) -> str:
        """生成报告中的AI洞察分析"""
        system_prompt = """你是一个资深的IT运维分析师，负责撰写运维报告的AI洞察部分。
请根据统计数据生成一段专业的分析洞察，语言简洁有力。

要求：
- 用中文撰写
- 2-4个要点，每个要点用一行
- 突出关键问题和趋势
- 给出具体可行的改善建议
- 如果数据正常，给出积极的评价"""

        user_prompt = f"""报告类型：{report_type}

统计数据：
{json.dumps(stats, indent=2, ensure_ascii=False)}

近期故障摘要（前10条）：
{json.dumps(faults[:10], indent=2, ensure_ascii=False) if faults else "无故障"}

请生成AI洞察分析要点："""

        return await self.chat(
            messages=[{"role": "user", "content": user_prompt}],
            system_prompt=system_prompt,
            temperature=0.5,
            max_tokens=1024,
        )

    async def chat_with_admin(
        self, context: Dict[str, Any], admin_message: str
    ) -> str:
        """管理员与Agent的对话交互"""
        system_prompt = """你是智能运维Agent，正在协助管理员处理机房设备故障。
你可以：
1. 回答关于设备状态、故障原因的问题
2. 解释你的故障分析逻辑
3. 根据管理员的指导调整方案
4. 提供技术建议

请用专业但友好的中文回复。如果管理员给了你新指令，明确表示你已理解并会执行。"""

        history = context.get("conversation_history", [])
        messages = list(history) + [{"role": "user", "content": admin_message}]

        return await self.chat(
            messages=messages,
            system_prompt=system_prompt,
            temperature=0.7,
        )

    # ==================== 内部方法 ====================

    def _fallback_response(
        self, messages: List[Dict], system_prompt: Optional[str] = None
    ) -> str:
        """LLM不可用时的回退响应"""
        last_user_msg = ""
        for m in reversed(messages):
            if m.get("role") == "user":
                last_user_msg = m.get("content", "")[:200]
                break
        logger.warning(f"[LLM] 使用回退响应模式")
        return f"[规则引擎模式] LLM暂不可用，已使用预置规则处理。问题描述: {last_user_msg}"


# 全局客户端实例
llm_client = LLMClient()
