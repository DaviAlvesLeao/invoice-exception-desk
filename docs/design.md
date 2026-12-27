# Invoice Exception Desk: design

- **Data:** 2026-12-26
- **Status:** aprovado por Davi em 2026-12-27
- **Marcação:** itens com **[proposta]** são sugestões e podem ser mudados. Os demais já estão decididos.

## 1. Intenção

Segundo projeto do portfólio de Davi, voltado a vagas de Forward Deployed Engineer (FDE) e AI Engineer, com público internacional. O primeiro (`hybrid-rag-eval`) mostra construção e medição de busca com IA. Este deve mostrar o lado FDE: entender uma operação bagunçada, integrar sistemas e entregar algo que alguém usaria.

O projeto também serve de estudo. As decisões devem se ligar aos livros em leitura, e Davi precisa conseguir explicar cada parte em uma entrevista.

## 2. Problema e usuário

**Usuário:** analista de contas a pagar em uma distribuidora fictícia de médio porte.

Antes do pagamento, cada fatura é comparada com o pedido de compra (PO) e o recebimento. Quando não batem, o analista procura a causa em PDFs, ERP, contratos e e-mails. É lento, e erros passam.

**O sistema** recebe a fatura, detecta a divergência, investiga a causa, mostra as provas e sugere uma ação. Uma pessoa sempre decide.

## 3. Objetivos e limites

**Objetivos**
1. Detectar quatro divergências: preço errado, quantidade diferente da recebida, fatura duplicada e item fora do pedido.
2. Explicar a causa com provas que o analista possa abrir.
3. Medir quanto o agente melhora o resultado em relação a um fluxo fixo, e quanto tempo e processamento custa a mais.
4. Ter uma demo pública que um recrutador entenda em dois minutos. **[proposta]**

**Fora do escopo**
- Pagar, enviar e-mails ou alterar o ERP. O sistema só recomenda, redige e registra.
- Impostos, várias moedas, faturas parciais complexas e regras fiscais brasileiras. **[proposta]**
- Faturas escaneadas ou manuscritas: a versão 1 aceita PDFs com texto. **[proposta]**
- Vários clientes e gestão de usuários. **[proposta]**

**O que seria fracasso, mesmo funcionando**
- Parecer só mais uma demo de extração de faturas.
- Deixar a IA fazer contas ou decidir sobre dinheiro.
- Sugerir que houve cliente ou economia real. O README deve dizer que empresa e dados são sintéticos.
- Davi não conseguir explicar o código.

## 4. Abordagens consideradas

| Abordagem | A favor | Contra |
|---|---|---|
| A. Fluxo fixo: a IA só extrai e explica | Simples, barato, previsível | Só acha causas previstas |
| **B. Núcleo fixo + agente investigador (escolhida)** | Contas exatas e investigação flexível; partes medidas separadamente | Mais trabalho; o agente exige avaliação própria |
| C. Agente no comando | Pouco código no início | Pode errar contas, variar e custar mais |

Davi escolheu B. **A é construída primeiro e permanece no código como base de comparação.**

## 5. Como funciona

```
fatura PDF → extração (IA) → validação → comparação (código)
                                            ├─ bateu ───→ revisão rápida
                                            └─ divergiu → investigação (A ou B) → revisão → decisão registrada
```

### 5.1 Estados da fatura **[proposta]**
`received → extracting → matching → investigating → needs_review → reviewed`

- Sem divergência, vai de `matching` para `needs_review`, marcada como "sem divergências".
- Extração inválida ou PO não encontrado vão para `needs_review` com o motivo. Nada é adivinhado.
- `reviewed` significa que uma pessoa decidiu. A decisão em si (ação final por divergência) é guardada à parte, para não confundir "sugestão aprovada" com "fatura aprovada".
- `reviewed` é o fim na versão 1, inclusive para "aguardar recebimento" e "escalar". A fatura não reabre sozinha.
- Se a extração falhou ou o PO não foi encontrado, o analista pode corrigir os campos e repetir a comparação.
- Tentativas esgotadas levam a `failed`, com botão para tentar de novo.

### 5.2 Extração
A IA devolve dados estruturados: fornecedor, número, data, PO, itens, quantidades, preços e total. O código valida o formato e confere se as somas fecham.

### 5.3 Comparação (código, sem IA) **[proposta para as regras]**
| Divergência | Regra |
|---|---|
| Preço | Preço unitário difere do PO em mais de 1% |
| Quantidade | Quantidade cobrada é maior que a recebida e ainda não faturada |
| Duplicada | Mesmo fornecedor e número normalizado; ou mesmo fornecedor, PO, itens e total em até 90 dias |
| Item fora do pedido | O código do item não existe no PO |

Valores usam decimal, nunca ponto flutuante. Uma fatura pode ter mais de uma divergência. Os limites são configuráveis.

**Casos especiais, definidos na etapa 1 [proposta]:**
- Fatura duplicada recebe só essa divergência; preço, quantidade e item não são avaliados.
- Item fora do pedido não gera também divergência de preço ou quantidade.
- Fatura lançada e depois **cancelada** não consome quantidade nem torna a nova uma duplicata.
- Unidades avariadas não contam como recebidas.

