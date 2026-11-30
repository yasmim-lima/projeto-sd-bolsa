"""Testes de tempo real e tolerância a falhas de clientes (seção 7.5)."""
import asyncio
import json
import time
import unittest

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.realtime import ConnectionManager, make_event
from main import create_app


class RealtimeFaultTest(unittest.TestCase):
    def setUp(self):
        self.app = create_app(matching=True, ws_idle_timeout=0.6)
        self.client = TestClient(self.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def login(self, username):
        response = self.client.post("/demo/sessions", json={"username": username})
        self.assertEqual(response.status_code, 201)
        return response.json()["access_token"]

    def ws(self, token):
        return self.client.websocket_connect(f"/ws?token={token}")

    def test_invalid_session_is_closed_with_1008(self):
        with self.ws("token-inexistente") as socket:
            with self.assertRaises(WebSocketDisconnect) as ctx:
                socket.receive_text()
        self.assertEqual(ctx.exception.code, 1008)

    def test_silent_client_is_detected_and_disconnected(self):
        token = self.login("silencioso")
        with self.ws(token) as socket:
            # Não envia heartbeat: simula rede que caiu sem fechar a conexão.
            with self.assertRaises(WebSocketDisconnect) as ctx:
                socket.receive_text()
        self.assertEqual(ctx.exception.code, 1001)
        stats = self.client.get("/metrics").json()["realtime"]
        self.assertEqual(stats["disconnects"]["heartbeat_timeout"], 1)
        self.assertEqual(stats["connected_clients"], 0)

    def test_client_sending_heartbeat_stays_connected(self):
        token = self.login("vivo")
        with self.ws(token) as socket:
            deadline = time.monotonic() + 1.8  # três vezes o tempo limite
            while time.monotonic() < deadline:
                socket.send_text("ping")
                self.assertEqual(socket.receive_text(), "pong")
                time.sleep(0.2)
            stats = self.client.get("/metrics").json()["realtime"]
            self.assertEqual(stats["connected_clients"], 1)
            self.assertEqual(stats["disconnects"]["heartbeat_timeout"], 0)

    def test_presence_events_on_join_and_leave(self):
        ana, bia = self.login("ana"), self.login("bia")
        with self.ws(ana) as watcher:
            with self.ws(bia):
                joined = watcher.receive_json()
                self.assertEqual(joined["type"], "CLIENT_CONNECTED")
                self.assertEqual(joined["data"], {"username": "bia", "online": ["ana", "bia"]})
                online = self.client.get("/presence", headers={"Authorization": f"Bearer {ana}"}).json()
                self.assertEqual(online, {"online": ["ana", "bia"]})
            left = watcher.receive_json()
            self.assertEqual(left["type"], "CLIENT_DISCONNECTED")
            self.assertEqual(left["data"], {"username": "bia", "online": ["ana"]})

    def test_extra_tab_does_not_announce_presence(self):
        ana, bia = self.login("ana2"), self.login("bia2")
        with self.ws(ana) as watcher:
            with self.ws(bia):
                self.assertEqual(watcher.receive_json()["type"], "CLIENT_CONNECTED")
                with self.ws(bia):
                    pass  # segunda aba abre e fecha: bia continua online
                with self.ws(bia):
                    pass
                watcher.send_text("ping")
                self.assertEqual(watcher.receive_text(), "pong")  # nenhum evento de presença antes
            self.assertEqual(watcher.receive_json()["type"], "CLIENT_DISCONNECTED")

    def test_reconnected_user_is_recognized_and_recovers_missed_trade(self):
        seller, buyer = self.login("vendedor"), self.login("comprador")
        auth = {"Authorization": f"Bearer {seller}"}
        self.client.post("/orders", headers=auth, json={
            "ticker": "PETR4", "side": "SELL", "quantity": 2, "price": "40.00"})
        with self.ws(seller):
            pass  # vendedor cai
        # Negócio acontece enquanto o vendedor está desconectado: o evento é perdido.
        self.client.post("/orders", headers={"Authorization": f"Bearer {buyer}"}, json={
            "ticker": "PETR4", "side": "BUY", "quantity": 2, "price": "40.00"})
        with self.ws(seller) as socket:  # reconecta com o mesmo token
            socket.send_text("ping")
            self.assertEqual(socket.receive_text(), "pong")
            state = self.client.get("/state", headers=auth).json()
        self.assertEqual(state["balance"], "1080.00")
        self.assertEqual(len(state["trades"]), 1)


class SlowConsumerTest(unittest.TestCase):
    class FakeSocket:
        def __init__(self, delay):
            self.delay, self.received, self.closed = delay, [], False

        async def accept(self):
            pass

        async def send_text(self, message):
            await asyncio.sleep(self.delay)
            self.received.append(message)

        async def close(self, code=1000, reason=""):
            self.closed = True

    def test_slow_client_does_not_delay_the_others(self):
        async def scenario():
            manager = ConnectionManager(send_timeout=0.2)
            fast, slow = self.FakeSocket(0), self.FakeSocket(10)
            await manager.connect("rapido", fast)
            await manager.connect("travado", slow)
            fast.received.clear()
            start = time.monotonic()
            await manager.broadcast(make_event("PRICE_UPDATED", {"ticker": "PETR4"}))
            elapsed = time.monotonic() - start
            await asyncio.sleep(0.05)
            return manager, fast, slow, elapsed

        manager, fast, slow, elapsed = asyncio.run(scenario())
        self.assertLess(elapsed, 1.0)
        types = [json.loads(m)["type"] for m in fast.received]
        # O rápido recebe a cotação e depois o aviso de que o travado saiu.
        self.assertEqual(types, ["PRICE_UPDATED", "CLIENT_DISCONNECTED"])
        self.assertTrue(slow.closed)
        self.assertEqual(manager.online_users(), ["rapido"])
        self.assertEqual(manager.stats["disconnects"]["send_failed"], 1)


if __name__ == "__main__":
    unittest.main()
