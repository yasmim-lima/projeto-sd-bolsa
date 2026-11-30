"""Teste de falhas e avaliação de recuperação (seções 7.5 e 12.4 do enunciado).

Sobe um backend descartável (matching + SQLite), conecta N investidores por
WebSocket com o mesmo comportamento do Home Broker (heartbeat e reconexão com
espera exponencial e jitter) e injeta duas falhas:

1. Queda do serviço: o processo do backend é morto (SIGKILL / TerminateProcess)
   e religado após alguns segundos. Mede quanto tempo cada cliente levou para
   perceber a queda, para reconectar depois que o serviço voltou e se o estado
   (saldo, carteira, ordens, negociações) foi preservado. Também reenvia uma
   ordem já aceita com a mesma chave de idempotência, como faria um cliente que
   perdeu a resposta, e confere que não houve negociação duplicada.
2. Cliente mudo: uma conexão fica aberta sem enviar heartbeat (rede que caiu sem
   fechar o TCP). Mede quanto tempo o servidor leva para detectar e encerrar.

Uso (na pasta backend):
    python failure_test.py                      # 5, 20 e 50 clientes, 3 repetições
    python failure_test.py --clients 5 20 --reps 2 --downtime 3
Saída: tabela no terminal e failure_results.json.
"""
import argparse
import asyncio
import json
import math
import os
import random
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import websockets

HERE = Path(__file__).resolve().parent
RETRY_BASE, RETRY_MAX, HEARTBEAT = 1.0, 30.0, 10.0  # mesmos valores do Home Broker
T95 = {2: 12.706, 3: 4.303, 4: 3.182, 5: 2.776, 6: 2.571, 7: 2.447, 8: 2.365, 9: 2.306, 10: 2.262}


def retry_delay(attempt):
    ceiling = min(RETRY_MAX, RETRY_BASE * 2 ** attempt)
    return ceiling * (0.5 + random.random() * 0.5)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def ci95(xs):
    xs = [x for x in xs if x is not None]
    if not xs:
        return {"mean": None, "ci95": None, "n": 0}
    m = statistics.mean(xs)
    if len(xs) < 2:
        return {"mean": round(m, 3), "ci95": 0.0, "n": 1}
    h = T95.get(len(xs), 1.96) * statistics.stdev(xs) / math.sqrt(len(xs))
    return {"mean": round(m, 3), "ci95": round(h, 3), "n": len(xs)}


def p95(xs):
    s = sorted(xs)
    return s[min(len(s) - 1, int(math.ceil(0.95 * len(s))) - 1)] if s else None


class Backend:
    def __init__(self, db, idle_timeout):
        self.port, self.db, self.idle = free_port(), db, idle_timeout
        self.url = f"http://127.0.0.1:{self.port}"
        self.proc = None
        self.log = open(Path(db).with_suffix(".log"), "a", encoding="utf-8")

    def start(self):
        env = dict(os.environ, BOLSA_MATCHING="1", BOLSA_MARKET_DB=self.db,
                   BOLSA_WS_IDLE_TIMEOUT=str(self.idle), PYTHONIOENCODING="utf-8")
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "main:app", "--port", str(self.port), "--log-level", "info"],
            cwd=HERE, env=env, stdout=self.log, stderr=self.log)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            try:
                if httpx.get(self.url + "/", timeout=1).status_code == 200:
                    return time.monotonic()
            except httpx.HTTPError:
                time.sleep(0.05)
        raise RuntimeError("backend não subiu")

    def kill(self):
        self.proc.kill()  # crash abrupto, sem desligamento gracioso
        self.proc.wait(timeout=10)

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.kill()
        self.log.close()


