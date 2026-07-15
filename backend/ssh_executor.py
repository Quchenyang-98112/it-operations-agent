"""SSH执行器 — 真正连接服务器执行运维命令

使用 asyncssh 实现异步SSH连接和执行，支持：
- 连接池管理（复用连接，自动重连）
- 命令执行（超时控制、实时流式输出）
- Sudo提权
- 健康检查
- 回滚操作记录
"""
import asyncio
import asyncssh
from datetime import datetime
from typing import Optional, Dict, Any, AsyncGenerator, List, Tuple
from dataclasses import dataclass, field
from loguru import logger


@dataclass
class SSHConnectionConfig:
    """SSH连接配置"""
    host: str
    port: int = 22
    username: str = "root"
    password: Optional[str] = None
    key_path: Optional[str] = None
    connect_timeout: int = 10
    command_timeout: int = 300  # 默认5分钟超时
    max_retries: int = 2
    retry_delay: float = 1.0


@dataclass
class CommandResult:
    """命令执行结果"""
    command: str
    exit_code: int
    stdout: str
    stderr: str
    success: bool
    duration_ms: float
    executed_at: str
    host: str
    error: Optional[str] = None


@dataclass
class RollbackAction:
    """回滚操作记录"""
    command: str           # 已执行的原始命令
    rollback_command: str  # 回滚命令
    executed: bool = False
    result: Optional[CommandResult] = None


class SSHConnectionPool:
    """SSH连接池 — 按host:port维护连接"""

    def __init__(self):
        self._connections: Dict[str, asyncssh.SSHClientConnection] = {}
        self._locks: Dict[str, asyncio.Lock] = {}
        self._last_used: Dict[str, datetime] = {}
        self._cooldown_seconds: int = 300  # 空闲5分钟断开

    def _key(self, config: SSHConnectionConfig) -> str:
        return f"{config.host}:{config.port}:{config.username}"

    async def get_connection(self, config: SSHConnectionConfig) -> asyncssh.SSHClientConnection:
        """获取或创建SSH连接"""
        key = self._key(config)

        # 如果连接存在且活跃，复用
        if key in self._connections:
            conn = self._connections[key]
            if not conn.is_closed():
                self._last_used[key] = datetime.now()
                return conn
            else:
                del self._connections[key]

        # 创建新连接
        if key not in self._locks:
            self._locks[key] = asyncio.Lock()

        async with self._locks[key]:
            # 双重检查
            if key in self._connections and not self._connections[key].is_closed():
                return self._connections[key]

            # 构建认证参数
            connect_kwargs = {
                "host": config.host,
                "port": config.port,
                "username": config.username,
                "known_hosts": None,  # 生产环境应配置known_hosts
                "connect_timeout": config.connect_timeout,
            }

            if config.key_path:
                connect_kwargs["client_keys"] = [config.key_path]
            elif config.password:
                connect_kwargs["password"] = config.password
            else:
                raise ValueError("必须提供 password 或 key_path")

            conn = await asyncssh.connect(**connect_kwargs)
            self._connections[key] = conn
            self._last_used[key] = datetime.now()
            logger.info(f"[SSH] 新连接建立: {config.host}:{config.port} (用户: {config.username})")
            return conn

    async def close_idle_connections(self):
        """关闭空闲连接"""
        now = datetime.now()
        for key in list(self._connections.keys()):
            last = self._last_used.get(key)
            if last and (now - last).total_seconds() > self._cooldown_seconds:
                conn = self._connections.pop(key)
                try:
                    conn.close()
                    await conn.wait_closed()
                except Exception:
                    pass
                self._last_used.pop(key, None)
                logger.debug(f"[SSH] 关闭空闲连接: {key}")

    async def close_all(self):
        """关闭所有连接"""
        for key, conn in list(self._connections.items()):
            try:
                conn.close()
                await conn.wait_closed()
            except Exception:
                pass
        self._connections.clear()
        self._last_used.clear()
        logger.info("[SSH] 所有连接已关闭")


