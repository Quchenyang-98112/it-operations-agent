# 智能运维Agent系统 (IT Operations Agent)

> 对服务器机房设备集智能监控、智能故障处理、智能报告的智能运维Agent系统

## 系统架构

```
┌─────────────────────────────────────────────────────────────────┐
│                     管理员 (Web Dashboard)                        │
│         审批Agent方案 / 反馈自定义方案 / 查看报告                    │
└──────────────┬──────────────────────────────────────────────────┘
               │ WebSocket (实时) + REST API
┌──────────────▼──────────────────────────────────────────────────┐
│                  智能运维Agent系统 (FastAPI)                       │
│  ┌──────────────┐ ┌──────────────┐ ┌──────────────────────────┐ │
│  │  监控采集模块  │ │  Agent引擎   │ │      报告服务             │ │
│  │  - 指标轮询   │ │ - 故障检测   │ │  - 日报/周报/月报         │ │
│  │  - 数据存储   │ │ - 根因分析   │ │  - 故障分析报告           │ │
│  │  - 告警触发   │ │ - 方案生成   │ │  - 自动定时生成           │ │
│  └──────┬───────┘ └──────┬───────┘ └──────────────────────────┘ │
│         │                │                                       │
│         │    ┌───────────▼──────────┐                            │
│         │    │   审批工作流引擎      │                            │
│         │    │ 每一步 → 管理员审批   │                            │
│         │    │ 批准/拒绝/修改方案    │                            │
│         │    └──────────────────────┘                            │
└─────────┼───────────────────────────────────────────────────────┘
          │
    ┌─────▼─────┐     ┌──────────────┐     ┌──────────────┐
    │ Prometheus │────▶│   Grafana    │     │ Node Exporter│
    │ 指标采集   │     │ 可视化仪表盘  │     │ 服务器指标    │
    └───────────┘     └──────────────┘     └──────────────┘
```

## 核心功能

### 1. 智能监控
- **多维度指标采集**: CPU、内存、磁盘、网络、温度、服务状态
- **Prometheus集成**: 通过Prometheus采集、存储、查询指标
- **自定义告警规则**: CPU>90%、内存>85%、磁盘>85%、节点下线等
- **实时Dashboard**: Web实时展示设备状态和指标

### 2. 智能故障处理（核心特色）
- **自动检测**: Agent自动分析指标，识别CPU/内存/磁盘/网络/服务等故障
- **根因分析**: 生成详细分析报告，包含置信度评分
- **方案生成**: 分步骤生成解决方案，每步包含执行的命令和预期影响
- **安全审批**: **每一步操作都必须经过管理员审批**

#### 管理员审批流程
```
故障检测 → Agent分析 → 生成多步方案 → 第1步:提交审批
                                      ├─ 管理员批准 → Agent执行
                                      ├─ 管理员拒绝 → 记录反馈，终止后续步骤
                                      └─ 管理员修改 → 按管理员方案执行
                                    → 第2步:提交审批
                                    → ... (重复直到完成)
```

### 3. 智能报告
- **日报**: 自动每日生成，包含当日故障统计、设备概览、操作日志
- **周报**: 每周一生成，含趋势分析、故障分类、改善建议
- **月报**: 月度汇总统计
- **故障报告**: 专项故障分析报告

## 项目结构

```
iT_Operations/
├── backend/                    # 后端服务
│   ├── main.py                 # FastAPI主入口 + WebSocket
│   ├── config.py               # 全局配置
│   ├── models.py               # 数据模型(ORM)
│   ├── agent_engine.py         # Agent核心引擎(故障检测/处理/审批)
│   ├── api_routes.py           # REST API路由
│   ├── monitoring_service.py   # 监控采集服务
│   ├── report_service.py       # 报告生成服务
│   ├── seed_data.py            # 演示数据初始化
│   ├── .env                    # 环境变量配置
│   └── .env.example            # 配置模板
├── frontend/
│   └── index.html              # Web Dashboard (单文件)
├── prometheus/
│   ├── prometheus.yml          # Prometheus配置
│   └── alert_rules.yml         # 告警规则
├── grafana/
│   └── dashboard-itops.json    # Grafana仪表盘
├── config/
│   └── monitor_targets.yaml    # 监控目标配置
├── deploy/
│   ├── install_linux.sh        # Linux部署脚本
│   └── install_windows.ps1     # Windows部署脚本
├── requirements.txt            # Python依赖
└── start_dev.bat               # 一键开发启动
```

## 快速开始

### 前置要求
- Python 3.9+
- (可选) Prometheus 2.x
- (可选) Grafana 10.x
- (可选) Node Exporter (被监控服务器)

### Windows 开发环境

```bash
# 1. 安装Python依赖
pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple

# 2. 初始化演示数据
cd backend
python seed_data.py

# 3. 启动Agent系统
python main.py

# 或者一步启动
双击 start_dev.bat
```