class Investor:
    """Cliente com o mesmo comportamento de conexão do Home Broker."""

    def __init__(self, base_url, name):
        self.base, self.name = base_url, name
        self.ws_url = base_url.replace("http", "ws") + "/ws?token="
        self.token = None
        self.connected = asyncio.Event()
        self.lost_at = None          # quando o cliente percebeu a queda
        self.reconnected_at = None   # quando reabriu o WebSocket
        self.attempts = 0
        self.stop = False

    async def login(self, http):
        r = await http.post(self.base + "/demo/sessions", json={"username": self.name})
        r.raise_for_status()
        self.token = r.json()["access_token"]

    async def run(self):
        attempt = 0
        while not self.stop:
            try:
                async with websockets.connect(self.ws_url + self.token, open_timeout=5) as ws:
                    attempt = 0
                    if self.lost_at is not None and self.reconnected_at is None:
                        self.reconnected_at = time.monotonic()
                    self.connected.set()
                    pinger = asyncio.create_task(self._ping(ws))
                    try:
                        async for _ in ws:
                            pass
                    finally:
                        pinger.cancel()
            except (OSError, websockets.exceptions.WebSocketException, asyncio.TimeoutError):
                pass
            if self.stop:
                return
            self.connected.clear()
            if self.lost_at is None:
                self.lost_at = time.monotonic()
            delay = retry_delay(attempt)
            attempt += 1
            self.attempts += 1
            await asyncio.sleep(delay)

    async def _ping(self, ws):
        while True:
            await asyncio.sleep(HEARTBEAT)
            await ws.send("ping")


async def service_crash(n_clients, downtime, idle_timeout, workdir):
    db = str(Path(workdir) / f"crash_{n_clients}_{time.time_ns()}.db")
    backend = Backend(db, idle_timeout)
    backend.start()
    investors = [Investor(backend.url, f"inv{n_clients}_{i:03d}") for i in range(n_clients)]
    async with httpx.AsyncClient(timeout=30) as http:
        for inv in investors:
            await inv.login(http)
        tasks = [asyncio.create_task(inv.run()) for inv in investors]
        await asyncio.wait_for(asyncio.gather(*(i.connected.wait() for i in investors)), 30)

        # Gera estado: metade vende 1 PETR4 a 39, metade compra a 40 (negociações reais).
        for k, inv in enumerate(investors):
            side, price = ("SELL", "39.00") if k % 2 == 0 else ("BUY", "40.00")
            r = await http.post(backend.url + "/orders", headers={"Authorization": f"Bearer {inv.token}"},
                                json={"ticker": "PETR4", "side": side, "quantity": 1, "price": price})
            r.raise_for_status()
        # Ordem cuja resposta "se perde": será reenviada após a falha com a mesma chave.
        probe = investors[0]
        auth0 = {"Authorization": f"Bearer {probe.token}", "Idempotency-Key": "pedido-antes-da-queda"}
        cmd = {"ticker": "VALE3", "side": "SELL", "quantity": 1, "price": "99.00"}
        first = await http.post(backend.url + "/orders", headers=auth0, json=cmd)
        first.raise_for_status()

        async def snapshot(inv):
            r = await http.get(backend.url + "/state", headers={"Authorization": f"Bearer {inv.token}"})
            r.raise_for_status()
            s = r.json()
            return {k: s.get(k) for k in ("revision", "balance", "positions", "orders", "trades")}
        before = [await snapshot(i) for i in investors]

        t_kill = time.monotonic()
        backend.kill()
        await asyncio.sleep(downtime)
        t_up = backend.start()
        await asyncio.wait_for(asyncio.gather(*(i.connected.wait() for i in investors)), 120)
        after = [await snapshot(i) for i in investors]
        replay = await http.post(backend.url + "/orders", headers=auth0, json=cmd)
        after_probe = await snapshot(probe)

        for inv in investors:
            inv.stop = True
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    backend.stop()

    detect = [(i.lost_at - t_kill) * 1000 for i in investors if i.lost_at]
    reconnect = [i.reconnected_at - t_up for i in investors if i.reconnected_at]
    return {
        "clients": n_clients, "downtime_s": downtime,
        "detection_ms_mean": round(statistics.mean(detect), 1), "detection_ms_max": round(max(detect), 1),
        "reconnect_after_restart_s_mean": round(statistics.mean(reconnect), 3),
        "reconnect_after_restart_s_p95": round(p95(reconnect), 3),
        "reconnect_after_restart_s_max": round(max(reconnect), 3),
        "total_outage_s_mean": round(statistics.mean(i.reconnected_at - t_kill for i in investors), 3),
        "attempts_mean": round(statistics.mean(i.attempts for i in investors), 2),
        "reconnected": len(reconnect),
        "state_preserved": sum(1 for b, a in zip(before, after) if b == a),
        "replay_status": replay.status_code,
        "replay_same_order": replay.json().get("order", {}).get("order_id") == first.json()["order"]["order_id"],
        "replay_no_duplicate": after_probe["orders"] == before[0]["orders"]
                               and after_probe["trades"] == before[0]["trades"],
    }