class SSHExecutor:
    """SSH命令执行器 — 真正在目标服务器上执行运维命令"""

    def __init__(self):
        self.pool = SSHConnectionPool()
        self.rollback_stack: Dict[int, List[RollbackAction]] = {}  # fault_id -> rollback列表

    # ==================== 核心执行 ====================

    async def execute(
        self,
        config: SSHConnectionConfig,
        command: str,
        timeout: Optional[int] = None,
        use_sudo: bool = False,
        stream_output: bool = False,
    ) -> CommandResult:
        """在远程服务器上执行命令

        Args:
            config: SSH连接配置
            command: 要执行的命令
            timeout: 超时秒数（覆盖config默认值）
            use_sudo: 是否使用sudo提权
            stream_output: 是否流式输出（适合长时间命令）

        Returns:
            CommandResult 包含exit_code, stdout, stderr等
        """
        start_time = datetime.now()
        effective_timeout = timeout or config.command_timeout

        # sudo包装
        actual_command = f"sudo {command}" if use_sudo else command
        logger.info(f"[SSH] 执行命令 @ {config.host}: {actual_command[:120]}")

        for attempt in range(config.max_retries + 1):
            try:
                conn = await self.pool.get_connection(config)
                result = await asyncio.wait_for(
                    conn.run(actual_command, check=False),
                    timeout=effective_timeout
                )

                duration = (datetime.now() - start_time).total_seconds() * 1000

                cmd_result = CommandResult(
                    command=command,
                    exit_code=result.exit_status if result.exit_status is not None else -1,
                    stdout=result.stdout.strip() if result.stdout else "",
                    stderr=result.stderr.strip() if result.stderr else "",
                    success=(result.exit_status == 0),
                    duration_ms=duration,
                    executed_at=start_time.isoformat(),
                    host=config.host,
                )

                status = "✓ 成功" if cmd_result.success else f"✗ 失败(exit={cmd_result.exit_code})"
                logger.info(f"[SSH] {status} @ {config.host}: {command[:80]} ({duration:.0f}ms)")

                return cmd_result

            except asyncio.TimeoutError:
                logger.error(f"[SSH] 命令超时({effective_timeout}s) @ {config.host}: {command[:80]}")
                if attempt < config.max_retries:
                    logger.info(f"[SSH] 重试 {attempt + 1}/{config.max_retries}...")
                    await asyncio.sleep(config.retry_delay)
                    continue
                return CommandResult(
                    command=command,
                    exit_code=-1,
                    stdout="",
                    stderr="",
                    success=False,
                    duration_ms=(datetime.now() - start_time).total_seconds() * 1000,
                    executed_at=start_time.isoformat(),
                    host=config.host,
                    error=f"命令执行超时(>{effective_timeout}秒)"
                )

            except (asyncssh.Error, ConnectionError, OSError) as e:
                logger.error(f"[SSH] 连接错误 @ {config.host}: {e}")

                # 清理失效连接
                key = self.pool._key(config)
                self.pool._connections.pop(key, None)

                if attempt < config.max_retries:
                    logger.info(f"[SSH] 重试 {attempt + 1}/{config.max_retries}...")
                    await asyncio.sleep(config.retry_delay)
                    continue

                return CommandResult(
                    command=command,
                    exit_code=-1,
                    stdout="",
                    stderr=str(e),
                    success=False,
                    duration_ms=(datetime.now() - start_time).total_seconds() * 1000,
                    executed_at=start_time.isoformat(),
                    host=config.host,
                    error=str(e)
                )

    # ==================== 流式执行 ====================

    async def execute_streaming(
        self,
        config: SSHConnectionConfig,
        command: str,
        use_sudo: bool = False,
    ) -> AsyncGenerator[str, None]:
        """流式执行命令，实时yield stdout/stderr输出

        适合长时间运行的命令，配合WebSocket实时推送
        """
        actual_command = f"sudo {command}" if use_sudo else command
        logger.info(f"[SSH:STREAM] 执行命令 @ {config.host}: {actual_command[:120]}")

        try:
            conn = await self.pool.get_connection(config)
            async with conn.create_process(actual_command) as process:
                async for line in process.stdout:
                    yield f"[stdout] {line.rstrip()}"
                async for line in process.stderr:
                    yield f"[stderr] {line.rstrip()}"

                await process.wait()
                yield f"[exit:{process.exit_status}]"

        except Exception as e:
            yield f"[error] {str(e)}"

    # ==================== 健康检查 ====================

    async def check_connection(self, config: SSHConnectionConfig) -> Dict[str, Any]:
        """测试SSH连接是否可达"""
        try:
            result = await self.execute(
                config,
                "echo 'OK' && hostname && uptime",
                timeout=15
            )
            return {
                "reachable": result.success,
                "hostname": result.stdout.split('\n')[0] if result.stdout else "unknown",
                "uptime": result.stdout.split('\n')[2] if result.stdout and len(result.stdout.split('\n')) > 2 else "",
                "latency_ms": result.duration_ms,
                "error": result.error
            }
        except Exception as e:
            return {"reachable": False, "error": str(e)}

    async def get_system_info(self, config: SSHConnectionConfig) -> Dict[str, Any]:
        """获取远程服务器基本信息"""
        commands = {
            "hostname": "hostname",
            "os": "cat /etc/os-release 2>/dev/null | head -3",
            "cpu": "nproc",
            "memory": "free -h | grep Mem",
            "disk": "df -h / | tail -1",
            "kernel": "uname -r",
            "uptime": "uptime -p",
        }

        info = {}
        for key, cmd in commands.items():
            result = await self.execute(config, cmd, timeout=10)
            info[key] = result.stdout if result.success else f"ERROR: {result.error}"

        return info

    # ==================== 回滚机制 ====================

    def begin_rollback_session(self, fault_id: int):
        """开始回滚会话"""
        self.rollback_stack[fault_id] = []
        logger.info(f"[SSH:回滚] 故障 #{fault_id} 开始回滚会话")

    def add_rollback_action(self, fault_id: int, command: str, rollback_command: str):
        """注册回滚操作"""
        if fault_id not in self.rollback_stack:
            self.rollback_stack[fault_id] = []
        self.rollback_stack[fault_id].append(RollbackAction(
            command=command,
            rollback_command=rollback_command
        ))

    async def rollback(self, fault_id: int, config: SSHConnectionConfig) -> List[CommandResult]:
        """执行回滚 — 按注册顺序逆序执行回滚命令"""
        if fault_id not in self.rollback_stack:
            logger.warning(f"[SSH:回滚] 故障 #{fault_id} 无回滚记录")
            return []

        results = []
        actions = self.rollback_stack[fault_id]

        for action in reversed(actions):  # 逆序回滚
            logger.warning(f"[SSH:回滚] 执行回滚命令: {action.rollback_command[:100]}")
            result = await self.execute(config, action.rollback_command)
            action.executed = True
            action.result = result
            results.append(result)

        self.rollback_stack.pop(fault_id, None)
        return results

    def get_rollback_actions(self, fault_id: int) -> List[Dict[str, Any]]:
        """获取回滚操作列表（用于前端展示）"""
        actions = self.rollback_stack.get(fault_id, [])
        return [
            {
                "command": a.command,
                "rollback_command": a.rollback_command,
                "executed": a.executed,
                "success": a.result.success if a.result else None
            }
            for a in actions
        ]

    # ==================== 生命周期 ====================

    async def cleanup(self):
        """清理所有连接"""
        await self.pool.close_all()

    async def start_idle_cleaner(self, interval: int = 60):
        """启动空闲连接清理任务"""
        while True:
            await asyncio.sleep(interval)
            await self.pool.close_idle_connections()


# ==================== 全局单例 ====================

ssh_executor = SSHExecutor()
