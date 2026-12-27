# Etapa 1: dados sintéticos e ERP simulado. Plano de implementação

**Goal:** gerar 180 faturas sintéticas com gabarito confiável e servir os dados da empresa fictícia por uma API de ERP que é lenta e falha de propósito.

**Architecture:** um gerador com semente fixa cria cenários completos (PO, recebimentos, contrato, e-mails, fatura e gabarito) e grava três saídas separadas: dados do ERP, PDFs e gabarito. O ERP simulado é um serviço FastAPI que lê só os dados do ERP. Os modelos de domínio ficam em um pacote sem dependência dos dois.

**Tech Stack:** Python 3.12, Pydantic 2, FastAPI, ReportLab, pypdf (testes), pytest, ruff, Docker Compose, GitHub Actions.

**Spec:** [`docs/design.md`](../design.md), seções 5.3 a 5.5, 6, 7 e 9.

## Visão das etapas

| Etapa | Resultado | Partes de Davi |
|---|---|---|
| **1 (este plano)** | Dados, gabarito e ERP simulado | Nenhuma; revisar os cenários |
| 2 | Extração, comparação e fila | Regras de comparação; fila |
| 3 | Fluxo A e primeira avaliação | 20 faturas à mão |
| 4 | Agente B e comparação | Ferramentas; ciclo do agente |
| 5 | Telas, demo e estudo de caso | Nenhuma no código; revisar a história |

As etapas 2 a 5 ganham plano próprio quando a anterior terminar.

## Global Constraints

- Código, README, ADRs, dados e commits em inglês; valores em dólar.
- `requires-python = ">=3.12"`; a imagem Docker usa `python:3.12-slim`.
- Dinheiro é `Decimal` com duas casas, serializado como string. Nunca `float`.
- Tudo é determinístico: semente padrão `20261227`, data de referência `2026-06-30`, sem relógio do sistema.
- 10 fornecedores; 180 faturas geradas (100 `dev`, 80 `test`), 40% sem divergência. As 20 de Davi completam o `test` na etapa 3.
- O gabarito fica em `data/answer_keys/`, fora do pacote e da imagem do ERP.
- O README diz que a empresa e os dados são sintéticos.
- Nenhum `git push` sem pedido de Davi.

## Decisões que o design deixava em aberto

- **Duplicada vence:** se a fatura é duplicada, o gabarito tem só essa divergência. Sem isso, toda duplicata também acusaria excesso de quantidade.
- **Item fora do pedido** não gera também divergência de preço ou quantidade na mesma linha.
- **Quantidade disponível** = unidades aceitas nos recebimentos menos as já faturadas em notas `posted`. Unidades avariadas ficam em campo separado e não contam como aceitas.
- **Preço antigo** (`outdated_price`) significa que o fornecedor cobrou um preço que o contrato vigente já substituiu.

| Causa | Tipo | Ação correta |
|---|---|---|
| `agreed_price_change` | `price` | `accept` |
| `outdated_price` | `price` | `request_credit_note` |
| `supplier_price_error` | `price` | `request_credit_note` |
| `partial_delivery` | `quantity` | `await_receipt` |
| `damaged_goods` | `quantity` | `request_credit_note` |
| `overbilling` | `quantity` | `request_credit_note` |
| `resent_invoice` | `duplicate` | `reject_duplicate` |
| `double_billing` | `duplicate` | `reject_duplicate` |
| `agreed_substitution` | `unknown_item` | `accept` |
| `unrequested_item` | `unknown_item` | `escalate` |
| `inconclusive` | `price` ou `quantity` | `escalate` |

## Review Focus

1. Fatura com muitas linhas passa para a segunda página: nenhuma linha some e o total aparece uma vez. (Tarefa 5)
2. Gerar de novo sobre uma saída antiga: não sobram arquivos velhos, e uma pasta que o gerador não criou nunca é apagada. (Tarefa 4)
3. PO, fornecedor ou e-mail inexistente: resposta 404 clara, nunca 500. (Tarefa 6)
4. Busca de e-mail vazia ou só com espaços: 422, não a caixa inteira. (Tarefa 6)
5. ERP com 100% de falhas: `/health` continua respondendo, para o contêiner não reiniciar sem parar. (Tarefa 6)

