"""命令安全检查器 — 防止Agent执行危险操作

提供:
- 危险命令黑名单（绝对禁止执行）
- 高风险命令确认列表（需管理员二次确认）
- 设备类型相关的命令白名单
- 命令注入检测
"""
import re
from typing import Tuple, List, Dict
from dataclasses import dataclass
from loguru import logger


@dataclass
class ValidationResult:
    """命令校验结果"""
    safe: bool                # 是否安全可执行
    risk_level: str          # low / medium / high / forbidden
    reason: str              # 判定原因
    requires_confirmation: bool  # 是否需二次确认


class CommandValidator:
    """命令安全校验器"""

    # ===== 绝对禁止执行的命令 (黑名单) =====
    FORBIDDEN_PATTERNS: List[str] = [
        # 毁灭性操作
        r"\brm\s+-rf\s+/",              # rm -rf / (根目录)
        r"\brm\s+-rf\s+\*",             # rm -rf * (当前目录全部)
        r"\bdd\s+if=",                  # dd命令（磁盘操作）
        r"\bmkfs\.",                    # mkfs.* 格式化文件系统
        r"\bmke2fs\b",                  # 格式化ext文件系统
        r"\bfdisk\b",                   # 磁盘分区
        r"\bparted\b",                  # 磁盘分区
        r"\bwipefs\b",                  # 清除文件系统签名

        # 系统级危险操作
        r"\bshutdown\b",                # 关机
        r"\breboot\b",                  # 重启
        r"\bhalt\b",                    # 停机
        r"\bpoweroff\b",               # 断电
        r"\binit\s+[06]",              # init 0(关机) / init 6(重启)

        # 危险的网络/防火墙操作
        r"\biptables\s+-F\b",          # iptables -F（清空规则）
        r"\biptables\s+--flush\b",     # iptables --flush
        r"\biptables\s+-P\s+INPUT\s+DROP",  # 设置默认DROP

        # 用户/权限
        r"\bpasswd\s+root\b",          # 修改root密码
        r"\buserdel\s+-r\s+root\b",    # 删除root用户
        r"\bchmod\s+777\s+/",          # chmod 777 /

        # 内核操作
        r"echo\s+.*>\s+/proc/sys/",    # 修改内核参数（可能危险）
        r"\bmodprobe\s+-r\b",          # 卸载内核模块
        r"\binsmod\b",                  # 加载内核模块

        # 服务管理（需谨慎）
        r"\bsystemctl\s+disable\b",     # 禁用服务
        r"\bsystemctl\s+mask\b",        # mask服务
    ]

    # ===== 高风险命令 (需二次确认) =====
    HIGH_RISK_PATTERNS: List[str] = [
        r"\bkill\s+-9\b",              # kill -9 强制杀进程
        r"\bpkill\b",                   # pkill
        r"\bkillall\b",                 # killall
        r"\brm\s+-rf\b",               # 普通 rm -rf
        r"\bchown\s+-R\b",             # 递归修改所有者
        r"\bchmod\s+-R\b",             # 递归修改权限
        r"\biptables\b",               # 任何iptables操作
        r"\bfirewall-cmd\b",           # firewall操作
        r"\bufw\b",                     # ufw操作
        r"\bsystemctl\s+stop\b",       # 停止服务
        r"\bsystemctl\s+restart\b",    # 重启服务
        r"\bservice\s+.*\s+stop\b",    # service stop
        r"\bdocker\s+(rm|stop|kill)",  # docker危险操作
        r"\bkubectl\s+delete\b",       # k8s删除资源
        r"\bmysql\b.*DROP",            # SQL DROP操作
        r"\bmysql\b.*TRUNCATE",        # SQL TRUNCATE
        r"\bdropdb\b",                  # PostgreSQL删除数据库
    ]

    # ===== 设备类型白名单（推荐的安全命令） =====
    DEVICE_SAFE_COMMANDS: Dict[str, List[str]] = {
        "server": [
            r"\btop\b", r"\bhtop\b", r"\bps\b", r"\bfree\b", r"\bdf\b",
            r"\bdu\b", r"\biostat\b", r"\bvmstat\b", r"\bnetstat\b",
            r"\bss\b", r"\blsof\b", r"\bdmesg\b", r"\btail\b", r"\bcat\b",
            r"\bhead\b", r"\bgrep\b", r"\bfind\b", r"\bls\b",
            r"\bsystemctl\s+status\b", r"\bsystemctl\s+start\b",
            r"\bsystemctl\s+reload\b", r"\bjournalctl\b",
            r"\bdocker\s+(ps|logs|stats|inspect|info)\b",
            r"\bnginx\s+-t\b", r"\bnginx\s+-s\s+reload\b",
            r"\bnginx\s+-s\s+quit\b",
        ],
        "switch": [
            r"\bshow\b", r"\bping\b", r"\btraceroute\b",
        ],
        "router": [
            r"\bshow\b", r"\bping\b", r"\btraceroute\b",
        ],
        "firewall": [
            r"\bshow\b", r"\bping\b",
        ],
        "storage": [
            r"\bdf\b", r"\bdu\b", r"\bshow\b", r"\bstats\b",
        ],
    }

    # ===== 命令注入检测 =====
    INJECTION_PATTERNS: List[str] = [
        r"[;&|`$]",              # 命令链分隔符
        r"\$\(.*\)",             # 命令替换 $(...)
        r"`[^`]+`",              # 反引号命令替换
        r"\${.*}",               # 变量替换
        r"<<<",                   # here-string
        r">/dev/",               # 重定向到设备
    ]

    def validate(
        self,
        command: str,
        device_type: str = "server",
        admin_approved: bool = False
    ) -> ValidationResult:
        """校验命令安全性

        Args:
            command: 要执行的命令
            device_type: 设备类型（用于白名单匹配）
            admin_approved: 是否已经管理员审批通过

        Returns:
            ValidationResult 校验结果
        """
        cmd_clean = command.strip()

        # 1. 注入检测
        for pattern in self.INJECTION_PATTERNS:
            if re.search(pattern, cmd_clean):
                # 但管道(pipeline)是合法的shell操作
                # 只禁止危险的注入模式
                dangerous_injections = [
                    r"`[^`]+`",      # 反引号
                    r"\$\(.*\)",     # $()命令替换
                    r">/dev/",       # 重定向到设备
                    r"<<<",           # here-string
                ]
                for inj in dangerous_injections:
                    if re.search(inj, cmd_clean):
                        return ValidationResult(
                            safe=False,
                            risk_level="forbidden",
                            reason=f"检测到命令注入模式: {pattern}",
                            requires_confirmation=True
                        )

        # 2. 绝对禁止命令检查
        for pattern in self.FORBIDDEN_PATTERNS:
            if re.search(pattern, cmd_clean, re.IGNORECASE):
                return ValidationResult(
                    safe=False,
                    risk_level="forbidden",
                    reason=f"命令包含被禁止的操作: {pattern}",
                    requires_confirmation=True
                )

        # 3. 高风险命令检查
        is_high_risk = False
        high_risk_matched = []
        for pattern in self.HIGH_RISK_PATTERNS:
            if re.search(pattern, cmd_clean, re.IGNORECASE):
                is_high_risk = True
                high_risk_matched.append(pattern)

        if is_high_risk and not admin_approved:
            return ValidationResult(
                safe=False,
                risk_level="high",
                reason=f"高风险命令，需管理员确认: {', '.join(high_risk_matched)}",
                requires_confirmation=True
            )

        # 4. 设备类型白名单建议（非强制）
        safe_commands = self.DEVICE_SAFE_COMMANDS.get(device_type, [])
        in_whitelist = any(re.search(p, cmd_clean, re.IGNORECASE) for p in safe_commands)

        # 5. 通过校验
        risk = "medium" if is_high_risk else ("low" if in_whitelist else "medium")
        return ValidationResult(
            safe=True,
            risk_level=risk,
            reason=f"校验通过{' (白名单命令)' if in_whitelist else ''}{' (管理员已批准高风险操作)' if is_high_risk and admin_approved else ''}",
            requires_confirmation=False
        )

    def quick_check(self, command: str) -> Tuple[bool, str]:
        """快速检查（返回 是否安全, 原因）"""
        result = self.validate(command)
        return result.safe, result.reason


# 全局单例
command_validator = CommandValidator()
