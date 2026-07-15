#!/bin/bash
# ============================================
# 智能运维Agent系统 - Linux部署脚本
# 在服务器上直接部署 (无Docker/K8S)
# ============================================

set -e

echo "========================================="
echo "  智能运维Agent系统 - Linux部署"
echo "========================================="

# 颜色输出
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

PROJECT_DIR="/opt/itops-agent"
PYTHON_BIN="python3"
VENV_DIR="${PROJECT_DIR}/venv"
PROMETHEUS_VERSION="2.48.1"
GRAFANA_VERSION="10.2.2"
NODE_EXPORTER_VERSION="1.7.0"

# ==================== 系统检查 ====================
echo -e "${YELLOW}[1/8] 检查系统环境...${NC}"

# 检查Python
if ! command -v $PYTHON_BIN &> /dev/null; then
    echo -e "${RED}错误: 未找到Python3，请先安装Python3.9+${NC}"
    echo "Ubuntu/Debian: sudo apt install python3 python3-pip python3-venv"
    echo "CentOS/RHEL: sudo yum install python3 python3-pip"
    exit 1
fi

PYTHON_VER=$($PYTHON_BIN --version | cut -d' ' -f2)
echo -e "${GREEN}Python版本: ${PYTHON_VER}${NC}"

# 检查系统
if [ -f /etc/os-release ]; then
    . /etc/os-release
    OS=$ID
else
    OS="unknown"
fi
echo -e "${GREEN}操作系统: ${OS}${NC}"

# ==================== 创建目录结构 ====================
echo -e "${YELLOW}[2/8] 创建项目目录...${NC}"
sudo mkdir -p ${PROJECT_DIR}/{backend,frontend,prometheus,grafana,config,data/{logs,reports},deploy}
sudo chown -R $USER:$USER ${PROJECT_DIR}

# ==================== 安装Python依赖 ====================
echo -e "${YELLOW}[3/8] 创建Python虚拟环境并安装依赖...${NC}"
cd ${PROJECT_DIR}

# 创建虚拟环境
$PYTHON_BIN -m venv ${VENV_DIR}
source ${VENV_DIR}/bin/activate

# 升级pip
pip install --upgrade pip

# 安装依赖
if [ -f requirements.txt ]; then
    pip install -r requirements.txt
else
    echo -e "${RED}警告: 未找到requirements.txt，请先将项目文件复制到${PROJECT_DIR}${NC}"
fi

deactivate

echo -e "${GREEN}Python依赖安装完成${NC}"

# ==================== 安装Node Exporter ====================
echo -e "${YELLOW}[4/8] 安装Node Exporter (系统指标采集器)...${NC}"
cd /tmp

NODE_EXPORTER_URL="https://github.com/prometheus/node_exporter/releases/download/v${NODE_EXPORTER_VERSION}/node_exporter-${NODE_EXPORTER_VERSION}.linux-amd64.tar.gz"

if ! command -v node_exporter &> /dev/null; then
    wget -q ${NODE_EXPORTER_URL} || curl -sOL ${NODE_EXPORTER_URL}
    tar xzf node_exporter-${NODE_EXPORTER_VERSION}.linux-amd64.tar.gz
    sudo cp node_exporter-${NODE_EXPORTER_VERSION}.linux-amd64/node_exporter /usr/local/bin/
    rm -rf node_exporter-${NODE_EXPORTER_VERSION}*
    
    # 创建systemd服务
    sudo tee /etc/systemd/system/node_exporter.service > /dev/null << EOF
[Unit]
Description=Node Exporter
After=network.target

[Service]
Type=simple
User=nobody
ExecStart=/usr/local/bin/node_exporter \\
    --collector.systemd \\
    --collector.processes \\
    --web.listen-address=:9100

[Install]
WantedBy=multi-user.target
EOF

    sudo systemctl daemon-reload
    sudo systemctl enable node_exporter
    sudo systemctl start node_exporter
    
    echo -e "${GREEN}Node Exporter 已安装并启动 (端口: 9100)${NC}"
else
    echo -e "${GREEN}Node Exporter 已存在${NC}"
fi

# ==================== 安装Prometheus ====================
echo -e "${YELLOW}[5/8] 安装Prometheus...${NC}"

if ! command -v prometheus &> /dev/null; then
    cd /tmp
    PROM_URL="https://github.com/prometheus/prometheus/releases/download/v${PROMETHEUS_VERSION}/prometheus-${PROMETHEUS_VERSION}.linux-amd64.tar.gz"
    
    wget -q ${PROM_URL} || curl -sOL ${PROM_URL}
    tar xzf prometheus-${PROMETHEUS_VERSION}.linux-amd64.tar.gz
    sudo cp prometheus-${PROMETHEUS_VERSION}.linux-amd64/{prometheus,promtool} /usr/local/bin/
    sudo mkdir -p /etc/prometheus /var/lib/prometheus
    
    # 复制配置文件
    if [ -f ${PROJECT_DIR}/prometheus/prometheus.yml ]; then
        sudo cp ${PROJECT_DIR}/prometheus/prometheus.yml /etc/prometheus/
        sudo cp ${PROJECT_DIR}/prometheus/alert_rules.yml /etc/prometheus/
    fi
    
    rm -rf prometheus-${PROMETHEUS_VERSION}*
    
    # 创建systemd服务
    sudo tee /etc/systemd/system/prometheus.service > /dev/null << EOF
[Unit]
Description=Prometheus Monitoring
After=network.target

