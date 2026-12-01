# Especificação da API

## WebSocket

**Rota direta:** `ws://localhost:8000/ws?token=<access_token>`

Use o `access_token` retornado por POST `/auth/login` (JWT, usado pelo Home
Broker) ou por POST `/demo/sessions` (sessão só por nome, usada pelo NPC e
pelos testes). O mesmo token vale para o REST (`Authorization: Bearer`) e para
o WebSocket. Pelo proxy do Vite, o frontend conecta em `/api/ws` no mesmo host
da página.

`POST /auth/register` recebe JSON `{"username", "password"}`. `POST /auth/login`
recebe formulário (`application/x-www-form-urlencoded`) com `username` e
`password` e devolve `{"access_token", "token_type": "bearer"}`. O JWT expira em
60 minutos.

Todos os eventos seguem o formato:

```json
{ "type": "<TIPO>", "timestamp": "<ISO 8601>", "data": { } }
```

| Tipo | Quando | `data` |
|---|---|---|
| `ORDER_ACCEPTED` | ordem validada, registrada e executada na simulação | `order_id`, `user_id`, `ticker`, `side`, `quantity`, `price`, `status`, `created_at` |
| `ORDER_REJECTED` | ativo desconhecido, saldo ou posição insuficientes | `order_id` nulo, `user_id`, `reason` |
| `PRICE_UPDATED` | preço de um ativo mudou | `ticker`, `price`, `change_percent` |
| `CLIENT_CONNECTED` | um investidor entrou no mercado (primeira aba aberta) | `username`, `online` (lista ordenada) |
| `CLIENT_DISCONNECTED` | um investidor saiu (última aba fechada, sem heartbeat ou travado) | `username`, `online` |

- `side`: `"BUY"` ou `"SELL"`.
- `ORDER_ACCEPTED` e `ORDER_REJECTED` são enviados apenas ao dono da ordem.
- `PRICE_UPDATED` é enviado a todos os clientes conectados, a cada atualização das cotações simuladas.
- `price` e `change_percent` são strings decimais; `quantity` é inteiro.
- No protótipo, `status` é `"FILLED"` e `created_at` é a data da ordem em ISO 8601 UTC.
- Erros REST `401` e `422` não geram `ORDER_REJECTED`.
- `CLIENT_CONNECTED` e `CLIENT_DISCONNECTED` vão para os outros investidores, não para quem entrou ou saiu. Abrir ou fechar uma aba extra não gera evento. `GET /presence` (autenticado) devolve `{"online": [...]}`.

### Modo experimental com livro de ofertas

Com `BOLSA_MATCHING=1`, `BOOK_UPDATED` é enviado a todos após uma ordem
aceita ou um cancelamento. Seu `data` contém apenas `ticker`. O cliente
consulta `GET /state` para obter o livro e seu estado privado. Neste modo,
a atualização do preço também chega por esse snapshot.

`/state` acrescenta `revision`, `available_balance`, `available_positions`,
`trades` (negociações da conta) e `books` (por ativo). Cada livro tem
`buy_orders` e `sell_orders`, com `price` e `quantity` agregados por nível.
`portfolio` informa `average_price` e `unrealized_profit` por ativo,
em strings decimais. Uma posição zerada tem `average_price` nulo.
Cada item de `assets` informa `volume`, a quantidade acumulada negociada.
A ordem pode ter estado `OPEN`, `PARTIALLY_FILLED`, `FILLED` ou `CANCELLED`
e inclui `remaining_quantity`. `POST /orders/{order_id}/cancel` cancela
o restante de uma ordem da conta autenticada e devolve `order` e `state`.

No modo experimental, `POST /orders` aceita o cabeçalho opcional
`Idempotency-Key` (1 a 128 caracteres). Se perder a resposta, repita a mesma
ordem com a mesma chave. Uma ordem nova recebe `201`. A repetição de uma
ordem já aceita recebe `200` com o estado atual e o mesmo ID, sem novo evento.
Reutilizar a chave com dados diferentes retorna `409`. A chave pertence à conta
e vale enquanto o estado do mercado estiver disponível. Sem
`BOLSA_MARKET_DB` ele é perdido no reinício. Com o SQLite experimental,
sessões, ordens e chaves são recuperadas juntas. Rejeições não reservam a
chave.

Se perder a confirmação, o Home Broker mantém a ordem original e oferece
o botão **Reenviar a mesma ordem** enquanto a sessão estiver ativa. A
confirmação pendente fica na página aberta e se perde ao recarregar.

### Exemplo

```json
{
  "type": "PRICE_UPDATED",
  "timestamp": "2026-10-21T14:30:00Z",
  "data": { "ticker": "PETR4", "price": "38.42", "change_percent": "-0.21" }
}
```

### Desconexão e reconexão

Detalhes e testes em [TOLERANCIA_FALHAS.md](TOLERANCIA_FALHAS.md).

- **Heartbeat:** o cliente envia o texto `ping` a cada 10 s e o servidor responde `pong`, fora do envelope de eventos. Qualquer mensagem do cliente renova seu sinal de vida.
- O servidor encerra com código `1001` a conexão que passa de `BOLSA_WS_IDLE_TIMEOUT` segundos (padrão 30) sem enviar nada, e com `1011` a que não consegue receber um evento em 2 s.
- O cliente considera a conexão morta se não receber nenhuma mensagem em 25 s e reconecta.
- **Reconexão:** espera exponencial com jitter (1 s, 2 s, 4 s... até 30 s, sorteando entre 50% e 100% do valor). A contagem volta a zero após uma conexão bem-sucedida.
- Ao conectar ou reconectar, o cliente busca o estado atual via GET `/state` (saldo, carteira, ordens e cotações), pois eventos enviados durante a queda não são reenviados.
- Ao receber eventos de ordens, o cliente também consulta `/state`; eventos de preço atualizam diretamente as cotações na tela.
- Token inválido ou expirado fecha o WebSocket com código `1008`. O cliente retorna ao login sem continuar tentando reconectar com esse token.
- O JWT continua válido após um reinício do backend, então o usuário é reconhecido sem novo login. Sem `BOLSA_MARKET_DB`, porém, o mercado volta ao estado inicial (carteira nova); com ele, saldo, carteira e ordens são recuperados.
- O servidor é a fonte da verdade; a tela do cliente tem consistência eventual e se corrige ao reconectar.

As ordens são enviadas por POST `/orders`, não pelo WebSocket.
O contrato REST e as instruções de execução estão em [PROTOTIPO_ORDENS.md](PROTOTIPO_ORDENS.md).
