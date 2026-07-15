"""智能运维Agent系统 - WebSocket管理器

独立模块，避免循环导入
"""
from typing import Dict, Set
from fastapi import WebSocket
from loguru import logger


class WebSocketManager:
    """WebSocket连接管理器 - 实时推送审批请求和状态更新"""

    def __init__(self):
        self.active_connections: Dict[str, WebSocket] = {}
        self.admin_connections: Set[str] = set()

    async def connect(self, websocket: WebSocket, client_id: str, is_admin: bool = False):
        await websocket.accept()
        self.active_connections[client_id] = websocket
        if is_admin:
            self.admin_connections.add(client_id)
        logger.info(f"WebSocket连接: {client_id} (admin={is_admin})")

    def disconnect(self, client_id: str):
        self.active_connections.pop(client_id, None)
        self.admin_connections.discard(client_id)
        logger.info(f"WebSocket断开: {client_id}")

    async def send_to_admin(self, message: dict):
        """向所有管理员推送消息"""
        for client_id in list(self.admin_connections):
            ws = self.active_connections.get(client_id)
            if ws:
                try:
                    await ws.send_json(message)
                except Exception:
                    self.disconnect(client_id)

    async def broadcast_approval_request(self, approval_data: dict):
        """广播审批请求给所有管理员"""
        await self.send_to_admin(approval_data)

    async def broadcast_fault_update(self, update_data: dict):
        """广播故障状态更新"""
        await self.send_to_admin(update_data)

    async def send_approval_response(self, client_id: str, response_data: dict):
        """向特定客户端发送审批响应"""
        ws = self.active_connections.get(client_id)
        if ws:
            await ws.send_json(response_data)

    async def broadcast(self, message: dict):
        """广播消息给所有连接"""
        for client_id, ws in list(self.active_connections.items()):
            try:
                await ws.send_json(message)
            except Exception:
                self.disconnect(client_id)


# 全局单例
ws_manager = WebSocketManager()
