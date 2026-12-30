# Etapa 2: extração, comparação e fila. Plano de implementação

**Goal:** levar uma fatura em PDF até as divergências encontradas, passando por uma fila no PostgreSQL que não perde nem repete trabalho quando algo cai.

**Architecture:** o domínio (regras e estados) é código puro, sem banco, rede ou IA. ERP, modelo de IA e PostgreSQL ficam atrás de interfaces. Um worker retira tarefas da fila e grava resultado, próxima tarefa e evento na mesma transação.

**Tech Stack:** o da etapa 1, mais PostgreSQL 17, psycopg 3 (SQL direto, sem ORM), httpx e pypdf. O modelo é qualquer API compatível com a da OpenAI; padrão Ollama com `qwen2.5:7b`.

**Spec:** [`docs/design.md`](../design.md), seções 5.1 a 5.3, 6 e 6.1.

## Global Constraints

- Código, documentação pública e commits em inglês; valores em dólar.
- Dinheiro é `Decimal`, nunca `float`. A IA só copia textos do documento; quem converte e calcula é o código.
- `invoice_desk.domain` só importa a biblioteca padrão, Pydantic e ele mesmo.
- O sistema nunca lê `data/answer_keys/`. Só `src/evaluation/` lê, e nesta etapa só o grupo `dev`.
- Nenhum gasto com IA. Chaves só em `.env`, fora do Git e dos logs.
- Os testes automáticos usam um modelo falso e um PostgreSQL real. Sem banco, os testes de banco falham na CI em vez de serem pulados.
- Portas só em `127.0.0.1`: ERP 8100, PostgreSQL 5433.
- Nenhum `git push` sem pedido de Davi.

## Decisões que o design deixava em aberto

1. **Valores extraídos chegam como texto impresso.** O modelo devolve `"13.902,42"`; o código converte. Valor ou data ambígua leva à revisão, nunca a um palpite.
2. **Todo campo extraído precisa existir no texto do PDF**, ignorando espaços. Código de item com espaço é recusado: em um teste com duas faturas, o modelo devolveu `LED panel 20W JL-4433` como código, e as somas fechavam mesmo assim.
3. **Uma segunda tentativa de extração**, com os erros da primeira. Depois disso, `needs_review` com o motivo.
4. **Uma comparação por vez para cada fornecedor**, não só por PO. Uma fatura reenviada pode citar outro PO, e duas cópias comparadas ao mesmo tempo não se veriam. O bloqueio só cobre a gravação, nunca chamadas ao ERP ou à IA.
5. **Faturas do próprio sistema** contam para duplicidade só depois de comparadas. Assim, a primeira passa e a segunda é acusada. `matched_at` guarda só a primeira comparação, e repetir a comparação da primeira continua sem ver a segunda. O consumo de quantidade por faturas aceitas entra na etapa 5, junto com as decisões.
6. **O valor em risco** é informado por divergência, para a tela de fila. Preço e quantidade na mesma linha podem se sobrepor; não devem ser somados.
7. **Entrada por linha de comando** nesta etapa. A API de envio nasce com as telas, na etapa 5.
8. **Com divergência, a fatura para em `investigating`** e a tarefa `investigate` espera na fila. A etapa 3 cria quem a executa.

## Review Focus

1. O mesmo item em duas linhas da fatura: as quantidades são somadas antes de comparar. (Tarefa 2)
2. O worker cai depois de reservar a tarefa: outro a retoma, e o antigo, se voltar, não grava nada. (Tarefa 6)
3. O ERP passa minutos fora do ar: a tarefa espera e tenta de novo, sem acusar divergência falsa. (Tarefas 3 e 7)
4. O PO existe, mas é de outro fornecedor: revisão com motivo claro, sem comparação. (Tarefa 7)
5. A fatura traz uma instrução escondida na nota: os campos extraídos continuam iguais aos impressos. (Tarefa 8)

## Ordem

```
1 contratos ─┬─ 2 regras de comparação ─────────────┐
             ├─ 3 cliente do ERP ───────────────────┤
             ├─ 4 extração ─────────────────────────┼─ 7 worker ─ 8 medição e docs
             └─ 5 banco ─── 6 fila de tarefas ──────┘
```