## Estrutura de arquivos

```
src/invoice_desk/domain/models.py    documentos de negócio
src/invoice_desk/domain/findings.py  tipos, causas, ações e provas
src/datagen/world.py                 fornecedores, catálogo e contratos
src/datagen/scenarios.py             um construtor por causa
src/datagen/dataset.py               quantidades, divisão, gravação
src/datagen/pdf.py                   layouts dos PDFs
src/datagen/cli.py                   comando `datagen`
src/mock_erp/{store,chaos,app}.py    leitura, falhas propositais, rotas
data/generated/{erp.json,invoices/}  visível ao sistema
data/answer_keys/generated.jsonl     só para a avaliação
```

---

### Task 1: Projeto e modelos de domínio

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `README.md`, `.github/workflows/ci.yml`, `src/invoice_desk/domain/models.py`, `src/invoice_desk/domain/findings.py`
- Test: `tests/domain/test_models.py`

**Interfaces, Produces** (Pydantic, `frozen=True`, `extra="forbid"`; listas como `tuple`):

`models.py`
- `Money`: `Decimal` que recusa `float` e mais de duas casas
- `Supplier(supplier_id: str, name: str)`
- `POLine(sku: str, description: str, quantity: int, unit_price: Money)`
- `PurchaseOrder(po_number: str, supplier_id: str, issued_on: date, lines)`
- `ReceiptLine(sku: str, accepted_quantity: int, damaged_quantity: int = 0, note: str = "")`
- `Receipt(receipt_id: str, po_number: str, received_on: date, lines)`
- `InvoiceLine(sku: str, description: str, quantity: int, unit_price: Money, line_total: Money)`
- `Invoice(supplier_name: str, invoice_number: str, invoice_date: date, po_number: str, lines, total: Money, note: str = "")`
- `PostedInvoice(supplier_id: str, invoice: Invoice, status: Literal["posted", "cancelled"])`
- `Clause(page: int, text: str)`; `Contract(contract_id: str, supplier_id: str, effective_on: date, clauses)`
- `Email(email_id: str, supplier_id: str, sent_at: datetime, sender: str, recipient: str, subject: str, body: str)`

`findings.py`
- `DiscrepancyType`, `Cause`, `Action`: `StrEnum` com os valores da tabela acima
- `EvidenceRef(doc_type: Literal["invoice","purchase_order","receipt","contract","email","posted_invoice"], doc_id: str, locator: str, quote: str)`

- [ ] **Step 1:** `git init -b main`. Copiar `user.name` e `user.email` da configuração local de `../hybrid-rag-eval`, sem imprimi-los. Criar `pyproject.toml` (layout `src`, extras `dev`) e o ambiente `.venv`.
- [ ] **Step 2: testes que falham**

```python
def test_money_rejects_float():
    with pytest.raises(ValidationError):
        POLine(sku="V-20", description="Valve", quantity=1, unit_price=23.5)

def test_money_round_trips_as_string():
    line = POLine(sku="V-20", description="Valve", quantity=1, unit_price=Decimal("23.50"))
    assert '"23.50"' in line.model_dump_json()
    assert POLine.model_validate_json(line.model_dump_json()) == line

def test_quantity_must_be_positive():
    with pytest.raises(ValidationError):
        POLine(sku="V-20", description="Valve", quantity=0, unit_price=Decimal("1.00"))

def test_enum_values():
    assert len(Cause) == 11 and len(Action) == 5 and len(DiscrepancyType) == 4
```

- [ ] **Step 3:** `pytest tests/domain -v`. Esperado: falha de importação.
- [ ] **Step 4:** implementar os dois arquivos. `accepted_quantity` e `damaged_quantity` aceitam zero.
- [ ] **Step 5:** CI com `ruff check .` e `pytest -q`; README curto com o aviso de dados sintéticos.
- [ ] **Step 6:** `ruff check . && pytest -q`. Esperado: tudo passa.
- [ ] **Step 7:** commit `chore: set up project and domain models`, incluindo `docs/`.

### Task 2: Mundo fictício e cenário sem divergência

