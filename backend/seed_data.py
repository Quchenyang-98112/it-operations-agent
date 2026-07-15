"""种子数据 - 初始化演示设备"""
from datetime import datetime
from models import init_db, SessionLocal, Device, SystemLog


def seed_devices():
    """添加演示设备"""
    init_db()
    db = SessionLocal()
    
    try:
        # 检查是否已有数据
        existing = db.query(Device).count()
        if existing > 0:
            print(f"已有 {existing} 台设备，跳过种子数据")
            return
        
        demo_devices = [
            Device(
                name="核心Web服务器-01",
                device_type="server",
                ip_address="192.168.1.101",
                location="A机房-3号机柜-01",
                manufacturer="Dell",
                model="PowerEdge R750",
                metrics_endpoint="http://192.168.1.101:9100/metrics",
                ssh_port=22, ssh_username="root", ssh_enabled=False,
                tags={"role": "web", "env": "production"},
                is_active=True
            ),
            Device(
                name="核心Web服务器-02",
                device_type="server",
                ip_address="192.168.1.102",
                location="A机房-3号机柜-02",
                manufacturer="Dell",
                model="PowerEdge R750",
                metrics_endpoint="http://192.168.1.102:9100/metrics",
                ssh_port=22, ssh_username="root", ssh_enabled=False,
                tags={"role": "web", "env": "production"},
                is_active=True
            ),
            Device(
                name="数据库主节点",
                device_type="server",
                ip_address="192.168.1.103",
                location="A机房-4号机柜-01",
                manufacturer="HP",
                model="ProLiant DL380 Gen11",
                metrics_endpoint="http://192.168.1.103:9100/metrics",
                ssh_port=22, ssh_username="root", ssh_enabled=False,
                tags={"role": "database", "env": "production"},
                is_active=True
            ),
            Device(
                name="数据库从节点",
                device_type="server",
                ip_address="192.168.1.104",
                location="A机房-4号机柜-02",
                manufacturer="HP",
                model="ProLiant DL380 Gen11",
                metrics_endpoint="http://192.168.1.104:9100/metrics",
                ssh_port=22, ssh_username="root", ssh_enabled=False,
                tags={"role": "database", "env": "production"},
                is_active=True
            ),
            Device(
                name="核心交换机-01",
                device_type="switch",
                ip_address="192.168.1.1",
                location="A机房-网络柜-01",
                manufacturer="Cisco",
                model="Catalyst 9300",
                snmp_community="public",
                ssh_port=22, ssh_username="admin", ssh_enabled=False,
                tags={"role": "core-switch"},
                is_active=True
            ),
            Device(
                name="出口路由器-01",
                device_type="router",
                ip_address="10.0.0.1",
                location="A机房-网络柜-02",
                manufacturer="Huawei",
                model="AR6300",
                snmp_community="public",
                ssh_port=22, ssh_username="admin", ssh_enabled=False,
                tags={"role": "gateway"},
                is_active=True
            ),
            Device(
                name="防火墙-01",
                device_type="firewall",
                ip_address="192.168.1.254",
                location="A机房-网络柜-03",
                manufacturer="Palo Alto",
                model="PA-450",
                ssh_port=22, ssh_username="admin", ssh_enabled=False,
                tags={"role": "firewall"},
                is_active=True
            ),
            Device(
                name="NAS存储-01",
                device_type="storage",
                ip_address="192.168.1.200",
                location="A机房-5号机柜",
                manufacturer="Synology",
                model="RS3621xs+",
                ssh_port=22, ssh_username="admin", ssh_enabled=False,
                tags={"role": "storage"},
                is_active=True
            ),
            Device(
                name="UPS电源-01",
                device_type="ups",
                ip_address="192.168.1.250",
                location="A机房-电源区",
                manufacturer="APC",
                model="Smart-UPS 3000",
                snmp_community="public",
                tags={"role": "power"},
                is_active=True
            ),
            Device(
                name="精密空调-01",
                device_type="cooling",
                ip_address="192.168.1.249",
                location="A机房-冷却区",
                manufacturer="Vertiv",
                model="Liebert PEX",
                snmp_community="public",
                tags={"role": "cooling"},
                is_active=True
            ),
        ]
        
        for device in demo_devices:
            db.add(device)
        
        # 初始日志
        db.add(SystemLog(
            level="INFO",
            module="SeedData",
            message="系统初始化完成 - 演示数据已加载",
            detail={"device_count": len(demo_devices)}
        ))
        
        db.commit()
        print(f"种子数据已添加: {len(demo_devices)} 台设备")
        
    except Exception as e:
        db.rollback()
        print(f"种子数据添加失败: {e}")
    finally:
        db.close()


if __name__ == "__main__":
    seed_devices()