As tarefas 2, 3, 4 e 5 não dependem umas das outras.

---

### Task 1: Estados e contratos do domínio

**Files:** Create `src/invoice_desk/domain/states.py`, `src/invoice_desk/domain/matching.py`. Test `tests/domain/test_states.py`, `tests/domain/test_boundaries.py`.

**Interfaces, Produces:**

`states.py`
- `InvoiceState(StrEnum)`: `received, extracting, matching, investigating, needs_review, reviewed, failed`
- `ReviewReason(StrEnum)`: `no_discrepancies, invalid_extraction, supplier_not_found, po_not_found, po_supplier_mismatch`
- `InvalidTransition(ValueError)`; `advance(current: InvoiceState, target: InvoiceState) -> InvoiceState`

`matching.py`
- `MatchingLimits(price_tolerance: Decimal = Decimal("0.01"), duplicate_window_days: int = 90)`
- `History(posted: tuple[PostedInvoice, ...] = (), in_progress: tuple[Invoice, ...] = ())`, só do fornecedor da fatura; `in_progress` conta apenas para duplicidade
- `Discrepancy(type: DiscrepancyType, sku: str | None, amount_at_risk: Money, duplicate_of: str | None = None)`
- `normalize_invoice_number(number: str) -> str`
- `match_invoice(invoice: Invoice, purchase_order: PurchaseOrder, receipts: Sequence[Receipt], history: History, limits: MatchingLimits = MatchingLimits()) -> tuple[Discrepancy, ...]`

As duas funções de `matching.py` nascem com `raise NotImplementedError`; a Tarefa 2 as implementa.

**Transições permitidas:** `received→extracting|failed`; `extracting→matching|needs_review|failed`; `matching→investigating|needs_review|failed`; `investigating→needs_review|failed`; `needs_review→reviewed|matching`; `failed→extracting|matching|investigating`. `reviewed` é final.

- [ ] **Step 1: testes que falham:** cada transição permitida funciona; todas as outras combinações levantam `InvalidTransition`; nenhum arquivo de `domain` importa algo fora da biblioteca padrão, `pydantic` e `invoice_desk.domain` (verificado com `ast`).
- [ ] **Step 2:** `pytest tests/domain -q`. Esperado: falha de importação.
- [ ] **Step 3:** implementar.
- [ ] **Step 4:** rodar de novo. Esperado: passa.
- [ ] **Step 5:** commit `feat: add invoice states and matching contracts`.

### Task 2: Regras de comparação

**Files:** Modify `src/invoice_desk/domain/matching.py`. Test `tests/domain/test_matching.py`, `tests/datagen/test_matching_on_dataset.py`.

**Consumes:** contratos da Tarefa 1. **Produces:** as duas funções implementadas.

**Regras:** as da seção 5.3 do design, com estes detalhes:
- Número normalizado: ignora maiúsculas, espaços, pontuação e zeros à esquerda de cada grupo de dígitos. Grupos continuam separados: `INV-1-23` e `INV-12-3` são diferentes.
- Limites são inclusivos: exatamente 1% não é divergência de preço; exatamente 90 dias ainda é duplicata.
- O resultado tem no máximo uma divergência por tipo e item, na ordem em que os itens aparecem na fatura; em cada item, preço antes de quantidade.
- `amount_at_risk`: preço, (cobrado − pedido) × quantidade, ou zero se a cobrança for menor; quantidade, excesso × preço cobrado; duplicada, total da fatura; item desconhecido, soma das linhas do item.

- [ ] **Step 1: testes que falham**, em blocos que podem ser resolvidos um por vez:

| Bloco | Casos |
|---|---|
| `TestNormalizeNumber` | `INV-008528` = `inv 8528` = `Inv. 8528`; `INV-1` ≠ `CR-1`; `INV-1-23` ≠ `INV-12-3` |
| `TestUnknownItem` | item fora do PO gera só `unknown_item`; o mesmo item em duas linhas gera uma divergência com a soma |
| `TestPrice` | exatamente 1% passa; um centavo acima acusa; cobrança menor acusa com valor zero |
| `TestQuantity` | sem recebimento, tudo é excesso; duas entregas somam; avariadas não contam; nota lançada consome; cancelada não consome; nota de outro PO não consome; duas linhas do mesmo item somam |
| `TestDuplicate` | mesmo número; mesmo conteúdo em 90 dias; 91 dias não; ordem das linhas não importa; cancelada não conta; `in_progress` conta; duplicada é a única divergência |
| `TestCombined` | preço e quantidade no mesmo item; fatura correta devolve `()` |

- [ ] **Step 2:** `test_matching_on_dataset.py` compara `match_invoice` com o gabarito nas 180 faturas e, se falhar, mostra só quantas faturas erraram por tipo.
- [ ] **Step 3:** `pytest tests/domain/test_matching.py -q`. Esperado: `NotImplementedError` em todos.
- [ ] **Step 4:** implementar um bloco por vez, na ordem da tabela: `pytest tests/domain/test_matching.py -k TestPrice -q`.
- [ ] **Step 5:** `pytest tests/domain tests/datagen/test_matching_on_dataset.py -q`. Esperado: tudo passa, com 180 de 180.
- [ ] **Step 6:** commit `feat: match invoices against orders and receipts`.

### Task 3: Cliente do ERP

**Files:** Create `src/invoice_desk/application/ports.py`, `src/invoice_desk/adapters/erp.py`. Test `tests/adapters/test_erp.py`.

**Interfaces, Produces:**
- `ports.py`: `ErpGateway(Protocol)` com `find_supplier(name) -> Supplier | None`, `purchase_order(po_number) -> PurchaseOrder | None`, `receipts(po_number) -> tuple[Receipt, ...]`, `posted_invoices(supplier_id) -> tuple[PostedInvoice, ...]`; `TemporaryFailure(Exception)`
- `HttpErp(client: httpx.Client, attempts: int = 4, sleep: Callable[[float], None] = time.sleep)`

**Regras:** timeout de 5 s; 503, timeout e falha de conexão são repetidos, respeitando `Retry-After` até 5 s; esgotadas as tentativas, `TemporaryFailure`. 404 vira `None` em `find_supplier` e `purchase_order`. Outro 4xx é erro de programação e não é repetido. Mais de um fornecedor com o mesmo nome é erro, não escolha. Identificadores são codificados na URL.

- [ ] **Step 1: testes que falham**, com `httpx.MockTransport` e contra o app real do ERP simulado: 503 seguido de sucesso; quatro 503 viram `TemporaryFailure`; `Retry-After: 60` espera 5 s; 404 não repete; PO com `/` no número não muda a rota.
- [ ] **Step 2:** `pytest tests/adapters/test_erp.py -q`. Esperado: falha de importação.
- [ ] **Step 3:** implementar e mover `httpx` e `pypdf` para as dependências do pacote.
- [ ] **Step 4:** rodar de novo. Esperado: passa.
- [ ] **Step 5:** commit `feat: add ERP client that survives failures`.

### Task 4: Extração

**Files:** Create `src/invoice_desk/application/extraction.py`, `src/invoice_desk/application/parsing.py`, `src/invoice_desk/adapters/llm.py`, `src/invoice_desk/adapters/pdf.py`, `.env.example`. Test `tests/application/test_parsing.py`, `tests/application/test_extraction.py`, `tests/adapters/test_llm.py`.

**Interfaces, Produces:**
- `read_text(pdf: bytes) -> str`; `UnreadablePdf(ValueError)` para arquivo corrompido, protegido por senha ou sem texto
- `parse_money(text: str) -> Decimal`, `parse_date(text: str) -> date`, `parse_quantity(text: str) -> int`; todas levantam `ValueError`
- `StructuredModel(Protocol)`: `complete(system: str, user: str, schema: dict) -> str`
- `ChatModel(base_url: str, api_key: str | None, model: str, client: httpx.Client)`, configurado por `LLM_BASE_URL`, `LLM_API_KEY` e `LLM_MODEL`
- `RawInvoice`, com todos os campos em texto; `ExtractionResult(invoice: Invoice | None, errors: tuple[str, ...], attempts: int)`
- `extract_invoice(text: str, model: StructuredModel) -> ExtractionResult`

