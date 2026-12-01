import { useState, useEffect } from 'react';
import './App.css';

const orderStatuses = {
  OPEN: 'Aberta',
  PARTIALLY_FILLED: 'Parcialmente executada',
  FILLED: 'Executada',
  CANCELLED: 'Cancelada',
};

// Tolerância a falhas da conexão em tempo real (docs/TOLERANCIA_FALHAS.md).
const HEARTBEAT_MS = 10000;      // envia "ping" a cada 10 s
const HEARTBEAT_TIMEOUT_MS = 25000; // sem nenhuma mensagem por 25 s: conexão morta
const RETRY_BASE_MS = 1000;
const RETRY_MAX_MS = 30000;

function retryDelay(attempt) {
  const ceiling = Math.min(RETRY_MAX_MS, RETRY_BASE_MS * 2 ** attempt);
  return Math.round(ceiling * (0.5 + Math.random() * 0.5));
}

const money = new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' });

function newerState(current, incoming) {
  return current?.revision > incoming.revision ? current : incoming;
}

async function api(path, token, body, { key, signal } = {}) {
  const response = await fetch(`/api${path}`, {
    method: body ? 'POST' : 'GET',
    headers: {
      ...(body ? { 'Content-Type': 'application/json' } : {}),
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(key ? { 'Idempotency-Key': key } : {}),
    },
    ...(body ? { body: JSON.stringify(body) } : {}),
    signal,
  });
  const data = await response.json();
  if (!response.ok) {
    const detail = typeof data.detail === 'string' ? data.detail : 'Confira os campos informados.';
    const error = new Error(detail);
    error.status = response.status;
    throw error;
  }
  return data;
}

async function loginWithJwt(username, password) {
  const form = new URLSearchParams();
  form.append('username', username);
  form.append('password', password);

  const response = await fetch('/api/auth/login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body: form.toString(),
  });
  const data = await response.json();
  if (!response.ok) {
    const detail = typeof data.detail === 'string' ? data.detail : 'Usuário ou senha incorretos.';
    throw new Error(detail);
  }
  return data;
}