[Service]
Type=simple
User=nobody
ExecStart=/usr/local/bin/prometheus \\
    --config.file=/etc/prometheus/prometheus.yml \\
    --storage.tsdb.path=/var/lib/prometheus \\
    --web.listen-address=:9090 \\
    --web.enable-lifecycle

[Install]
WantedBy=multi-user.target
EOF

    sudo systemctl daemon-reload
    sudo systemctl enable prometheus
    sudo systemctl start prometheus
    
    echo -e "${GREEN}Prometheus 已安装并启动 (端口: 9090)${NC}"
else
    echo -e "${GREEN}Prometheus 已存在${NC}"
fi

# ==================== 安装Grafana ====================
echo -e "${YELLOW}[6/8] 安装Grafana...${NC}"

if ! command -v grafana-server &> /dev/null; then
    if [[ "$OS" == "ubuntu" || "$OS" == "debian" ]]; then
        sudo apt-get install -y software-properties-common wget
        sudo wget -q -O /usr/share/keyrings/grafana.key https://apt.grafana.com/gpg.key
        echo "deb [signed-by=/usr/share/keyrings/grafana.key] https://apt.grafana.com stable main" | sudo tee /etc/apt/sources.list.d/grafana.list
        sudo apt-get update
        sudo apt-get install -y grafana
    elif [[ "$OS" == "centos" || "$OS" == "rhel" || "$OS" == "fedora" ]]; then
        sudo tee /etc/yum.repos.d/grafana.repo > /dev/null << EOF
[grafana]
name=grafana
baseurl=https://rpm.grafana.com
repo_gpgcheck=1
enabled=1
gpgcheck=1
gpgkey=https://rpm.grafana.com/gpg.key
sslverify=1
sslcacert=/etc/pki/tls/certs/ca-bundle.crt
EOF
        sudo yum install -y grafana
    else
        # 通用二进制安装
        cd /tmp
        GF_URL="https://dl.grafana.com/oss/release/grafana-${GRAFANA_VERSION}.linux-amd64.tar.gz"
        wget -q ${GF_URL} || curl -sOL ${GF_URL}
        tar -zxvf grafana-${GRAFANA_VERSION}.linux-amd64.tar.gz
        sudo cp -r grafana-v${GRAFANA_VERSION} /usr/share/grafana
        sudo ln -sf /usr/share/grafana/bin/grafana-server /usr/local/bin/grafana-server
        rm -rf grafana-${GRAFANA_VERSION}*
    fi
    
    sudo systemctl daemon-reload
    sudo systemctl enable grafana-server
    sudo systemctl start grafana-server
    
    echo -e "${GREEN}Grafana 已安装并启动 (端口: 3000, 默认账号: admin/admin)${NC}"
else
    echo -e "${GREEN}Grafana 已存在${NC}"
fi

# ==================== 部署Agent系统 ====================
echo -e "${YELLOW}[7/8] 部署智能运维Agent系统...${NC}"

# 创建systemd服务
sudo tee /etc/systemd/system/itops-agent.service > /dev/null << EOF
[Unit]
Description=智能运维Agent系统
After=network.target prometheus.service

[Service]
Type=simple
User=$USER
WorkingDirectory=${PROJECT_DIR}/backend
Environment="PATH=${VENV_DIR}/bin:/usr/local/bin:/usr/bin:/bin"
Environment="PYTHONUNBUFFERED=1"
ExecStart=${VENV_DIR}/bin/python ${PROJECT_DIR}/backend/main.py
Restart=always
RestartSec=10
StandardOutput=append:${PROJECT_DIR}/data/logs/agent.log
StandardError=append:${PROJECT_DIR}/data/logs/agent_error.log

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable itops-agent

echo -e "${GREEN}Agent系统服务已创建${NC}"

# ==================== 复制项目文件 ====================
echo -e "${YELLOW}[8/8] 项目文件说明...${NC}"

echo ""
echo -e "${GREEN}=========================================${NC}"
echo -e "${GREEN}  部署完成!${NC}"
echo -e "${GREEN}=========================================${NC}"
echo ""
echo "服务端口:"
echo "  - Agent系统 WebUI:  http://$(hostname -I | awk '{print $1}'):8000"
echo "  - Prometheus:        http://$(hostname -I | awk '{print $1}'):9090"
echo "  - Grafana:           http://$(hostname -I | awk '{print $1}'):3000"
echo "  - Node Exporter:     http://$(hostname -I | awk '{print $1}'):9100/metrics"
echo ""
echo "管理命令:"
echo "  sudo systemctl start itops-agent        # 启动Agent"
echo "  sudo systemctl stop itops-agent         # 停止Agent"
echo "  sudo systemctl restart itops-agent      # 重启Agent"
echo "  sudo systemctl status itops-agent       # 查看状态"
echo "  sudo journalctl -u itops-agent -f       # 查看日志"
echo ""
echo "初始配置:"
echo "  1. 编辑 ${PROJECT_DIR}/backend/.env 配置管理员密码"
echo "  2. 编辑 ${PROJECT_DIR}/config/monitor_targets.yaml 配置监控目标"
echo "  3. 编辑 /etc/prometheus/prometheus.yml 添加node_exporter目标"
echo "  4. 访问Grafana http://$(hostname -I | awk '{print $1}'):3000 (admin/admin)"
echo "     添加Prometheus数据源 http://localhost:9090"
echo "     导入仪表盘: ${PROJECT_DIR}/grafana/dashboard-itops.json"
echo ""
echo "启动Agent:"
echo "  sudo systemctl start itops-agent"
echo ""
echo -e "${YELLOW}注意: 首次使用请修改 ${PROJECT_DIR}/backend/.env 中的密码${NC}"