**Regras:**
- `parse_money` aceita `$1,359.08`, `USD 1,359.08`, `13.902,42` e `87,99`. Recusa `1.234`, porque pode ser mil ou um.
- `parse_date` aceita os quatro formatos dos PDFs: `2026-03-16`, `27-Mar-2026`, `16 April 2026`, `April 16, 2026`. Recusa `03/04/2026`. Não depende do idioma do sistema.
- Verificações: campos presentes no texto, código sem espaço, quantidade × preço = total da linha, soma das linhas = total. Cada erro diz o campo.
- O texto da fatura vai como dado, separado das instruções. Saída cortada (`finish_reason = "length"`) é erro. Timeout e 429 ou 5xx do modelo são `TemporaryFailure`.

- [ ] **Step 1: testes que falham:** tabela de valores e datas acima; modelo falso que acerta; que erra e depois acerta; que erra duas vezes; que inventa um PO; que junta descrição e código; que devolve JSON inválido. Conferir que a chave nunca aparece em mensagens de erro.
- [ ] **Step 2:** `pytest tests/application tests/adapters/test_llm.py -q`. Esperado: falha de importação.
- [ ] **Step 3:** implementar.
- [ ] **Step 4:** rodar de novo. Esperado: passa.
- [ ] **Step 5:** comparar o modo comum e o modo `layout` do pypdf em 10 faturas `dev`, uma por fornecedor, com o modelo local. Ficar com o de mais campos corretos e anotar os dois números no commit.
- [ ] **Step 6:** commit `feat: extract invoices with a checked language model`.

### Task 5: Banco de dados

**Files:** Create `src/invoice_desk/adapters/postgres/schema.sql`, `src/invoice_desk/adapters/postgres/invoices.py`, `src/invoice_desk/adapters/postgres/migrate.py`. Modify `docker-compose.yml`, `.github/workflows/ci.yml`, `Makefile`. Test `tests/postgres/conftest.py`, `tests/postgres/test_invoices.py`.

**Tabelas:**
- `invoices`: `id uuid`, `file_sha256` único, `pdf bytea`, `state`, `review_reason`, `errors jsonb`, `extracted jsonb`, `supplier_id`, `matched_at`, `created_at`, `updated_at`
- `discrepancies`: `invoice_id`, `type`, `sku`, `amount_at_risk numeric(14,2)`, `duplicate_of`; única por `(invoice_id, type, sku)`, com `NULLS NOT DISTINCT`
- `jobs`: `id bigint`, `kind`, `invoice_id`, `dedupe_key` único, `status` (`pending`, `running`, `done`, `dead`), `run_at`, `attempts`, `max_attempts` (padrão 5), `locked_until`, `lease_token uuid`, `last_error`; índice parcial em `run_at` para tarefas abertas
- `outbox`: `id bigint`, `event_type`, `invoice_id`, `payload jsonb`, `created_at`, `published_at`

**Interfaces, Produces:** funções que recebem a conexão e **nunca fazem commit**:
- `apply_schema(conn)`, que pode ser repetida
- `add_invoice(conn, pdf: bytes) -> tuple[UUID, bool]`; o mesmo arquivo devolve o mesmo id e `False`
- `get_invoice(conn, invoice_id) -> StoredInvoice`
- `change_state(conn, invoice_id, target: InvoiceState, reason: ReviewReason | None = None, errors: Sequence[str] = ())`, que bloqueia a linha, usa `advance` e grava o evento em `outbox`
- `save_extraction(conn, invoice_id, invoice: Invoice)`; `replace_discrepancies(conn, invoice_id, supplier_id: str, found: Sequence[Discrepancy])`
- `lock_supplier(conn, supplier_id)`, com `pg_advisory_xact_lock`; `matched_invoices(conn, supplier_id, before: UUID) -> tuple[Invoice, ...]`, só as comparadas antes desta