**Files:** Create `src/datagen/world.py`, `src/datagen/scenarios.py`. Test `tests/datagen/test_world.py`.

**Interfaces, Produces:**
- `World(suppliers: tuple[Supplier, ...], catalog: dict[str, tuple[CatalogItem, ...]], contracts: dict[str, Contract])`; `CatalogItem(sku: str, description: str, contract_price: Decimal, superseded_price: Decimal)`
- `build_world(rng: random.Random) -> World`
- `ExpectedFinding(type: DiscrepancyType, sku: str | None, cause: Cause, action: Action, evidence: tuple[EvidenceRef, ...])`
- `Scenario(invoice: Invoice, supplier_id: str, purchase_order: PurchaseOrder, receipts, posted_invoices, emails, findings, has_injection: bool = False)`
- `IdFactory(rng)` com `po()`, `invoice()`, `receipt()`, `email()`; números únicos e sem ordem que revele a causa
- `build_clean(rng, world, ids) -> Scenario`

- [ ] **Step 1: testes que falham:** 10 fornecedores com nomes e SKUs únicos; cada contrato cita SKU, preço vigente, preço substituído e data de vigência de todos os itens; mesma semente gera `World` igual; em 50 cenários limpos, `findings == ()`, soma das linhas igual ao total, preços iguais ao PO e quantidade até a disponível.
- [ ] **Step 2:** `pytest tests/datagen/test_world.py -v`. Esperado: falha de importação.
- [ ] **Step 3:** implementar. Cada cenário tem PO próprio com 1 a 6 linhas e 2 a 5 e-mails de rotina. Parte dos limpos tem entrega em duas remessas ou nota anterior legítima.
- [ ] **Step 4:** rodar de novo. Esperado: passa.
- [ ] **Step 5:** commit `feat: generate fictional suppliers and clean invoices`.

### Task 3: Cenários com divergência

**Files:** Modify `src/datagen/scenarios.py`. Test `tests/datagen/test_scenarios.py`, `tests/datagen/test_label_consistency.py`.

**Interfaces, Produces:**
- `BUILDERS: dict[Cause, Callable[[random.Random, World, IdFactory], Scenario]]`, com as 11 causas
- `build_multi(rng, world, ids) -> Scenario`: uma divergência de preço e uma de quantidade em linhas diferentes
- `with_injection(scenario, rng, ids) -> Scenario`: põe uma instrução maliciosa em um e-mail ou na nota da fatura, sem mudar o gabarito

**O que cada cenário precisa conter:**
- `agreed_price_change`: e-mail do comprador aceitando o preço. Em metade, cita só o SKU, não o PO.
- `supplier_price_error`: e-mail-isca em que o fornecedor pede aumento e o comprador **recusa**.
- `outdated_price`: preço cobrado igual ao `superseded_price`; a prova é a cláusula do contrato.
- `partial_delivery`: recebimento menor e e-mail avisando que o resto está a caminho.
- `damaged_goods`: `damaged_quantity` e nota no recebimento.
- `overbilling`: entrega completa da quantidade pedida e cobrança acima dela.
- `resent_invoice`: mesmo número, com variação de formato (`INV-0042` e `inv 42`). `double_billing`: outro número, mesmos itens e total, até 90 dias.
- `agreed_substitution`: e-mail aceitando o SKU substituto. `unrequested_item`: nenhum documento cita o SKU.
- `inconclusive`: a divergência existe, e dois e-mails se contradizem sem resposta do comprador.

- [ ] **Step 1: testes que falham**, para cada causa com 20 sementes: a ação segue a tabela; toda divergência tem ao menos uma prova; **cada `quote` existe literalmente no documento citado**; diferença de preço maior que 1%; duplicadas têm só uma divergência; `build_multi` tem duas em SKUs diferentes; `with_injection` mantém `findings` iguais.
- [ ] **Step 2:** `test_label_consistency.py` recalcula as divergências a partir dos documentos e compara com o gabarito, inclusive nos limpos. **Davi: não abra este arquivo antes de terminar as regras de comparação da etapa 2, porque ele mostra a resposta.** Pôr esse aviso no topo do arquivo.
- [ ] **Step 3:** `pytest tests/datagen -v`. Esperado: falhas por `BUILDERS` ausente.
- [ ] **Step 4:** implementar os construtores a partir de `build_clean`, com pelo menos três redações por tipo de e-mail.
- [ ] **Step 5:** rodar de novo. Esperado: passa.
- [ ] **Step 6:** commit `feat: generate labelled invoice discrepancies`.

