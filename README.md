<div align="center">

# 📈 Simulador de Bolsa de Valores Multiplayer

**Projeto da disciplina de Sistemas Distribuídos (COMP0470) — Universidade Federal de Sergipe**

[![Python](https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-005571?style=for-the-badge&logo=fastapi)](https://fastapi.tiangolo.com/)
[![React](https://img.shields.io/badge/React-20232A?style=for-the-badge&logo=react&logoColor=61DAFB)](https://reactjs.org/)
[![Vite](https://img.shields.io/badge/Vite-B73BFE?style=for-the-badge&logo=vite&logoColor=FFD62E)](https://vitejs.dev/)

</div>

---

## 🎯 Sobre o Projeto

Uma simulação distribuída de um mercado financeiro onde múltiplos investidores conectados simultaneamente enviam ordens de compra e venda, acompanhando as mudanças do mercado em tempo real.

O foco principal do projeto é a exploração prática de problemas clássicos de **Sistemas Distribuídos**, como:
- Concorrência e condições de corrida.
- Consistência e integridade de dados.
- Ordenação de eventos e sincronização de estado.
- Tolerância a falhas e reconexão.

---

## 👥 Equipe e Responsabilidades

| Integrante | Responsabilidade Principal |
| :--- | :--- |
| **Augusto César Honorato dos Santos** | Frontend (Home Broker) e apresentação |
| **Filipe de Carvalho Godoy** | Eventos em tempo real e tolerância a falhas |
| **Venisson Cardoso dos Santos** | Regras de negócio, ordens e bot (NPC) |
| **Yasmim de Andrade Lima** | Autenticação, persistência e setup base |



---

## 🛠️ Tecnologias Utilizadas

O projeto foi construído utilizando uma arquitetura cliente-servidor com as seguintes tecnologias:

| Camada | Tecnologia | Descrição |
| :--- | :--- | :--- |
| **Backend** | Python + FastAPI + Uvicorn | API REST e servidor WebSocket de alta performance. |
| **Banco de Dados** | SQLAlchemy | ORM para persistência de usuários, saldos e ordens. |
| **Autenticação** | JWT (JSON Web Tokens) | Segurança e controle de sessão dos investidores. |
| **Frontend** | React + Vite | Interface SPA do Home Broker, rápida e moderna. |
| **Comunicação** | REST e WebSocket | REST para comandos e WebSocket para tempo real. |

### Arquitetura

```mermaid
flowchart LR
    subgraph Clientes
        HB1["Home Broker<br/>(React, navegador)"]
        HB2["Home Broker<br/>(outro investidor)"]
        NPC["NPC de liquidez<br/>(bot.py)"]
    end
    subgraph Compose["Docker Compose"]
        NG["Nginx<br/>serve o Home Broker<br/>e encaminha /api"]
        subgraph BE["Backend (FastAPI + Uvicorn, processo único)"]
            AUTH["/auth/register, /auth/login<br/>(JWT, senha com bcrypt)"]
            REST["API REST<br/>/orders, /state,<br/>/presence, /metrics"]
            WS["WebSocket /ws<br/>eventos, heartbeat, presença"]
            ME["Motor de ordens<br/>livro, matching, reservas<br/>(trava única)"]
        end
        subgraph VOL["Volume market_data (compose.persist.yaml)"]
            UDB[("SQLite usuários<br/>BOLSA_USERS_DB")]
            DB[("SQLite mercado<br/>BOLSA_MARKET_DB")]
        end
    end
    HB1 & HB2 -->|"HTTP + WebSocket"| NG
    NG -->|"cadastro e login"| AUTH
    NG -->|"REST"| REST
    NG -->|"WebSocket"| WS
    NPC -->|"REST (/demo/sessions + mesma API)"| REST
    AUTH --> UDB
    REST & WS -.->|"valida o JWT"| UDB
    REST --> ME
    ME -->|"transação atômica por alteração"| DB
    ME -.->|"publica ORDER_*, BOOK_UPDATED"| WS
    WS -.->|"avisa; cliente relê /state"| NG
```

Em desenvolvimento (`npm run dev`), o proxy do Vite faz o papel do Nginx e os
bancos ficam na pasta `backend`. Comandos (ordens, cancelamentos) vão por REST; o WebSocket só avisa que algo
mudou e o cliente relê o estado em `GET /state`. O servidor é a fonte da
verdade: saldo, carteira e livro têm consistência forte (trava única e
gravação atômica); a tela dos clientes tem consistência eventual e se corrige
ao reconectar. Detalhes: [regras do mercado](docs/REGRAS_MERCADO.md),
[contrato WebSocket](docs/API.md) e [tolerância a falhas](docs/TOLERANCIA_FALHAS.md).

---

## 📁 Estrutura do Repositório

```text
projeto-sd-bolsa/
├── backend/        # Código da API, WebSocket e bots
├── frontend/       # Código da interface (Home Broker)
└── docs/           # Documentação técnica (ex: API.md)
```

---

## 🚀 Como Executar o Projeto

São dois processos, cada um em um terminal: o **backend** (porta 8000) e o **frontend** (porta 5173). Suba o backend primeiro.

### 1. Backend (API + WebSocket)

A pasta `venv/` **não vem no repositório**: cada pessoa cria a sua na primeira vez.

**Linux / Mac**

```bash
cd backend
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --reload
```

**Windows (PowerShell)**

```powershell
cd backend
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn main:app --reload
```

Nas próximas vezes, basta ativar a venv (`source venv/bin/activate` ou `.\venv\Scripts\Activate.ps1`) e rodar o `uvicorn`.

📚 Documentação da API (Swagger): http://127.0.0.1:8000/docs

#### Problemas comuns

| Erro | Solução |
| :--- | :--- |
| `ensurepip is not available` ao criar a venv (Ubuntu/Debian) | `sudo apt install python3-venv` e crie a venv de novo |
| Sem permissão de `sudo` | Pule a venv: `pip install --user -r requirements.txt` e depois `python3 -m uvicorn main:app --reload` |
| `python: command not found` no Linux | Use `python3` |
| PowerShell bloqueia o `Activate.ps1` | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` |
| Outros computadores precisam acessar o backend | Rode com `uvicorn main:app --host 0.0.0.0 --port 8000` |

---

### 2. Frontend (Home Broker)

```bash
# Em outro terminal
cd frontend
npm ci # Ou npm install
npm run dev
```

O `npm ci` é para não alterar o `package-lock.json`.

💻 Acesse o Home Broker: http://localhost:5173

Na primeira vez, clique em **Criar conta** e escolha usuário e senha; nas
próximas, use **Entrar**. Para testar o multiplayer, crie uma segunda conta em
uma janela anônima.

O frontend repassa as chamadas para `http://127.0.0.1:8000`. Se o backend estiver em outra máquina, informe o endereço:

```bash
# Linux / Mac
BOLSA_API_TARGET=http://IP_DO_BACKEND:8000 npm run dev
```

```powershell
# Windows (PowerShell)
$env:BOLSA_API_TARGET="http://IP_DO_BACKEND:8000"; npm run dev
```

---

## 📑 Documentação Adicional

### Modo experimental com Docker Compose

Na raiz do repositório, execute `docker compose up --build` e abra
`http://127.0.0.1:8080`. O Nginx serve o Home Broker e encaminha REST e
WebSocket em `/api` para o backend. O Compose usa um único processo FastAPI
com o livro de ofertas ativado. Para incluir o agente de liquidez, use
`docker compose --profile npc up --build`. A porta local pode ser alterada
com `BOLSA_PORT`. Para encerrar, execute `docker compose --profile npc down`.

O mercado experimental e as chaves de idempotência ficam em memória e são
perdidos ao reiniciar o backend na configuração padrão do Compose. O banco
SQLite local do repositório fica fora dos contêineres.

Para testar a recuperação no Docker, adicione a configuração do volume:

```powershell
docker compose -f compose.yaml -f compose.persist.yaml up --build -d --wait
```

Em duas contas distintas, envie uma venda de 4 PETR4 a R$ 39,00 e depois
uma compra de 2 com limite de R$ 40,00. A compra deve executar a R$ 39,00.
Com as duas abas abertas, recrie apenas o backend:

```powershell
docker compose -f compose.yaml -f compose.persist.yaml up -d --no-deps --force-recreate --wait backend
```

Confira se a negociação e as 2 ações restantes no livro foram recuperadas.
O volume nomeado `market_data` guarda os dois bancos SQLite: o do mercado
(`BOLSA_MARKET_DB`) e o de usuários (`BOLSA_USERS_DB`), para que as contas
continuem existindo quando o contêiner é recriado. O comando
`docker compose -f compose.yaml -f compose.persist.yaml down` preserva o
volume. Use `down --volumes` com os mesmos arquivos apenas para apagar
os dados desse ambiente.

Para provar a recuperação em uma execução local, na pasta `backend`, use
um arquivo de teste separado e repita o mesmo comando após parar o servidor:

```powershell
$env:BOLSA_MATCHING = "1"
$env:BOLSA_MARKET_DB = Join-Path $env:TEMP "market-demo.db"
.\venv\Scripts\python.exe -m uvicorn main:app
```

O SQLite experimental guarda o estado do mercado de demonstração.
Use um único processo e mantenha o arquivo fora do repositório.

### Logs, métricas e carga

- `docker compose logs -f backend` acompanha aceitação, execução, cancelamento,
  rejeição e reenvio. As execuções registram os IDs das duas ordens e da negociação.
- `http://127.0.0.1:8080/api/metrics` retorna contagens por status HTTP,
  latência média e máxima e requisições por segundo desde o início do processo.
  A seção `realtime` mostra clientes conectados, investidores online e
  desconexões por motivo (fechamento normal, heartbeat expirado ou envio falho).
- `docker compose logs backend | findstr CLIENT_` (Windows) ou `grep CLIENT_`
  (Linux) mostra entradas, saídas e quedas de conexão detectadas pelo heartbeat.
- Com o ambiente Python do backend ativo, execute
  `python backend/load_test.py --url http://127.0.0.1:8080/api` na raiz. O teste
  imprime JSON por cenário, com latência média, p95, máxima, vazão de ordens,
  vazão de negociações e erros. Os cenários padrões usam 5, 20, 50 e 100 clientes.
  Para medir CPU e memória simultaneamente, use `docker stats` em outro terminal.

Execute a carga em uma instância descartável e exclusiva, com o NPC desativado
e sem outros investidores. Cada cenário cria contas de teste, verifica
conservação de saldo e ações, reservas, livro e reenvio, e cancela as sobras.
Os históricos de teste permanecem na instância até ela ser encerrada.
Consulte a [comparação de carga com e sem SQLite](docs/REGRAS_MERCADO.md#carga-com-e-sem-sqlite)
e o [fluxo de uma ordem](docs/REGRAS_MERCADO.md#fluxo-de-uma-ordem).

### Testes de falha

Na pasta `backend`, com as dependências instaladas:

```bash
python -m pytest tests          # testes automatizados (ordens, matching e tempo real)
python failure_test.py          # derruba o backend com 5, 20 e 50 clientes e mede a recuperação
```

O teste de falha grava `failure_results.json`. Resultados, comportamento das
ordens durante falhas e o roteiro da demonstração estão em
[TOLERANCIA_FALHAS.md](docs/TOLERANCIA_FALHAS.md).

📄 Documentação do protótipo e evolução planejada:

- [Regras do mercado](docs/REGRAS_MERCADO.md)
- [Contrato de eventos WebSocket](docs/API.md)
- [Tolerância a falhas, reconexão e roteiro da demonstração de falha](docs/TOLERANCIA_FALHAS.md)
- [Ordens do protótipo: execução, contrato REST e roteiro de apresentação](docs/PROTOTIPO_ORDENS.md)
- [Revisão dos campos do contrato WebSocket](docs/REVISAO_API.md)

**Modos de execução.** Sem variáveis de ambiente, o backend roda o protótipo
da Parte 1: execução imediata simulada, cotações geradas a cada três segundos e
estado em memória (reiniciar apaga os dados). Com `BOLSA_MATCHING=1` (padrão
no Docker Compose), roda o mercado da Parte 2, com livro de ofertas e
matching. Somando `BOLSA_MARKET_DB` (ou `compose.persist.yaml`), o estado
do mercado, as sessões e as chaves de reenvio ficam em SQLite e são recuperados
após um reinício. Em todos os modos, use um único processo do servidor.

**Autenticação.** O Home Broker usa cadastro e login com senha
(`/auth/register` e `/auth/login`). A senha é guardada com hash bcrypt em
`backend/sql_app.db`, e o login devolve um JWT válido por 60 minutos, aceito no
REST e no WebSocket. No primeiro uso do token, o backend vincula o usuário a
uma carteira no mercado. O NPC e os scripts de teste usam `/demo/sessions`, que
cria uma sessão apenas pelo nome, para gerar muitos investidores sem cadastro.

---

## 📌 Status do Projeto

### ✅ Parte 1: Protótipo (Entrega em 21/10/2026)

- [x] Conexão de múltiplos clientes (Frontend)
- [x] Interface do Home Broker (React + Vite)
- [x] Simulação de mercado em tempo real (Oscilação de preços)
- [x] Envio de ordens de compra e venda com validação de saldo e carteira
- [x] Cálculo de patrimônio e mini-gráficos de variação
- [x] Especificação inicial da API e WebSocket

### ✅ Parte 2: Implementação Avançada (Entrega em 30/11/2026)

- [x] Matching Engine real (cruzamento de ordens, prioridade preço-tempo, execução parcial) — [regras](docs/REGRAS_MERCADO.md)
- [x] Agentes automatizados (NPC de liquidez, `backend/bot.py`)
- [x] Persistência de estado com recuperação após reinício (SQLite)
- [x] Tolerância a falhas e reconexão de clientes (heartbeat, reconexão com backoff, presença, testes de falha) — [detalhes](docs/TOLERANCIA_FALHAS.md)
- [x] Testes de carga e concorrência (`backend/load_test.py`, `backend/tests`) — [resultados](docs/REGRAS_MERCADO.md#carga-com-e-sem-sqlite)

<div align="center"> <i></i> </div>