- [ ] **Step 1:** serviço `db` no Compose (`postgres:17-alpine`, `127.0.0.1:5433`, volume próprio) e na CI. Cada execução de testes cria e apaga um banco com nome aleatório.
- [ ] **Step 2: testes que falham:** esquema aplicado duas vezes; mesmo PDF não cria outra fatura; mudança inválida não altera nada; rollback desfaz estado e evento juntos; `Decimal` volta com duas casas; o segundo `lock_supplier` espera o primeiro terminar.
- [ ] **Step 3:** `pytest tests/postgres/test_invoices.py -q`. Esperado: falha de importação.
- [ ] **Step 4:** implementar.
- [ ] **Step 5:** rodar de novo. Esperado: passa.
- [ ] **Step 6:** commit `feat: store invoices and events in PostgreSQL`.

### Task 6: Fila de tarefas

**Files:** Create `src/invoice_desk/adapters/postgres/queue.py`. Test `tests/postgres/test_queue.py`.

**Consumes:** tabela `jobs`. **Produces:**
- `Job(id: int, kind: str, invoice_id: UUID, attempts: int, max_attempts: int, lease_token: UUID)`
- `enqueue(conn, kind: str, invoice_id: UUID, dedupe_key: str) -> bool`; `False` se a chave já existe
- `claim(conn, kinds: Sequence[str], lease: timedelta) -> Job | None`
- `complete(conn, job: Job) -> bool`; `False` se a reserva já não é deste worker
- `fail(conn, job: Job, error: str, retry_in: timedelta) -> bool`; volta para `pending`, ou vira `dead` na última tentativa. Queda de outro sistema não gasta tentativa e tem limite próprio (`outage=True`)
- `holds(conn, job: Job) -> bool`; confirma que a tarefa ainda é deste worker
- `retry_delay(attempts: int) -> timedelta`: 2, 4, 8, 16 s, com teto de 5 min
- `LostLease(Exception)`

As funções nascem com `raise NotImplementedError`.

**Regras:**
- As funções não fazem commit. Quem chama define a transação, e é isso que permite criar a tarefa junto com a mudança de estado.
- Uma tarefa está disponível se é `pending` com `run_at` vencido, ou `running` com `locked_until` vencido.
- Dois workers nunca recebem a mesma tarefa, e um não espera pelo outro (`FOR UPDATE SKIP LOCKED`).
- Cada reserva soma uma tentativa e troca o `lease_token`. Só o token atual conclui ou falha a tarefa.
- Reserva vencida na última tentativa vira `dead`, para uma tarefa que derruba o worker não rodar para sempre.
- O relógio é o do banco (`now()`), igual para todos os workers.

- [ ] **Step 1: testes que falham**, em blocos que podem ser resolvidos um por vez:

| Bloco | Casos |
|---|---|
| `TestEnqueue` | aparece após o commit; some com rollback; chave repetida devolve `False` |
| `TestClaim` | fila vazia devolve `None`; respeita `kinds`, `run_at` e a ordem; soma a tentativa |
| `TestConcurrency` | duas conexões com transações abertas recebem tarefas diferentes; com uma tarefa só, a segunda recebe `None` sem esperar; 8 threads e 100 tarefas, cada uma executada uma vez |
| `TestLease` | reserva vencida é retomada com outro token; o worker antigo recebe `False` em `complete` e `fail` |
| `TestRetry` | esperas de 2, 4, 8 e 16 s; a última falha vira `dead`; reserva vencida na última tentativa também |

- [ ] **Step 2:** `pytest tests/postgres/test_queue.py -q`. Esperado: `NotImplementedError` em todos.
- [ ] **Step 3:** implementar um bloco por vez, na ordem da tabela.
- [ ] **Step 4:** rodar cinco vezes seguidas. Esperado: passa em todas, sem falha intermitente.
- [ ] **Step 5:** commit `feat: add job queue on PostgreSQL`.

### Task 7: Worker

**Files:** Create `src/invoice_desk/application/processing.py`, `src/invoice_desk/worker.py`, `src/invoice_desk/cli.py`. Test `tests/worker/test_worker.py`.