function App() {
  const [token, setToken] = useState('');
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [authMode, setAuthMode] = useState('login'); // 'login' | 'register'
  const [authInfo, setAuthInfo] = useState('');
  const [state, setState] = useState(null);
  const [busy, setBusy] = useState(false);
  const [pendingOrder, setPendingOrder] = useState(null);
  const [error, setError] = useState('');
  const [syncError, setSyncError] = useState('');
  const [connection, setConnection] = useState('connecting');
  const [online, setOnline] = useState([]);
  const [notice, setNotice] = useState('');
  const isLoggedIn = Boolean(token && state);
  const saldo = Number(state?.available_balance ?? state?.balance ?? 0);
  const carteira = state?.positions ?? {};
  const ativos = (state?.assets ?? []).map(asset => ({
    ticker: asset.ticker, nome: asset.name, preco: Number(asset.price),
    precoAbertura: Number(asset.opening_price), historico: asset.history.map(Number),
    volume: asset.volume,
  }));
  const ordens = state?.orders ?? [];
  const patrimonioTotal = Number(state?.equity ?? 0);
  const [tickerSelecionado, setTickerSelecionado] = useState('PETR4');
  const [lado, setLado] = useState('BUY');
  const [quantidade, setQuantidade] = useState('');
  const [preco, setPreco] = useState('38.50');
  const book = state?.books?.[tickerSelecionado];
  const retryableOrder = pendingOrder?.token === token ? pendingOrder : null;

  useEffect(() => {
    if (!token) return;
    let socket;
    let retryTimer;
    let pingTimer;
    let watchdog;
    let attempt = 0;
    let lostAt = null;
    let closedByUser = false;

    const resync = async () => {
      try {
        const incoming = await api('/state', token);
        if (closedByUser) return;
        setState(current => newerState(current, incoming));
        setSyncError('');
      } catch (err) {
        if (!closedByUser) setSyncError(err.message);
      }
    };

    const refreshPresence = async () => {
      try {
        const data = await api('/presence', token);
        if (!closedByUser) setOnline(data.online);
      } catch {
        // Presença é informativa
      }
    };

    const applyPrice = ({ ticker, price, change_percent }) => {
      setState(current => {
        if (!current) return current;
        const assets = current.assets.map(asset => asset.ticker !== ticker ? asset : {
          ...asset, price, change_percent, history: [...asset.history, price].slice(-15),
        });
        const equity = Number(current.balance) + assets.reduce(
          (total, asset) => total + Number(asset.price) * (current.positions[asset.ticker] ?? 0), 0);
        return { ...current, assets, equity };
      });
    };

    const armWatchdog = () => {
      clearTimeout(watchdog);
      watchdog = setTimeout(() => {
        socket?.close(4000, 'Heartbeat expirado');
      }, HEARTBEAT_TIMEOUT_MS);
    };

    const stopTimers = () => {
      clearInterval(pingTimer);
      clearTimeout(watchdog);
    };

    const connect = () => {
      const protocol = window.location.protocol === 'https:' ? 'wss' : 'ws';
      socket = new WebSocket(`${protocol}://${window.location.host}/api/ws?token=${encodeURIComponent(token)}`);
      const current = socket;

      socket.onopen = () => {
        attempt = 0;
        setConnection('online');
        if (lostAt) {
          const seconds = ((Date.now() - lostAt) / 1000).toFixed(1);
          setNotice(`Conexão restabelecida após ${seconds} s. Estado sincronizado com o servidor.`);
          lostAt = null;
        }
        armWatchdog();
        pingTimer = setInterval(() => {
          if (current.readyState === WebSocket.OPEN) current.send('ping');
        }, HEARTBEAT_MS);
        resync();
        refreshPresence();
      };

      socket.onmessage = (message) => {
        armWatchdog();
        if (message.data === 'pong') return;
        const event = JSON.parse(message.data);
        if (event.type === 'PRICE_UPDATED') applyPrice(event.data);
        if (['ORDER_ACCEPTED', 'ORDER_REJECTED', 'BOOK_UPDATED'].includes(event.type)) resync();
        if (['CLIENT_CONNECTED', 'CLIENT_DISCONNECTED'].includes(event.type)) {
          setOnline(event.data.online);
          const verb = event.type === 'CLIENT_CONNECTED' ? 'entrou no' : 'saiu do';
          setNotice(`${event.data.username} ${verb} mercado.`);
        }
      };

      socket.onclose = (event) => {
        stopTimers();
        if (closedByUser || current !== socket) return;
        if (event.code === 1008) {
          closedByUser = true;
          setToken('');
          setState(null);
          setConnection('connecting');
          setError('Sua sessão expirou. Faça login novamente.');
          return;
        }
        lostAt = lostAt ?? Date.now();
        const delay = retryDelay(attempt);
        attempt += 1;
        setConnection('reconnecting');
        setNotice(`Conexão perdida. Nova tentativa em ${(delay / 1000).toFixed(1)} s (tentativa ${attempt}).`);
        retryTimer = setTimeout(connect, delay);
      };
    };

    connect();
    return () => {
      closedByUser = true;
      stopTimers();
      clearTimeout(retryTimer);
      socket?.close();
    };
  }, [token]);

  const handleAuthSubmit = async (e) => {
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    setError('');
    setAuthInfo('');

    const cleanUser = username.trim();
    try {
      if (authMode === 'register') {
        await api('/auth/register', '', { username: cleanUser, password });
        setAuthInfo('Conta criada com sucesso! Entrando no mercado...');
      }

      const session = await loginWithJwt(cleanUser, password);
      const initial = await api('/state', session.access_token);
      setState(initial);
      setPendingOrder(null);
      setSyncError('');
      setPassword('');
      setToken(session.access_token);
      const asset = initial.assets.find(a => a.ticker === tickerSelecionado);
      if (asset) setPreco(Number(asset.price).toFixed(2));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const handleEnviarOrdem = async (e) => {
    e.preventDefault();
    if (busy || retryableOrder) return;
    const quantity = Number(quantidade);
    if (!Number.isSafeInteger(quantity) || quantity <= 0 || quantity > 1000000
        || !/^\d+(\.\d{1,2})?$/.test(preco) || Number(preco) <= 0) {
      setError('Informe quantidade inteira positiva (até 1.000.000) e preço positivo com até duas casas decimais.');
      return;
    }
    const command = { ticker: tickerSelecionado, side: lado, quantity, price: preco };
    const key = book ? Array.from(crypto.getRandomValues(new Uint8Array(16)),
      byte => byte.toString(16).padStart(2, '0')).join('') : undefined;
    await submitOrder({ command, key, token });
  };

  const submitOrder = async (submission) => {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      const result = await api('/orders', submission.token, submission.command, {
        key: submission.key,
        signal: AbortSignal.timeout(10000),
      });
      if (!result?.order || !result.state) throw new Error('Resposta incompleta.');
      setState(current => newerState(current, result.state));
      setPendingOrder(null);
      setQuantidade('');
    } catch (err) {
      const rejected = [400, 401, 403, 409, 422].includes(err.status);
      if (!rejected && submission.key) {
        setPendingOrder(submission);
      } else {
        setPendingOrder(null);
        setError(rejected ? err.message : 'Não foi possível confirmar o envio. Consulte o histórico antes de repetir.');
      }
    } finally {
      setBusy(false);
    }
  };

  const cancelOrder = async (orderId) => {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      const result = await api(`/orders/${encodeURIComponent(orderId)}/cancel`, token, {});
      setState(current => newerState(current, result.state));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  // Tela de Login / Cadastro com JWT + SQLite
  if (!isLoggedIn) {
    return (
      <div className="login-page">
        <form onSubmit={handleAuthSubmit} className="login-card">
          <div className="login-brand">
            <h1 className="login-title"><span className="hb-mark" aria-hidden="true" /> SD Investimentos</h1>
            <p className="login-subtitle">Simulador de bolsa multiplayer</p>
          </div>

          <div className="login-tabs" role="group" aria-label="Modo de acesso">
            <button
              type="button"
              disabled={busy}
              className={authMode === 'login' ? 'active' : ''}
              onClick={() => { setAuthMode('login'); setError(''); setAuthInfo(''); }}
            >
              Entrar
            </button>
            <button
              type="button"
              disabled={busy}
              className={authMode === 'register' ? 'active' : ''}
              onClick={() => { setAuthMode('register'); setError(''); setAuthInfo(''); }}
            >
              Criar conta
            </button>
          </div>

          <label htmlFor="login-username" className="login-label">Usuário</label>
          <input
            id="login-username"
            className="login-input"
            type="text"
            required
            minLength={3}
            maxLength={60}
            autoFocus
            autoComplete="username"
            disabled={busy}
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            placeholder="Ex.: yasmim"
          />

          <label htmlFor="login-password" className="login-label login-label-gap">
            Senha
          </label>
          <input
            id="login-password"
            className="login-input"
            type="password"
            required
            minLength={4}
            autoComplete={authMode === 'login' ? 'current-password' : 'new-password'}
            disabled={busy}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder="Digite sua senha"
          />

          {error && <p role="alert" className="login-error">{error}</p>}
          {authInfo && <p className="login-info">{authInfo}</p>}

          <button
            type="submit"
            disabled={busy || !username.trim() || !password}
            className="login-button"
          >
            {busy
              ? 'Autenticando...'
              : authMode === 'login'
                ? 'Entrar no mercado'
                : 'Cadastrar e entrar'}
          </button>

          <p className="login-hint">
            Autenticação segura via JWT e banco SQLite. Saldo inicial de R$ 1.000,00.
          </p>
        </form>
      </div>
    );
  }

  // Tela do Home Broker
  const portfolio = state.portfolio ?? {};
  const disponivel = state.available_positions ?? carteira;
  const resultadoCarteira = Object.values(portfolio)
    .reduce((total, item) => total + Number(item?.unrealized_profit ?? 0), 0);
  const ordensAbertas = ordens.filter(o => (o.remaining_quantity ?? 0) > 0).length;
  const ladoDaOrdem = Object.fromEntries(ordens.map(o => [o.order_id, o.side]));
  const negociacoes = state.trades ?? null;
  const ativoSelecionado = ativos.find(a => a.ticker === tickerSelecionado);

  const selecionarAtivo = (ticker) => {
    setTickerSelecionado(ticker);
    const ativo = ativos.find(a => a.ticker === ticker);
    if (ativo) setPreco(ativo.preco.toFixed(2));
  };

  const sinal = (valor) => (valor > 0 ? 'up' : valor < 0 ? 'down' : '');
  const statusConexao = connection === 'online' ? 'Tempo real' : connection === 'reconnecting' ? 'Reconectando' : 'Conectando';

  // Livro: níveis de compra e venda lado a lado, com barra proporcional à quantidade.
  const compras = book?.buy_orders ?? [];
  const vendas = book?.sell_orders ?? [];
  const maiorNivel = Math.max(1, ...compras.map(l => l.quantity), ...vendas.map(l => l.quantity));
  const linhasLivro = Math.max(compras.length, vendas.length);
  const spread = compras.length && vendas.length ? Number(vendas[0].price) - Number(compras[0].price) : null;

  return (
    <div className="hb">
      <header className="hb-topbar">
        <div className="hb-brand">
          <span className="hb-mark" aria-hidden="true" />
          SD Investimentos
        </div>
        <div className="hb-topbar-right">
          <span className={`hb-status hb-status-${connection}`}>{statusConexao}</span>
          {connection === 'online' && online.length > 0 && (
            <span className="hb-muted" title={online.join(', ')}>
              {online.length} {online.length === 1 ? 'investidor online' : 'investidores online'}
            </span>
          )}
          <span className="hb-user">{username}</span>
          <button
            type="button"
            className="hb-btn-ghost"
            disabled={busy}
            onClick={() => { setToken(''); setState(null); setError(''); setConnection('connecting'); }}
          >
            Sair
          </button>
        </div>
      </header>

      <main className="hb-main">
        <p className="demo-note">
          <span>{book ? 'Negociação entre investidores' : 'Execução imediata simulada'}</span>
          <span>{book ? 'Cotação pelo último negócio' : 'Cotações compartilhadas, a cada 3 segundos'}</span>
        </p>

        {error && <p role="alert" className="hb-banner hb-banner-error">{error}</p>}
        {syncError && <p role="alert" className="hb-banner hb-banner-error">Falha na atualização: {syncError}</p>}
        {notice && (
          <p role="status" aria-live="polite" className={`hb-banner ${connection === 'online' ? 'hb-banner-info' : 'hb-banner-warn'}`}>
            {notice}
          </p>
        )}
        {retryableOrder && (
          <div role="alert" className="hb-banner hb-banner-warn hb-banner-action">
            <span>O resultado do envio é incerto. Você pode reenviar a mesma ordem sem duplicá-la nesta sessão.</span>
            <button type="button" className="hb-btn-small" disabled={busy} onClick={() => submitOrder(retryableOrder)}>
              Reenviar a mesma ordem
            </button>
          </div>
        )}

        <section className="hb-stats">
          <div className="hb-stat">
            <span className="hb-label">Saldo disponível</span>
            <strong className="hb-num">{money.format(saldo)}</strong>
          </div>
          <div className="hb-stat">
            <span className="hb-label">Patrimônio total</span>
            <strong className="hb-num">{money.format(patrimonioTotal)}</strong>
          </div>
          <div className="hb-stat">
            <span className="hb-label">Resultado da carteira</span>
            <strong className={`hb-num ${sinal(resultadoCarteira)}`}>
              {resultadoCarteira > 0 ? '+' : ''}{money.format(resultadoCarteira)}
            </strong>
          </div>
          <div className="hb-stat">
            <span className="hb-label">Ordens abertas</span>
            <strong className="hb-num">{ordensAbertas}</strong>
          </div>
        </section>

        <div className="hb-grid">
          <div className="hb-col">
            <section className="hb-card">
              <div className="hb-card-head">
                <h3>Mercado</h3>
                <span className="hb-muted">Clique em um ativo para negociar</span>
              </div>
              <div className="hb-scroll">
              <table className="hb-table">
                <thead>
                  <tr>
                    <th>Ativo</th>
                    <th className="num">Preço</th>
                    <th className="num">Variação</th>
                    {book && <th className="num">Volume</th>}
                    <th>Tendência</th>
                  </tr>
                </thead>
                <tbody>
                  {ativos.map(a => {
                    const variacao = ((a.preco - a.precoAbertura) / a.precoAbertura) * 100;
                    const max = Math.max(...a.historico);
                    const min = Math.min(...a.historico);
                    const faixa = max - min || 1;
                    const pontos = a.historico
                      .map((p, i) => `${(i / Math.max(1, a.historico.length - 1)) * 80},${22 - ((p - min) / faixa) * 20}`)
                      .join(' ');
                    return (
                      <tr
                        key={a.ticker}
                        className={`hb-row-click ${a.ticker === tickerSelecionado ? 'selected' : ''}`}
                        onClick={() => selecionarAtivo(a.ticker)}
                      >
                        <td>
                          <strong>{a.ticker}</strong>
                          <span className="hb-sub">{a.nome}</span>
                        </td>
                        <td className="num hb-strong">{money.format(a.preco)}</td>
                        <td className={`num ${sinal(variacao)}`}>
                          {variacao > 0 ? '+' : ''}{variacao.toFixed(2)}%
                        </td>
                        {book && <td className="num">{a.volume?.toLocaleString('pt-BR') ?? '—'}</td>}
                        <td>
                          <svg className={`hb-spark ${sinal(variacao)}`} width="80" height="24" viewBox="0 0 80 24" aria-hidden="true">
                            <polyline points={pontos} fill="none" strokeWidth="1.5" />
                          </svg>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
              </div>
            </section>

            {book && (
              <section className="hb-card">
                <div className="hb-card-head">
                  <h3>Livro de ofertas · {tickerSelecionado}</h3>
                  <span className="hb-muted">
                    {spread != null ? `Spread ${money.format(spread)}` : 'Sem spread'}
                  </span>
                </div>
                {linhasLivro === 0 ? (
                  <p className="hb-empty">Nenhuma oferta aberta para {tickerSelecionado}.</p>
                ) : (
                  <table className="hb-table hb-book">
                    <thead>
                      <tr>
                        <th className="num">Qtd.</th>
                        <th className="num">Compra</th>
                        <th>Venda</th>
                        <th>Qtd.</th>
                      </tr>
                    </thead>
                    <tbody>
                      {Array.from({ length: linhasLivro }, (_, i) => {
                        const c = compras[i];
                        const v = vendas[i];
                        return (
                          <tr key={i}>
                            <td className="num hb-depth buy" style={{ '--w': c ? `${(c.quantity / maiorNivel) * 100}%` : '0%' }}>
                              {c?.quantity ?? ''}
                            </td>
                            <td className="num up hb-price" onClick={() => c && setPreco(Number(c.price).toFixed(2))}>
                              {c ? Number(c.price).toFixed(2) : ''}
                            </td>
                            <td className="down hb-price" onClick={() => v && setPreco(Number(v.price).toFixed(2))}>
                              {v ? Number(v.price).toFixed(2) : ''}
                            </td>
                            <td className="hb-depth sell" style={{ '--w': v ? `${(v.quantity / maiorNivel) * 100}%` : '0%' }}>
                              {v?.quantity ?? ''}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                )}
                <p className="hb-foot">
                  Você pode vender até {disponivel[tickerSelecionado] ?? 0} {tickerSelecionado}. Clique em um preço para usá-lo na ordem.
                </p>
              </section>
            )}
          </div>

          <div className="hb-col">
            <section className="hb-card">
              <div className="hb-card-head">
                <h3>Enviar ordem</h3>
                {ativoSelecionado && <span className="hb-muted">Último: {money.format(ativoSelecionado.preco)}</span>}
              </div>
              <form onSubmit={handleEnviarOrdem} className="hb-form">
                <div className="hb-side" role="group" aria-label="Operação">
                  <button type="button" disabled={busy} className={lado === 'BUY' ? 'active buy' : ''} onClick={() => setLado('BUY')}>Compra</button>
                  <button type="button" disabled={busy} className={lado === 'SELL' ? 'active sell' : ''} onClick={() => setLado('SELL')}>Venda</button>
                </div>
                <label className="hb-field">
                  <span>Ativo</span>
                  <select disabled={busy} value={tickerSelecionado} onChange={e => selecionarAtivo(e.target.value)}>
                    {ativos.map(a => <option key={a.ticker} value={a.ticker}>{a.ticker} · {a.nome}</option>)}
                  </select>
                </label>
                <div className="hb-row2">
                  <label className="hb-field">
                    <span>Quantidade</span>
                    <input type="number" required min="1" max="1000000" step="1" disabled={busy} placeholder="0" value={quantidade} onChange={e => setQuantidade(e.target.value)} />
                  </label>
                  <label className="hb-field">
                    <span>Preço limite (R$)</span>
                    <input type="number" required min="0.01" max="9999999999.99" step="0.01" disabled={busy} value={preco} onChange={e => setPreco(e.target.value)} />
                  </label>
                </div>
                <p className="hb-total">
                  Total estimado <strong className="hb-num">{money.format((Number(quantidade) || 0) * (Number(preco) || 0))}</strong>
                </p>
                <button type="submit" className={`hb-submit ${lado === 'BUY' ? 'buy' : 'sell'}`} disabled={busy || Boolean(retryableOrder)}>
                  {lado === 'BUY' ? 'Enviar ordem de compra' : 'Enviar ordem de venda'}
                </button>
              </form>
            </section>

            <section className="hb-card">
              <div className="hb-card-head"><h3>Carteira</h3></div>
              <table className="hb-table">
                <thead>
                  <tr>
                    <th>Ativo</th>
                    <th className="num">Qtd.</th>
                    <th className="num">Preço médio</th>
                    <th className="num">Resultado</th>
                  </tr>
                </thead>
                <tbody>
                  {Object.entries(carteira).map(([ticker, qtd]) => {
                    const item = portfolio[ticker];
                    const resultado = Number(item?.unrealized_profit ?? 0);
                    return (
                      <tr key={ticker}>
                        <td><strong>{ticker}</strong></td>
                        <td className="num">{qtd}</td>
                        <td className="num">{item?.average_price != null ? money.format(item.average_price) : '—'}</td>
                        <td className={`num ${sinal(resultado)}`}>
                          {item?.average_price != null ? `${resultado > 0 ? '+' : ''}${money.format(resultado)}` : '—'}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </section>
          </div>
        </div>

        <section className="hb-card">
          <div className="hb-card-head"><h3>Histórico de ordens</h3></div>
          {ordens.length === 0 ? (
            <p className="hb-empty">Nenhuma ordem enviada até o momento.</p>
          ) : (
            <div className="hb-scroll">
              <table className="hb-table">
                <thead>
                  <tr>
                    <th>Data/hora</th>
                    <th>Ativo</th>
                    <th>Operação</th>
                    <th className="num">Solicitada</th>
                    <th className="num">Executada</th>
                    <th className="num">Restante</th>
                    <th className="num">Preço</th>
                    <th>Status</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {ordens.map(o => (
                    <tr key={o.order_id}>
                      <td className="hb-muted" title={o.order_id}>{new Date(o.created_at).toLocaleString('pt-BR')}</td>
                      <td><strong>{o.ticker}</strong></td>
                      <td><span className={`hb-tag ${o.side === 'BUY' ? 'buy' : 'sell'}`}>{o.side === 'BUY' ? 'Compra' : 'Venda'}</span></td>
                      <td className="num">{o.quantity}</td>
                      <td className="num">{o.quantity - (o.remaining_quantity ?? 0) - (o.cancelled_quantity ?? 0)}</td>
                      <td className="num">{o.remaining_quantity ?? 0}</td>
                      <td className="num">{money.format(o.price)}</td>
                      <td><span className={`hb-state hb-state-${o.status.toLowerCase()}`}>{orderStatuses[o.status] ?? o.status}</span></td>
                      <td className="num">
                        {o.remaining_quantity > 0 && (
                          <button type="button" className="hb-btn-small" disabled={busy} onClick={() => cancelOrder(o.order_id)}>Cancelar</button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        {negociacoes && (
          <section className="hb-card">
            <div className="hb-card-head"><h3>Minhas negociações</h3></div>
            {negociacoes.length === 0 ? (
              <p className="hb-empty">Nenhuma negociação realizada.</p>
            ) : (
              <div className="hb-scroll">
                <table className="hb-table">
                  <thead>
                    <tr>
                      <th>Data/hora</th>
                      <th>Ativo</th>
                      <th>Lado</th>
                      <th className="num">Qtd.</th>
                      <th className="num">Preço</th>
                      <th className="num">Total</th>
                    </tr>
                  </thead>
                  <tbody>
                    {[...negociacoes].reverse().map(trade => {
                      const side = ladoDaOrdem[trade.incoming_order_id] ?? ladoDaOrdem[trade.resting_order_id];
                      return (
                        <tr key={trade.trade_id}>
                          <td className="hb-muted">{new Date(trade.created_at).toLocaleString('pt-BR')}</td>
                          <td><strong>{trade.ticker}</strong></td>
                          <td>{side && <span className={`hb-tag ${side === 'BUY' ? 'buy' : 'sell'}`}>{side === 'BUY' ? 'Compra' : 'Venda'}</span>}</td>
                          <td className="num">{trade.quantity}</td>
                          <td className="num">{money.format(trade.price)}</td>
                          <td className="num">{money.format(Number(trade.price) * trade.quantity)}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        )}
      </main>
    </div>
  );
}

export default App;