**Histórico [proposta]:** o ERP informa as faturas já lançadas, que consomem a quantidade recebida, exceto as canceladas. Faturas ainda no nosso sistema contam para detectar duplicatas; só consomem quantidade depois que uma pessoa as aceita. Comparações do mesmo PO rodam uma de cada vez.

### 5.4 Investigação
**A, fluxo fixo:** uma chamada à IA com um pacote fixo: PO, recebimento, contrato, a fatura anterior suspeita de duplicidade, se houver, e até cinco e-mails do fornecedor. Entram primeiro os que citam o PO, depois os mais recentes. A precisa ser uma base justa, não um adversário fraco. **[proposta]**

**B, agente:** escolhe o que consultar com ferramentas somente de leitura: **[proposta para a lista]**
- `get_purchase_order`, `get_receipts`, `get_supplier_invoices`
- `get_contract`
- `search_emails`, `read_email`

Limites iniciais: 10 chamadas de ferramenta, 2 minutos e um teto de tokens por fatura. Ao atingir um limite, o resultado é "inconclusivo", com o que foi encontrado. **[proposta]**

**As duas investigam a fatura uma vez e devolvem uma conclusão por divergência, no mesmo formato:** **[proposta]**
- causa, escolhida de uma lista fechada
- explicação curta
- provas: documento, local e trecho
- ação sugerida: aceitar, pedir nota de crédito, aguardar recebimento, recusar como duplicada ou escalar
- rascunho de mensagem ao fornecedor, quando couber

O código rejeita provas que não existem ou cujo trecho não está no documento.

**Qual roda no produto [proposta]:** uma configuração escolhe A ou B, e o padrão é B. A avaliação roda as duas. Se B não vencer, o resultado é publicado e o padrão passa a ser a vencedora. A comparação aparece no estudo de caso, não na tela do analista.

### 5.5 Causas possíveis **[proposta]**
- **Preço:** reajuste combinado, preço antigo, erro do fornecedor
- **Quantidade:** entrega parcial, item avariado, cobrança a mais
- **Duplicada:** reenvio da mesma fatura, cobrança repetida com outro número
- **Item:** substituição combinada, item não solicitado
- **Qualquer uma:** inconclusivo

Algumas divergências são legítimas, como um reajuste aceito por e-mail. São esses casos que mostram se investigar ajuda.

### 5.6 Revisão
Duas telas: **[proposta]**

```
Fila                                        Detalhe
8841 Acme     +US$ 1.200  Preço             PDF da fatura │ Causa, provas e ação sugerida
8839 Borealis  US$ 0      Sem divergência                 │ Rascunho da mensagem
8836 Cobalt   +US$ 640    Duplicada                       │ [Aprovar] [Editar] [Recusar]
```

"Aprovar" e "Recusar" referem-se à **recomendação** de cada divergência. Quem recusa precisa escolher outra ação. Faturas sem divergência têm apenas "Confirmar". "Editar" muda a ação ou o rascunho antes de aprovar. Cada decisão registra pessoa, horário, sugestão original e versão final. O histórico não é alterado.

## 6. Arquitetura

```
Next.js ──→ API FastAPI ──→ PostgreSQL ←── worker Python ──→ API do ERP simulado
                                                         └──→ modelo de IA
```

| Parte | Responsabilidade |
|---|---|
| Web (Next.js, TypeScript) | Fila e detalhe |
| API (Python, FastAPI) | Receber faturas, consultar, registrar decisões |
| Worker (Python) | Extrair, comparar e investigar |
| PostgreSQL | Dados, fila de tarefas, histórico e eventos a publicar |
| ERP simulado (serviço separado) | POs, recebimentos, contratos e e-mails, com lentidão e falhas propositais |

**Fronteiras:** regras de comparação e estados não dependem de FastAPI, banco, ERP ou fornecedor de IA. ERP e IA ficam atrás de interfaces, trocáveis por versões falsas nos testes.

**Fila:** no PostgreSQL. A tarefa é criada na mesma transação da mudança de estado. Um worker reserva a tarefa por tempo limitado; se cair, outro a retoma. Falhas temporárias são repetidas com espera crescente, e executar a mesma tarefa duas vezes não duplica resultados.

**Eventos:** mudanças importantes gravam um evento em uma tabela de saída, na mesma transação (transactional outbox). Na versão 1, a tabela existe, mas nada é publicado.

**Kafka, versão 2:** um publicador lê a tabela e envia ao Kafka. Auditoria e métricas são consumidores separados. O fluxo principal não muda, e consumidores devem aceitar eventos repetidos.

**Segurança:** faturas e e-mails são conteúdo não confiável e podem trazer instruções escondidas. O agente não tem ferramenta que altere dados, a ação vem de uma lista fechada e uma pessoa decide. O conjunto de testes inclui esses ataques. **[proposta]**

**Observabilidade:** cada fatura tem um rastro com etapas, ferramentas chamadas, duração e tokens. **[proposta]**

### 6.1 Modelo de IA

