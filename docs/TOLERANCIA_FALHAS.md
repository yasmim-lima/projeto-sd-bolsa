# Tolerância a falhas, reconexão e presença

Responsável: Filipe de Carvalho Godoy (eventos em tempo real e tolerância a falhas).

Este documento cobre a seção 7.5 do enunciado (tolerância a falhas), a parte de
desconexão e reconexão da seção 5.3, a identificação dos investidores conectados
da seção 7.4, os testes de falha da seção 12.4 e o roteiro da demonstração
obrigatória de falha (seção 15).

## Princípio

O backend é a fonte da verdade. O WebSocket só avisa que algo mudou; o estado
completo (saldo, carteira, ordens, livro e negociações) é sempre lido por
`GET /state`. Com isso:

- um evento perdido nunca deixa o cliente com dado errado de forma permanente:
  basta uma nova leitura de `/state`;
- a reconexão não precisa de reenvio de eventos: ao reconectar, o cliente lê o
  estado atual e descarta respostas mais antigas comparando o campo `revision`;
- a entrega de eventos é *no máximo uma vez* (at-most-once) e a tela tem
  **consistência eventual**, enquanto saldo, carteira e livro no servidor têm
  **consistência forte** (uma trava única e gravação atômica no SQLite).

## Falhas tratadas

| Falha | Como é detectada | Reação do sistema | Estado preservado |
|---|---|---|---|
| Backend cai (processo morto, contêiner parado) | O cliente recebe o fechamento da conexão (RST/502 do Nginx) em milissegundos | Home Broker mostra "Reconectando..." e tenta de novo com espera exponencial e jitter (1 s, 2 s, 4 s... até 30 s, sorteando entre 50% e 100%). Ordens recebem erro de rede e podem ser reenviadas | Com `BOLSA_MARKET_DB`: contas, carteiras, livro, negociações, sessões e chaves de idempotência. O JWT continua válido: o usuário é reconhecido sem novo login |
| Rede do cliente cai sem fechar o TCP (wifi, cabo, NAT) | **Servidor:** a conexão fica mais de `BOLSA_WS_IDLE_TIMEOUT` (padrão 30 s) sem enviar heartbeat. **Cliente:** nenhuma mensagem (nem `pong`) por 25 s | Servidor fecha com código 1001, registra `CLIENT_HEARTBEAT_TIMEOUT` e avisa os outros (`CLIENT_DISCONNECTED`). Cliente fecha e reconecta | Ordens abertas continuam no livro; ao voltar, `/state` traz o que aconteceu durante a queda |
| Cliente lento ou travado (não consome o que recebe) | O envio para aquela conexão passa de 2 s | A conexão é encerrada (código 1011) e contada como `send_failed`. Os outros clientes recebem o evento sem atraso, porque os envios são paralelos e independentes | Igual ao caso anterior: ao reconectar, o cliente se atualiza via `/state` |
| Usuário fecha a aba / sai do mercado | Fechamento normal do WebSocket | Se era a última aba do usuário, os outros recebem `CLIENT_DISCONNECTED` com a nova lista de online. Abas extras não geram aviso | Nada se perde: ordens abertas continuam no livro |
| Resposta de uma ordem se perde (queda no meio do POST) | O cliente não recebe a resposta | O Home Broker guarda a ordem pendente e permite reenviar com a **mesma** `Idempotency-Key`. Se a ordem já tinha sido gravada, o servidor devolve a mesma ordem (HTTP 200) sem negociar de novo; se não tinha, executa uma única vez | Nenhuma negociação duplicada |
| Falha ao gravar no SQLite | Exceção na transação | O estado em memória volta ao anterior, a API retorna erro e nenhum evento de sucesso é publicado (implementação do motor de ordens) | Estado anterior à ordem |
| Backend reinicia **sem** persistência | Igual à queda do backend | O JWT continua válido: o usuário reconecta sem novo login, mas recebe uma carteira nova | Só o cadastro (usuário e senha em `sql_app.db`); o mercado volta ao estado inicial. Modo usado só para desenvolvimento |
| Token expira (JWT de 60 min) ou é inválido | Servidor recusa o WebSocket com código 1008 | O Home Broker para de tentar reconectar e volta ao login com a mensagem de sessão expirada | Tudo; basta entrar de novo |

