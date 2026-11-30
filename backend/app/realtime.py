"""Eventos em tempo real via WebSocket e detecção de falhas de clientes.

O servidor é a fonte da verdade: os eventos apenas avisam os clientes de que
algo mudou. Eventos enviados enquanto um cliente está desconectado não são
reenviados; ao reconectar, o cliente busca o estado atual via REST (/state).

Tolerância a falhas (seção 7.5 do enunciado):
- Heartbeat: o cliente envia "ping" periodicamente. Uma conexão que fica mais de
  `idle_timeout` segundos sem enviar nada é considerada morta (ex.: rede caiu sem
  fechar o TCP, aba congelada) e é encerrada pelo servidor.
- Envio isolado: cada conexão recebe o evento em paralelo e com tempo limite.
  Um cliente lento ou travado é desconectado e não atrasa os demais.
- Presença: quando um investidor entra ou sai do mercado (primeira aba aberta ou
  última aba fechada), os outros recebem CLIENT_CONNECTED / CLIENT_DISCONNECTED.
"""
import asyncio
import json
import time
from contextlib import suppress
from datetime import datetime, timezone

from fastapi import WebSocket

from app.observability import log_event


def make_event(event_type, data):
    """Monta uma mensagem no formato do contrato (docs/API.md)."""
    return {
        "type": event_type,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "data": data,
    }


class ConnectionManager:
    """Guarda as conexões abertas, agrupadas por usuário.

    Um mesmo usuário pode ter várias abas abertas, por isso cada usuário
    aponta para um conjunto de conexões.
    """

    def __init__(self, idle_timeout=30.0, send_timeout=2.0):
        self.connections: dict[str, set[WebSocket]] = {}
        self.last_seen: dict[WebSocket, float] = {}
        self.loop: asyncio.AbstractEventLoop | None = None
        self.idle_timeout = idle_timeout
        self.send_timeout = send_timeout
        self.stats = {
            "connections_opened": 0,
            "disconnects": {"closed": 0, "heartbeat_timeout": 0, "send_failed": 0},
            "events_sent": 0,
            "send_failures": 0,
        }

    # -- ciclo de vida das conexões ---------------------------------------
    async def connect(self, username: str, websocket: WebSocket):
        await websocket.accept()
        # Guarda o event loop para permitir publicar a partir de rotas síncronas.
        self.loop = asyncio.get_running_loop()
        first_tab = username not in self.connections
        self.connections.setdefault(username, set()).add(websocket)
        self.last_seen[websocket] = time.monotonic()
        self.stats["connections_opened"] += 1
        log_event("CLIENT_CONNECTED", username=username, tabs=len(self.connections[username]),
                  online=self.count())
        if first_tab:
            await self.broadcast(make_event("CLIENT_CONNECTED", {
                "username": username, "online": self.online_users(),
            }), exclude=username)

    def disconnect(self, username: str, websocket: WebSocket, reason="closed"):
        """Remove a conexão. Retorna True se era a última aba do usuário."""
        sockets = self.connections.get(username)
        self.last_seen.pop(websocket, None)
        if not sockets or websocket not in sockets:
            return False
        sockets.discard(websocket)
        self.stats["disconnects"][reason] = self.stats["disconnects"].get(reason, 0) + 1
        last_tab = not sockets
        if last_tab:
            del self.connections[username]
        log_event("CLIENT_DISCONNECTED", username=username, reason=reason, online=self.count())
        if last_tab:
            self._announce_departure(username)
        return last_tab

    def _announce_departure(self, username):
        event = make_event("CLIENT_DISCONNECTED", {"username": username, "online": self.online_users()})
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop is not None:
            loop.create_task(self.broadcast(event))
        elif self.loop is not None and not self.loop.is_closed():
            asyncio.run_coroutine_threadsafe(self.broadcast(event), self.loop)

    def touch(self, websocket: WebSocket):
        """Registra sinal de vida (qualquer mensagem recebida do cliente)."""
        if websocket in self.last_seen:
            self.last_seen[websocket] = time.monotonic()

    def count(self):
        return sum(len(sockets) for sockets in self.connections.values())

    def online_users(self):
        return sorted(self.connections)

    # -- envio ---------------------------------------------------------------
    async def _send_one(self, username, websocket, message):
        try:
            await asyncio.wait_for(websocket.send_text(message), timeout=self.send_timeout)
            self.stats["events_sent"] += 1
        except Exception:
            # Conexão caiu ou está lenta demais: remove e fecha sem afetar os demais.
            self.stats["send_failures"] += 1
            self.disconnect(username, websocket, reason="send_failed")
            with suppress(Exception):
                await asyncio.wait_for(websocket.close(code=1011), timeout=1)

    async def _send(self, targets, event):
        message = json.dumps(event, default=str)
        await asyncio.gather(*(self._send_one(u, ws, message) for u, ws in targets))

    async def broadcast(self, event, exclude=None):
        """Envia o evento a todos os clientes conectados (exceto `exclude`)."""
        targets = [(u, ws) for u, sockets in list(self.connections.items()) if u != exclude
                   for ws in list(sockets)]
        await self._send(targets, event)

    async def send_to_user(self, username, event):
        """Envia o evento apenas às conexões de um usuário."""
        targets = [(username, ws) for ws in list(self.connections.get(username, ()))]
        await self._send(targets, event)

    def publish(self, event, username=None):
        """Publica a partir de código síncrono (ex.: rota /orders, que roda em thread).

        Agenda o envio no event loop do servidor sem bloquear quem chamou.
        """
        if self.loop is None or self.loop.is_closed():
            return  # Nenhum cliente conectou ainda.
        coro = self.send_to_user(username, event) if username else self.broadcast(event)
        asyncio.run_coroutine_threadsafe(coro, self.loop)

    # -- detecção de clientes mortos --------------------------------------
    async def reap_idle(self):
        """Fecha as conexões sem sinal de vida há mais de `idle_timeout` segundos."""
        now = time.monotonic()
        dead = [(u, ws) for u, sockets in list(self.connections.items()) for ws in list(sockets)
                if now - self.last_seen.get(ws, now) > self.idle_timeout]
        for username, websocket in dead:
            silent = round(now - self.last_seen.get(websocket, now), 1)
            self.disconnect(username, websocket, reason="heartbeat_timeout")
            log_event("CLIENT_HEARTBEAT_TIMEOUT", username=username, silent_seconds=silent)
            with suppress(Exception):
                await asyncio.wait_for(websocket.close(code=1001, reason="Sem heartbeat"), timeout=1)
        return len(dead)

    async def heartbeat_monitor(self, interval=None):
        interval = interval or max(0.5, self.idle_timeout / 3)
        while True:
            await asyncio.sleep(interval)
            await self.reap_idle()

    def snapshot(self):
        return {
            "connected_clients": self.count(),
            "online_users": len(self.connections),
            "idle_timeout_seconds": self.idle_timeout,
            **self.stats,
        }
