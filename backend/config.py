"""智能运维Agent系统 - 全局配置"""
from pydantic_settings import BaseSettings
from typing import Optional
import os


class Settings(BaseSettings):
    # 应用基础配置
    APP_NAME: str = "智能运维Agent系统"
    APP_VERSION: str = "1.0.0"
    APP_HOST: str = "0.0.0.0"
    APP_PORT: int = 8000
    DEBUG: bool = True
    SECRET_KEY: str = "it-ops-agent-secret-key-change-in-production"

    # 数据库配置
    DATABASE_URL: str = "sqlite+aiosqlite:///./data/itops.db"

    # Prometheus配置
    PROMETHEUS_URL: str = "http://localhost:9090"
    PROMETHEUS_SCRAPE_INTERVAL: int = 15  # 秒

    # Grafana配置
    GRAFANA_URL: str = "http://localhost:3000"
    GRAFANA_API_KEY: Optional[str] = None

    # 监控目标配置
    MONITOR_TARGETS_FILE: str = "./config/monitor_targets.yaml"

    # 告警配置
    ALERT_CHECK_INTERVAL: int = 30  # 秒
    ALERT_RULES_FILE: str = "./config/alert_rules.yaml"

    # LLM配置
    OPENAI_API_KEY: Optional[str] = None
    OPENAI_BASE_URL: str = "https://api.openai.com/v1"
    LLM_MODEL: str = "gpt-4"
    LLM_ENABLED: bool = False
    LLM_MAX_TOKENS: int = 4096
    LLM_TEMPERATURE: float = 0.7

    # 管理员配置
    ADMIN_USERNAME: str = "admin"
    ADMIN_PASSWORD: str = "admin123"  # 生产环境请修改

    # 数据保留
    DATA_RETENTION_DAYS: int = 90

    # 报告配置
    REPORT_OUTPUT_DIR: str = "./data/reports"

    # WebSocket心跳
    WS_HEARTBEAT_INTERVAL: int = 30

    # SSH远程执行配置
    SSH_DEFAULT_PORT: int = 22
    SSH_DEFAULT_USERNAME: str = "root"
    SSH_CONNECT_TIMEOUT: int = 10
    SSH_COMMAND_TIMEOUT: int = 300          # 默认5分钟超时
    SSH_MAX_RETRIES: int = 2
    SSH_POOL_ENABLED: bool = True           # 是否启用连接池
    SSH_IDLE_TIMEOUT: int = 300             # 空闲连接5分钟断开
    SSH_COMMAND_VALIDATION: bool = True     # 是否启用命令安全校验

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"


settings = Settings()