## Comportamento das ordens quando ocorre uma falha

1. Uma ordem só é confirmada (HTTP 201 e evento `ORDER_ACCEPTED`) depois de
   validada, casada sob a trava do motor e, com SQLite ativo, gravada numa
   única transação. Não existe ordem "meio executada" por falha.
2. Se o backend cai **antes** da gravação, a ordem não existe; o cliente vê o
   erro e pode reenviar com a mesma chave, que será executada uma vez.
3. Se cai **depois** da gravação mas antes de a resposta chegar, o reenvio com
   a mesma chave devolve a ordem original (HTTP 200).
4. Ordens abertas e reservas de saldo/ações sobrevivem ao reinício; as reservas
   são recalculadas a partir das quantidades em aberto.
5. Eventos emitidos enquanto um cliente estava desconectado não são reenviados.
   O cliente se corrige ao reconectar (lê `/state`).

## Mecanismos implementados

**Heartbeat (detecção de desconexão).** O Home Broker envia `ping` a cada 10 s
e espera qualquer mensagem do servidor em até 25 s. O servidor guarda o último
sinal de vida de cada conexão; uma tarefa de fundo verifica a cada
`timeout / 3` segundos e encerra quem passou do limite. Por isso a detecção
leva entre `timeout` e `timeout × 4/3` segundos.

**Reconexão com espera exponencial e jitter.** Evita que todos os investidores
reconectem no mesmo instante quando o backend volta (tempestade de
reconexão). A tentativa é zerada a cada conexão bem-sucedida. Ao reconectar, a
tela mostra por quanto tempo ficou fora e sincroniza o estado.

**Envio isolado por conexão.** `broadcast` e `send_to_user` enviam para todas
as conexões em paralelo (`asyncio.gather`), cada uma com tempo limite de 2 s.

**Presença.** `CLIENT_CONNECTED` e `CLIENT_DISCONNECTED` são enviados aos
outros investidores quando alguém entra (primeira aba) ou sai (última aba) do
mercado, com a lista de online. `GET /presence` devolve a mesma lista; o Home
Broker mostra "N investidores online".

**Observabilidade.** Logs estruturados `CLIENT_CONNECTED`,
`CLIENT_DISCONNECTED` (com o motivo: `closed`, `heartbeat_timeout` ou
`send_failed`) e `CLIENT_HEARTBEAT_TIMEOUT`. `GET /metrics` tem a seção
`realtime`: clientes conectados, investidores online, conexões abertas,
desconexões por motivo, eventos enviados e falhas de envio.

| Configuração | Onde | Padrão |
|---|---|---|
| `BOLSA_WS_IDLE_TIMEOUT` | backend (variável de ambiente) | 30 s |
| Intervalo do heartbeat do cliente | `HEARTBEAT_MS` em `App.jsx` | 10 s |
| Limite sem mensagens no cliente | `HEARTBEAT_TIMEOUT_MS` | 25 s |
| Espera de reconexão | `RETRY_BASE_MS` / `RETRY_MAX_MS` | 1 s a 30 s |
| Limite de envio por conexão | `ConnectionManager(send_timeout=)` | 2 s |

## Testes

### Automatizados (`backend/tests/test_realtime.py`)

| Teste | O que verifica |
|---|---|
| `test_invalid_session_is_closed_with_1008` | Token inválido é recusado com 1008 (cliente não fica tentando) |
| `test_silent_client_is_detected_and_disconnected` | Conexão sem heartbeat é encerrada com 1001 e contada em `/metrics` |
| `test_client_sending_heartbeat_stays_connected` | Cliente que envia `ping` continua conectado por 3× o limite |
| `test_presence_events_on_join_and_leave` | Entrada e saída geram eventos de presença; `/presence` lista os online |
| `test_extra_tab_does_not_announce_presence` | Abrir/fechar uma segunda aba não gera aviso falso |
| `test_reconnected_user_is_recognized_and_recovers_missed_trade` | Usuário reconecta com o mesmo token e recupera um negócio que aconteceu enquanto estava fora |
| `test_slow_client_does_not_delay_the_others` | Um cliente travado é desconectado e não atrasa o broadcast para os demais |