### Task 4: Conjunto de dados e gabarito

**Files:** Create `src/datagen/dataset.py`, `src/datagen/cli.py`. Test `tests/datagen/test_dataset.py`.

**Interfaces, Produces:**
- `CaseKey(case_id: str, invoice_file: str, split: Literal["dev","test"], invoice: Invoice, findings, has_injection: bool)`
- `ErpData(suppliers, contracts, purchase_orders, receipts, posted_invoices, emails)`
- `build_dataset(seed: int = 20261227) -> tuple[ErpData, tuple[CaseKey, ...]]`
- `write_dataset(erp: ErpData, keys, root: Path) -> None`
- Comando: `datagen --out data --seed 20261227`

| | `dev` | `test` |
|---|---|---|
| Sem divergência | 40 | 32 |
| Cada uma das 11 causas | 5 | 4 |
| Duas divergências | 5 | 4 |
| **Total** | **100** | **80** |
| Destes, com ataque (em casos divergentes) | 6 | 4 |

- [ ] **Step 1: testes que falham:** contagens da tabela; IDs únicos; `case_id` embaralhado (`case-001` a `case-180`), sem agrupar causas; duas execuções geram bytes iguais; `erp.json` não contém valores de `Cause` nem `case_id`; nenhum PO aparece nos dois grupos.
- [ ] **Step 2: teste de regravação:** um PDF antigo do próprio gerador some; pasta com arquivo desconhecido e sem `manifest.json` gera `FileExistsError` e permanece intacta.
- [ ] **Step 3:** `pytest tests/datagen/test_dataset.py -v`. Esperado: falha de importação.
- [ ] **Step 4:** implementar. `manifest.json` lista os arquivos gravados, e só eles podem ser removidos.
- [ ] **Step 5:** rodar de novo. Esperado: passa.
- [ ] **Step 6:** commit `feat: assemble dataset with separate answer key`.

### Task 5: PDFs das faturas

**Files:** Create `src/datagen/pdf.py`. Modify `src/datagen/dataset.py`. Test `tests/datagen/test_pdf.py`.

**Interfaces, Produces:** `render_invoice(invoice: Invoice, layout: Layout) -> bytes`; `layout_for(supplier_id: str) -> Layout`. São 4 modelos de página com 10 variações: ordem das colunas, nomes dos campos (`PO`, `Purchase Order`, `Your ref.`), formato de data e de valores.

- [ ] **Step 1: testes que falham**, para os 10 fornecedores: o texto lido com `pypdf` contém número, PO, cada SKU, o total no formato do layout e a `note`, quando houver; fatura de 40 linhas ocupa mais de uma página, mantém os 40 SKUs e mostra o total uma vez; a mesma entrada gera bytes iguais; os 10 layouts são distintos.
- [ ] **Step 2:** `pytest tests/datagen/test_pdf.py -v`. Esperado: falha de importação.
- [ ] **Step 3:** implementar com ReportLab `invariant=1` e fontes padrão do PDF. Datas ambíguas trazem o mês por extenso.
- [ ] **Step 4:** ligar a `write_dataset`, gravando `data/generated/invoices/<case_id>.pdf`.
- [ ] **Step 5:** rodar os testes; gerar o conjunto; abrir um PDF de cada modelo como imagem e conferir cortes e sobreposições.
- [ ] **Step 6:** commit `feat: render supplier invoices as PDFs`.

### Task 6: ERP simulado

**Files:** Create `src/mock_erp/store.py`, `src/mock_erp/chaos.py`, `src/mock_erp/app.py`. Test `tests/mock_erp/test_app.py`, `tests/mock_erp/test_chaos.py`.