**Consumes:** tudo das Tarefas 2 a 6. **Produces:**
- `run_once(conn, handlers: Mapping[str, Handler], lease: timedelta) -> bool`
- Comandos `desk migrate`, `desk submit ARQUIVO...`, `desk worker`, `desk show [ID]`

**Fluxo de uma tarefa:**
1. Uma transação curta reserva a tarefa e muda o estado.
2. Leitura do ERP ou do modelo, **sem transação aberta**.
3. Uma transação grava o resultado, o estado, a próxima tarefa e o evento, e chama `complete`. Se `complete` devolve `False`, tudo é desfeito.

**Regras:** `submit` cria a fatura e a tarefa `extract` juntas. Uma tarefa retomada encontra o estado já mudado e não o muda de novo. A `dedupe_key` é `tipo:fatura:rodada`, para permitir uma nova rodada pedida por uma pessoa. `extract` leva a `match`, e `match` a `investigate` ou `needs_review`. `TemporaryFailure` usa `fail` com `retry_delay`. Tarefa `dead` deixa a fatura em `failed`. Erro inesperado registra só o tipo e a mensagem, nunca o PDF. `SIGTERM` termina a tarefa atual e sai. Reserva de 5 minutos, maior que as duas tentativas de extração.

- [ ] **Step 1: testes que falham**, com ERP e modelo falsos e banco real: fatura correta chega a `needs_review` com `no_discrepancies`; com erro de preço, a `investigating` com a tarefa seguinte; PO inexistente, de outro fornecedor e fornecedor desconhecido, cada um com seu motivo; ERP fora do ar não grava divergência; queda entre os passos 2 e 3 e nova execução deixam uma divergência e um evento, não dois; dois PDFs diferentes da mesma fatura em paralelo, só uma é acusada como duplicada.
- [ ] **Step 2:** `pytest tests/worker -q`. Esperado: falha de importação.
- [ ] **Step 3:** implementar.
- [ ] **Step 4:** rodar de novo. Esperado: passa.
- [ ] **Step 5:** teste manual: `make up`, `desk submit` com 5 faturas `dev`, matar o worker com `kill -9` durante uma delas e ligá-lo de novo. Todas chegam ao fim, sem repetição.
- [ ] **Step 6:** commit `feat: process invoices with a crash-safe worker`.

### Task 8: Medição da extração e documentação

**Files:** Create `src/evaluation/extraction.py`, `docs/results/stage-2-extraction.md`, `docs/adr/0003-postgresql-job-queue.md`, `docs/adr/0004-model-copies-code-calculates.md`. Modify `README.md`, `Makefile`. Test `tests/evaluation/test_extraction.py`.

**Interfaces, Produces:** `make eval-extraction`, que roda as 100 faturas `dev`, grava cada resultado e continua de onde parou. Mostra campos corretos por fornecedor, faturas totalmente corretas, segundas tentativas, envios para revisão, erros **aceitos sem aviso** e tempo por fatura. Com a extração real, mostra também divergências perdidas e alarmes falsos.

- [ ] **Step 1: testes que falham:** pontuação de campo errado, linha faltando e linha a mais; retomada não repete faturas; o grupo `test` é recusado.
- [ ] **Step 2:** implementar e rodar os testes. Esperado: passam.
- [ ] **Step 3:** rodar a medição em segundo plano. Se houver erros aceitos sem aviso, ajustar com o grupo `dev` e registrar o antes e o depois.
- [ ] **Step 4:** escrever resultados, ADRs e README com os números reais, inclusive os ruins.
- [ ] **Step 5:** suíte inteira, `ruff check .`, `ruff format --check .` e revisão independente de toda a etapa.
- [ ] **Step 6:** commit `docs: publish extraction results`.

## Pronto quando

- `make up` sobe ERP e banco, e `desk submit` com `desk worker` leva uma fatura do PDF às divergências.
- As regras acertam 180 de 180 faturas quando recebem os dados corretos.
- Matar o worker no meio de uma tarefa não perde nem repete trabalho.
- A qualidade da extração em `dev` está publicada, e o grupo `test` continua intocado.
- O autor consegue explicar, sem consultar o código, por que a fila usa `SKIP LOCKED`, um prazo de reserva e um token.