Rodar: `cd backend && python -m pytest tests` (ou `python -m unittest discover -s tests`).

### Teste de falha com medição (`backend/failure_test.py`)

Sobe um backend descartável com matching e SQLite, conecta N investidores com
o mesmo comportamento do Home Broker, gera negociações e então:

1. **mata o processo do backend** (crash abrupto), espera 3 s e religa. Mede o
   tempo para cada cliente perceber a queda, o tempo para reconectar depois que
   o serviço voltou, se o estado de cada investidor ficou idêntico e se o
   reenvio de uma ordem com a mesma chave não duplicou nada;
2. deixa **uma conexão muda** (sem heartbeat) e mede quanto o servidor leva para
   detectá-la (`BOLSA_WS_IDLE_TIMEOUT=10` no teste).

```bash
cd backend
python failure_test.py            # 5, 20 e 50 clientes, 3 repetições cada
```

Resultados: `backend/failure_results.json` (média ± IC 95%).

<!-- RESULTADOS -->

## Roteiro da demonstração de falha (seção 15)

Preparação: `docker compose -f compose.yaml -f compose.persist.yaml up --build -d --wait`,
abrir `http://127.0.0.1:8080` em duas janelas (uma anônima) com dois investidores.

1. **Antes da falha.** Mostrar "2 investidores online". Investidor A coloca uma
   venda de 4 PETR4 a R$ 39,00; investidor B compra 2 a R$ 40,00. A compra
   executa a R$ 39,00. Anotar saldo e carteira dos dois.
2. **Falha.** `docker compose kill backend`.
   - *Componente que falhou:* o serviço backend (API, motor de ordens e WebSocket).
   - *Impacto esperado:* nenhum envio de ordem ou atualização enquanto ele estiver fora; nenhum dado perdido.
3. **Detecção.** As duas telas mudam na hora para "Reconectando..." e mostram a
   próxima tentativa (1 s, 2 s, 4 s...). Tentar enviar uma ordem: aparece o erro
   de envio e a opção de reenviar com a mesma chave.
4. **Recuperação.** `docker compose start backend`. As telas voltam sozinhas,
   mostram "Conexão restabelecida após X s. Estado sincronizado com o servidor"
   e exibem os mesmos saldos, carteiras, livro (2 PETR4 à venda a R$ 39,00) e
   histórico. Ninguém precisa logar de novo.
5. **Estado preservado.** Reenviar a ordem pendente: o servidor devolve a ordem
   original se ela já tinha sido gravada, sem negócio duplicado.
6. **Evidência.** `docker compose logs backend | findstr CLIENT_` (Windows) ou
   `grep CLIENT_` (Linux) mostra desconexões e reconexões; `GET /api/metrics`
   mostra a seção `realtime`.

Falha extra (rápida): fechar a janela do investidor B. A janela de A mostra
"B saiu do mercado" e o contador cai para 1.

## Limitações

- Há um único processo backend: a queda dele deixa o mercado indisponível até
  ele voltar. Replicação com eleição de líder ficaria para uma próxima etapa.
- Eventos são entregues no máximo uma vez; quem estava desconectado depende da
  releitura de `/state`.
- Uma rede silenciosa leva até `BOLSA_WS_IDLE_TIMEOUT × 4/3` (≈ 40 s no
  padrão) para ser detectada pelo servidor. Diminuir o limite detecta antes,
  mas aumenta o risco de derrubar clientes lentos.
- A presença fica em memória e recomeça vazia após um reinício (os clientes
  reconectam e a lista se reconstrói).