**Decisões de Davi:** nenhum gasto com IA; o acesso ao modelo é genérico, para aceitar outras APIs; e o FreeLLMAPI, que já roda na máquina dele, também pode ser usado.

O sistema fala com qualquer API compatível com a da OpenAI. Trocar de opção é mudar três configurações: endereço, chave e modelo.

| Opção | Uso |
|---|---|
| Ollama (padrão) | Desenvolvimento, resultado principal e quem clonar o repositório |
| FreeLLMAPI (`http://localhost:3001/v1`) | Comparar com modelos maiores, dentro das cotas gratuitas |
| API paga | Possível para quem quiser; não é usada neste projeto |

**Cuidados com o FreeLLMAPI [proposta]:**
- Ele pode trocar de modelo sozinho quando uma cota acaba. Na avaliação, fixar um modelo, registrar qual respondeu (`X-Routed-Via`) e descartar e repetir a fatura se vier de outro. O cache de respostas fica desligado.
- As cotas podem interromper uma rodada, então a avaliação precisa continuar de onde parou.
- Só dados sintéticos passam por ele, porque o conteúdo vai para provedores externos.
- O próprio projeto se declara para experimentação pessoal, não produção. A demo pública não depende dele, e o README o cita só como opção.
- A chave fica em `.env`, fora do Git.

- **Modelo inicial:** `qwen2.5:7b`, na RTX 4050 de 6 GB. **[proposta]**
- **Teste inicial (2026-12-26):** em um caso fácil, repetido três vezes, consultou PO, contrato e e-mails e acertou a causa em todas, em cerca de 15 s (35 s na primeira, com o carregamento do modelo). É só um sinal de viabilidade, não uma medida de qualidade.
- **Formato:** no teste, o JSON final veio com texto em volta e chave sem aspas. A resposta final deve usar saída estruturada com esquema imposto, seguida de validação.
- **Contexto curto:** partir de 8 mil tokens. As ferramentas devolvem resultados resumidos e limitados.

## 7. Dados e avaliação

**Dados sintéticos** gerados por código com semente fixa: cerca de 10 fornecedores com PDFs de layouts diferentes e 200 faturas, 40% sem divergência. **[proposta para os números]**

Cada fatura tem gabarito: divergências, causa, provas aceitas e ação correta. O gabarito nunca fica acessível ao sistema.

**Divisão:** 100 faturas para desenvolver e 100 reservadas para o resultado final. Destas, 20 são escritas à mão por Davi, com situações que o gerador não produz, para reduzir o risco de o sistema só aprender as manias do gerador. **[proposta]**

**Histórico na avaliação:** cada fatura é avaliada isoladamente, contra um histórico fixo do ERP, para a ordem não mudar o resultado. Faturas relacionadas ficam sempre no mesmo grupo. A pontuação é por divergência. **[proposta]**

| O que medir | Métrica |
|---|---|
| Extração | Campos corretos |
| Detecção | Divergências encontradas e alarmes falsos, por tipo |
| Investigação, A × B | Causa correta, provas corretas, ação correta |
| Operação, A × B | Tempo e tokens por fatura |

A e B usam o mesmo modelo, as mesmas faturas e a mesma extração. Cada um roda três vezes, para mostrar a variação. O resultado é publicado **mesmo que o agente não vença**. **[proposta]**

Testes automáticos cobrem regras, estados, retomada após queda e falhas do ERP. A avaliação com IA roda sob comando, porque é demorada.

## 8. Demo pública **[proposta]**

- Abre com faturas já processadas, sem login.
- O visitante pode decidir; cada sessão tem seus próprios dados, apagados depois.
- Sem correção de campos, que exigiria uma nova investigação.
- Sem envio de arquivos e sem chamadas à IA ao vivo, para evitar abuso e porque o modelo roda na máquina de Davi. As investigações exibidas são execuções reais gravadas, identificadas assim.
- O projeto completo roda localmente com um comando.

## 9. Etapas

| Etapa | Entrega | Conceitos |
|---|---|---|
| 1 | Gerador de dados, gabarito e ERP simulado | Modelagem de dados (DDIA) |
| 2 | Extração, comparação e fila | Transações (DDIA), fronteiras (Arquitetura limpa) |
| 3 | Fluxo fixo A e primeira avaliação | Avaliação (AI Engineering) |
| 4 | Agente B e comparação A × B | Agentes (AI Engineering) |
| 5 | Telas, demo publicada e estudo de caso em inglês | Trade-offs (Fundamentos da arquitetura) |
| 6 (versão 2) | Kafka, auditoria e métricas | Streams (DDIA, cap. 11) |

As etapas 1 a 5 formam a versão 1.

## 10. Idioma e documentação

Interface, código, README, ADRs e estudo de caso em inglês; valores em dólar. Este design fica em português, para a aprovação. Uma conversa curta com alguém de contas a pagar é recomendada antes da etapa 3, mas não bloqueia o trabalho.

## 11. O que fica com quem constrói

Bibliotecas, esquema detalhado das tabelas, estrutura de pastas, prompts, layouts dos PDFs, detalhes visuais e tempos de espera das repetições.