async def silent_client(idle_timeout, workdir):
    backend = Backend(str(Path(workdir) / f"silent_{time.time_ns()}.db"), idle_timeout)
    backend.start()
    try:
        async with httpx.AsyncClient(timeout=10) as http:
            r = await http.post(backend.url + "/demo/sessions", json={"username": "mudo"})
            token = r.json()["access_token"]
            async with websockets.connect(backend.url.replace("http", "ws") + "/ws?token=" + token) as ws:
                t0 = time.monotonic()
                try:
                    async for _ in ws:  # não envia nada: só espera o servidor encerrar
                        pass
                except websockets.exceptions.ConnectionClosed:
                    pass
                detected = time.monotonic() - t0
                code = ws.close_code
            stats = (await http.get(backend.url + "/metrics")).json()["realtime"]
        return {"idle_timeout_s": idle_timeout, "detected_after_s": round(detected, 2), "close_code": code,
                "heartbeat_timeouts": stats["disconnects"]["heartbeat_timeout"]}
    finally:
        backend.stop()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--clients", type=int, nargs="+", default=[5, 20, 50])
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--downtime", type=float, default=3.0)
    ap.add_argument("--idle-timeout", type=float, default=10.0)
    ap.add_argument("--out", default=str(HERE / "failure_results.json"))
    a = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix="bolsa_falhas_") as work:
        runs = []
        for n in a.clients:
            for rep in range(1, a.reps + 1):
                r = asyncio.run(service_crash(n, a.downtime, a.idle_timeout, work))
                r["rep"] = rep
                runs.append(r)
                print(f"queda do serviço: {n} clientes, rep {rep}: detecção {r['detection_ms_mean']} ms, "
                      f"reconexão após religar {r['reconnect_after_restart_s_mean']} s (máx {r['reconnect_after_restart_s_max']}), "
                      f"estado preservado {r['state_preserved']}/{n}, reenvio HTTP {r['replay_status']} "
                      f"sem duplicar={r['replay_no_duplicate']}", flush=True)
        silent = [asyncio.run(silent_client(a.idle_timeout, work)) for _ in range(a.reps)]
        for s in silent:
            print(f"cliente mudo: detectado após {s['detected_after_s']} s (limite {s['idle_timeout_s']} s), "
                  f"código {s['close_code']}", flush=True)

    summary = []
    for n in a.clients:
        rs = [r for r in runs if r["clients"] == n]
        summary.append({
            "clients": n,
            "detection_ms": ci95([r["detection_ms_mean"] for r in rs]),
            "reconnect_after_restart_s": ci95([r["reconnect_after_restart_s_mean"] for r in rs]),
            "reconnect_after_restart_p95_s": ci95([r["reconnect_after_restart_s_p95"] for r in rs]),
            "total_outage_s": ci95([r["total_outage_s_mean"] for r in rs]),
            "state_preserved": f"{sum(r['state_preserved'] for r in rs)}/{n * len(rs)}",
            "replay_ok": all(r["replay_status"] == 200 and r["replay_same_order"] and r["replay_no_duplicate"] for r in rs),
        })
    result = {"params": vars(a), "summary": summary, "runs": runs, "silent_client": silent,
              "silent_detection_s": ci95([s["detected_after_s"] for s in silent])}
    Path(a.out).write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")

    fmt = lambda s, d=2: f"{s['mean']:.{d}f} ± {s['ci95']:.{d}f}"
    print("\n| Clientes | Detecção da queda (ms) | Reconexão após religar (s) | p95 reconexão (s) | Indisponibilidade total (s) | Estado preservado | Reenvio sem duplicar |")
    print("|---:|---:|---:|---:|---:|---:|---|")
    for s in summary:
        print(f"| {s['clients']} | {fmt(s['detection_ms'], 1)} | {fmt(s['reconnect_after_restart_s'])} | "
              f"{fmt(s['reconnect_after_restart_p95_s'])} | {fmt(s['total_outage_s'])} | {s['state_preserved']} | "
              f"{'sim' if s['replay_ok'] else 'NÃO'} |")
    print(f"\nCliente mudo detectado em {fmt(result['silent_detection_s'])} s (limite configurado {a.idle_timeout} s).")
    print(f"Resultados em {a.out}")


if __name__ == "__main__":
    main()