访问:
- Agent Dashboard: http://localhost:8000
- API文档: http://localhost:8000/api/docs
- API接口: http://localhost:8000/api/v1/

### Linux 服务器部署

```bash
# 1. 复制项目到服务器
scp -r iT_Operations/ user@server:/opt/itops-agent

# 2. 运行部署脚本
cd /opt/itops-agent
chmod +x deploy/install_linux.sh
sudo ./deploy/install_linux.sh

# 3. 启动服务
sudo systemctl start itops-agent
```

## API 核心接口

### 设备管理
| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/v1/devices` | 设备列表 |
| POST | `/api/v1/devices` | 添加设备 |
| GET | `/api/v1/devices/{id}` | 设备详情 |
| PUT | `/api/v1/devices/{id}` | 更新设备 |
| DELETE | `/api/v1/devices/{id}` | 删除设备 |

### 故障管理
| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/v1/faults` | 故障列表(支持筛选) |
| GET | `/api/v1/faults/{id}` | 故障详情(含审批记录) |
| GET | `/api/v1/faults/{id}/timeline` | 故障处理时间线 |

### 审批中心（核心交互API）
| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/v1/approvals/pending` | 待审批列表 |
| GET | `/api/v1/approvals/{id}` | 审批详情 |
| **POST** | **`/api/v1/approvals/respond`** | **管理员响应审批** |

**审批响应请求体:**
```json
{
  "approval_id": 1,
  "decision": "approve",       // approve / reject / modify
  "feedback": "同意执行",       // 管理员反馈
  "reasoning": "方案合理",      // 审批理由(拒绝/修改时必填)
  "admin_action": "ssh ..."    // 修改时必填：管理员指定的替代命令
}
```

### 报告
| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/v1/reports` | 报告列表 |
| POST | `/api/v1/reports/generate` | 生成报告 |
| GET | `/api/v1/reports/{id}` | 报告详情 |

### Dashboard统计
| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/v1/dashboard/stats` | 仪表盘统计数据 |

### 系统监控
| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/v1/metrics` | Prometheus指标端点 |
| GET | `/api/v1/logs` | 系统日志 |
| POST | `/api/v1/metrics/submit` | 提交设备指标 |

## 工作流程示例

### 典型故障处理流程

```
1. Node Exporter 上报指标: CPU使用率 98%
2. Prometheus 触发告警: CriticalCPUUsage
3. Agent 监控服务轮询检测到指标异常
4. Agent 分析引擎生成方案:
   步骤1: ssh检查高CPU进程 (风险: 低)
   步骤2: 分析进程列表 (风险: 低)  
   步骤3: 终止异常进程或通知扩容 (风险: 高)

5. 【审批步骤1】Agent向管理员推送:
   "设备 XX 的CPU使用率达98%，建议执行: ssh 192.168.1.101 'top -bn1 | head -20'
    理由: 需确定哪个进程导致CPU飙升"

6. 管理员可以选择:
   ✅ 批准 → Agent执行步骤1
   ✏️ 修改 → 管理员输入自己的命令，Agent按此执行
   ❌ 拒绝 → 记录拒绝原因，Agent停止后续步骤

7. 按步骤1的结果，Agent提交步骤2的审批...
8. 故障解决后，Agent更新状态并通知管理员
```

## Prometheus + Grafana 集成

### 配置Prometheus数据源

1. 启动Prometheus: `prometheus --config.file=prometheus/prometheus.yml`
2. 访问 Prometheus: http://localhost:9090
3. Agent指标自动暴露在: http://localhost:8000/api/v1/metrics

### 配置Grafana仪表盘

1. 启动Grafana: 访问 http://localhost:3000 (默认 admin/admin)
2. 添加数据源 → Prometheus → URL: http://localhost:9090
3. 导入仪表盘: Dashboard → Import → 上传 `grafana/dashboard-itops.json`

## 安全建议

1. **修改默认密码**: 编辑 `backend/.env` 中的 `SECRET_KEY` 和 `ADMIN_PASSWORD`
2. **网络隔离**: 限制Agent API端口仅内网可访问
3. **HTTPS**: 生产环境使用Nginx反向代理并启用HTTPS
4. **日志审计**: 所有操作记录在 `data/logs/` 目录下

## 扩展建议

1. **SSH执行**: 在 `agent_engine.py` 的 `_execute_approved_action` 方法中实现真实的SSH远程执行
2. **LLM增强**: 设置 `LLM_ENABLED=true` 并配置OpenAI API Key，Agent可使用GPT进行更智能的故障分析
3. **邮件/钉钉通知**: 可在故障检测或审批请求时集成通知推送
4. **更多监控指标**: 扩展 `monitoring_service.py` 中的指标采集逻辑