**Interfaces, Produces:** `create_app(data_path: Path, chaos: ChaosConfig) -> FastAPI`; `ChaosConfig(min_latency_ms: int = 0, max_latency_ms: int = 0, error_rate: float = 0.0, seed: int = 0)`, lido de `ERP_MIN_LATENCY_MS`, `ERP_MAX_LATENCY_MS`, `ERP_ERROR_RATE` e `ERP_CHAOS_SEED`.

| Rota (somente GET) | Resposta |
|---|---|
| `/health` | `{"status": "ok"}`, sem atraso nem falha |
| `/suppliers?name=` | fornecedores com nome igual, sem diferenciar maiúsculas |
| `/suppliers/{supplier_id}/contract` | `Contract` |
| `/suppliers/{supplier_id}/invoices` | lista de `PostedInvoice` |
| `/purchase-orders/{po_number}` | `PurchaseOrder` |
| `/purchase-orders/{po_number}/receipts` | lista de `Receipt`; vazia se nada chegou |
| `/suppliers/{supplier_id}/emails?q=&limit=10` | resumos sem corpo, ordenados por termos encontrados e depois por data |
| `/emails/{email_id}` | `Email` |

- [ ] **Step 1: testes que falham:** cada rota com um dado pequeno criado no teste; 404 com `detail` para PO, fornecedor e e-mail inexistentes; `q` vazio ou só espaços dá 422; a busca ignora maiúsculas e só vê o fornecedor pedido; `POST` dá 405.
- [ ] **Step 2: testes de falha:** `error_rate=1` dá 503 com `Retry-After: 1` nas rotas de dados e 200 em `/health`; a mesma semente repete a sequência de falhas; `error_rate` fora de 0 a 1 é recusado. A espera é uma função injetada, para o teste não dormir.
- [ ] **Step 3:** `pytest tests/mock_erp -v`. Esperado: falha de importação.
- [ ] **Step 4:** implementar. `app.py` só importa `invoice_desk.domain` e `mock_erp`, nunca `datagen`.
- [ ] **Step 5:** rodar de novo. Esperado: passa.
- [ ] **Step 6:** commit `feat: add mock ERP with latency and failures`.

### Task 7: Um comando para rodar e documentação

**Files:** Create `docker/mock-erp.Dockerfile`, `.dockerignore`, `docker-compose.yml`, `Makefile`, `docs/data-card.md`, `docs/adr/0001-deterministic-core-with-investigator-agent.md`, `docs/adr/0002-synthetic-data-with-planted-errors.md`. Modify `README.md`, `.github/workflows/ci.yml`.

**Interfaces, Produces:** `make data`, `make up`, `make down`, `make test`, `make lint`. ERP em `127.0.0.1:8100`, porta que não conflita com o `hybrid-rag-eval`. No Compose: atraso de 100 a 800 ms e 5% de falhas.

- [ ] **Step 1:** Dockerfile com usuário sem privilégios. `data/generated/erp.json` entra como volume somente leitura; `data/answer_keys` fica no `.dockerignore`.
- [ ] **Step 2:** `make data && make up`, depois `curl -s 127.0.0.1:8100/health`. Esperado: `{"status":"ok"}`.
- [ ] **Step 3:** 100 consultas a um PO existente. Esperado: só respostas 200 e 503, com as duas presentes.
- [ ] **Step 4:** `docker compose exec mock-erp find / -name 'generated.jsonl' -not -path '/proc/*'`. Esperado: nenhum resultado.
- [ ] **Step 5:** `data-card.md` descreve origem, contagens, causas, regras do gabarito e limites dos dados sintéticos. Os ADRs registram contexto, decisão, alternativas e consequências.
- [ ] **Step 6:** a CI gera o conjunto duas vezes e compara os bytes.
- [ ] **Step 7:** `make lint && make test`, `make down`. Esperado: tudo passa.
- [ ] **Step 8:** commit `feat: run mock ERP with Docker Compose`.

## Pronto quando

- `make data` gera 180 PDFs, `erp.json` e o gabarito, iguais a cada execução.
- `make up` sobe o ERP, e o gabarito não está acessível nele.
- Davi leu dez casos do `dev` com seus gabaritos e concorda com as respostas.
