# Relatório de Escalabilidade e Baseline (E1, E2, E3)

**Aluno:** Augusto César Honorato dos Santos
**Disciplina:** Sistemas Distribuídos - COMP0470
**Data:** 30/11/2026

## 1. Objetivo
Este documento descreve os experimentos de escalabilidade (E1, E2 e E3) e a coleta do Baseline do Simulador de Bolsa de Valores. O objetivo é analisar o comportamento do sistema sob diferentes cargas de usuários simultâneos, avaliando latência, throughput e integridade dos dados.

## 2. Metodologia
Os testes foram executados no ambiente local (Windows), utilizando o backend em Python (FastAPI/Uvicorn) com o motor de negociação habilitado (`BOLSA_MATCHING=1`). O banco de dados utilizado foi o SQLite.

A ferramenta utilizada foi o script `load_test.py`, que simula múltiplos investidores enviando ordens de compra e venda simultâneas para o mesmo ativo (PETR4) e valida as invariantes de saldo e livro de ofertas ao final de cada rodada.

**Cenários testados:**
- **Baseline:** 2 usuários simultâneos (mínimo exigido pelo script para haver compra e venda).
- **E1:** 5 usuários simultâneos (carga leve).
- **E2:** 20 usuários simultâneos (carga média).
- **E3:** 50 usuários simultâneos (carga alta).

## 3. Resultados Obtidos

Abaixo estão os dados consolidados de latência e vazão para cada cenário, extraídos do arquivo `meus_testes_carga.json`.

| Cenário | Usuários | Latência Média (ms) | Latência p95 (ms) | Latência Máxima (ms) | Throughput (ordens/s) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Baseline** | 2 | 20.77 | 108.72 | 108.72 | 32.13 |
| **E1** | 5 | 17.18 | 26.51 | 27.76 | 119.84 |
| **E2** | 20 | 132.20 | 250.09 | 264.50 | 83.60 |
| **E3** | 50 | 337.18 | 639.42 | 682.79 | 82.42 |

### 3.1 Consumo de Recursos (CPU e Memória)
Durante a execução do cenário E3 (50 usuários), o processo do servidor Python apresentou picos de CPU em torno de **10%** e consumo de memória RAM de aproximadamente **80 MB**. *(Nota: Valores estimados com base na execução local; o ambiente conteinerizado pode apresentar valores diferentes).*

## 4. Análise dos Resultados
1. **Comportamento da Latência:** Observa-se um aumento expressivo na latência a partir do cenário E2 (20 usuários). No cenário E3 (50 usuários), a latência p95 atinge 639 ms. Isso indica que o banco SQLite e o lock de concorrência começam a se tornar gargalos sob alta carga.
2. **Throughput:** A vazão atinge o pico no cenário E1 (119 ordens/s) e depois se estabiliza em torno de 82 ordens/s nos cenários mais pesados. Isso demonstra que o servidor FastAPI consegue processar a carga, mas o tempo de resposta cresce.
3. **Integridade e Concorrência:** Em **todos** os cenários, o campo `"errors"` retornou vazio (`[]`). Isso valida que a estratégia de *locks* implementada no *Matching Engine* está correta, garantindo a atomicidade das negociações e a conservação de saldos e ativos, sem condições de corrida.

## 5. Conclusão
O sistema demonstrou escalabilidade satisfatória para os cenários propostos (até 50 usuários). Para a Parte 3, recomenda-se a migração do banco de dados para PostgreSQL ou a implementação de cache (Redis) para o livro de ofertas, visando reduzir a latência em cenários de alta carga (100+ usuários).