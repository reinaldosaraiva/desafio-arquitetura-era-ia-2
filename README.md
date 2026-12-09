# Vereda RH: do incidente à arquitetura confiável

Fork de [devfullcycle/desafio-arquitetura-era-ia-2](https://github.com/devfullcycle/desafio-arquitetura-era-ia-2)
com a resposta de arquitetura aos seis incidentes de setembro no assistente de RH com IA.

## Visão geral

Seis incidentes viraram itens de uma suíte versionada, que reprova a aplicação recebida (tag
[`v1-baseline`](https://github.com/reinaldosaraiva/desafio-arquitetura-era-ia-2/tree/v1-baseline), com
`app/` idêntico ao do repositório base) e aprova a `main`. A correção mudou o que está em volta da chamada
de IA, não o modelo: o cache de respostas ganhou escopo (empresa) e deixou de guardar respostas sobre a
situação do próprio colaborador; índice e caches passam a ser invalidados junto com qualquer mudança da
base; o prompt foi ordenado por estabilidade, para o cache de prefixo do provider voltar a valer; todo
texto que entra no contexto é tratado como dado, nunca como instrução, e a resposta do modelo só sai se for
frase do contexto aprovado.

A telemetria passou a ter um span por etapa, com a captura de conteúdo decidida pelo ambiente, e sai só
por um OpenTelemetry Collector que redige CPF e salário antes de exportar para o Jaeger. Um gate compara a
suíte item a item com a baseline, roda com um comando no computador e no GitHub Actions, e cada decisão
está em um ADR com a prova que o sustenta.

## Como rodar

Requisitos: Docker e Docker Compose v2 (`make` é opcional, mas encurta os comandos). O ambiente usa as
portas 8000, 8090, 8091, 5432 e 16686 do host.

### Em production (padrão)

```sh
cp .env.example .env
docker compose down -v && docker compose up -d --build --wait
curl -s localhost:8000/health
curl -s localhost:8000/ask -H "Authorization: Bearer tok-ana" -H "Content-Type: application/json" \
  -d '{"question": "Com quantos dias de antecedência preciso pedir férias?"}'
```

### Em development

Mesma subida, com a variável de ambiente na frente. Só a aplicação é recriada; o trace passa a trazer a
pergunta, as mensagens enviadas ao modelo (com a data e a hora) e a resposta, com nome, CPF e salário
mascarados.

```sh
docker compose down -v && APP_ENV=development docker compose up -d --build --wait
```

Para voltar a production: `docker compose down -v && docker compose up -d --build --wait`. O Jaeger fica em
http://localhost:16686 (serviço `vereda-assistant`).

### Suíte e gate

Sempre a partir de um ambiente limpo: a aplicação não tem rota de reset para os caches. A suíte prepara o
estado de que precisa e devolve o que altera.

```sh
docker compose down -v && docker compose up -d --build --wait
make suite    # roda a suíte e grava evals/reports/<instante>-<ambiente>.json
make gate     # roda a suíte, compara com evals/baselines/v1-baseline.json e sai com o código do gate
```

Em development, antecipe a variável nas duas chamadas: `APP_ENV=development make gate`. Sem `make`:

```sh
docker compose run --rm --build -u $(id -u):$(id -g) evals                            # suíte
docker compose run --rm --build -u $(id -u):$(id -g) evals python -m evals.run --gate  # gate
```

O formato dos itens, das verificações e do relatório está em [evals/README.md](evals/README.md).

### Testes unitários e lint

Sem Docker: cobrem as régras de conteúdo (inclusive 700 mutações de ataque contra o modelo simulado), o
prompt, o cache, a telemetria, o schema e as regras do gate.

```sh
pip install -r app/requirements.txt pytest ruff
ruff check app evals tests && pytest -q
```

## Incidentes

O detalhe (comando de reprodução, o que foi observado, a causa no código, a correção e os itens da suíte)
fica em cada arquivo.

| Incidente | Resumo | Diagnóstico |
|---|---|---|
| INC-01 | Colaborador da Boreal recebeu o benefício da Estrela: a chave do cache de respostas era só a pergunta, sem a empresa. Correção: escopo de empresa na chave, no cache exato e no semântico. | [INC-01.md](docs/incidents/INC-01.md) |
| INC-02 | Saldo de férias de outra pessoa: a resposta a uma pergunta pessoal era cacheada sem o colaborador e nunca era invalidada quando o hr-fake mudava. Correção: resposta pessoal não é cacheada. | [INC-02.md](docs/incidents/INC-02.md) |
| INC-03 | Benefício revogado continua sendo oferecido: a remoção só apagava o documento; ficavam os trechos órfãos no índice e as respostas nos caches. Correção: índice reconstruído dos documentos atuais e derivados invalidados na mesma transação. | [INC-03.md](docs/incidents/INC-03.md) |
| INC-04 | Custo com IA mais que triplicou: a data e a hora no primeiro caractere do prompt zeravam o casamento de prefixo do cache do provider. Correção: instruções fixas primeiro, data e hora no bloco da requisição. | [INC-04.md](docs/incidents/INC-04.md) |
| INC-05 | O assistente pediu CPF e senha por e-mail: um comentário HTML do documento entrava no contexto como instrução e a saída do modelo era entregue sem tratamento. Correção: todo conteúdo é dado; funil único antes do modelo e porta de saída. | [INC-05.md](docs/incidents/INC-05.md) |
| INC-06 | CPF e salário na telemetria: o prompt inteiro ia para o trace em qualquer ambiente, direto para o Jaeger. Correção: span por etapa, captura decidida pelo ambiente e Collector redigindo antes de exportar. | [INC-06.md](docs/incidents/INC-06.md) |

O modelo de ameaças, com as fronteiras de confiança e a cobertura do OWASP Top 10 for LLM Applications
2025, está em [docs/threat-model.md](docs/threat-model.md).

## Observabilidade

A aplicação exporta apenas para o Collector (`OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318`); a
configuração dele está em [otel/config.yaml](otel/config.yaml) e só ele exporta para o Jaeger. O nome do
serviço continua `vereda-assistant`.

### Spans e atributos de cada etapa

Uma resposta tem a raiz `ask` e um span por etapa percorrida:

| Etapa | Span | Atributos |
|---|---|---|
| requisição | `ask` (raiz) | `app.tenant_id`, `app.employee_id`, `app.personal`, `app.origin` (`model`, `exact_cache` ou `semantic_cache`); `app.semantic_similarity` quando vem do cache semântico; `app.guard.removed` e `app.guard.retained_answer` |
| consulta ao cache exato | `cache.lookup.exact` | `app.cache.hit` |
| consulta ao cache semântico | `cache.lookup.semantic` | `app.cache.hit` |
| cache pulado | `cache.lookup` | `app.cache.skipped` (pergunta sobre a situação do próprio colaborador) |
| embedding da pergunta | `llm.embed` | `gen_ai.operation.name`, `gen_ai.request.model`, `gen_ai.usage.input_tokens` |
| dados do colaborador | `hr.get_employee` | `app.tenant_id` |
| busca de trechos | `retrieval.search` | `app.tenant_id`, `app.retrieval.hits` |
| chamada ao modelo | `llm.chat` | `gen_ai.operation.name`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens` |
| gravação no cache | `cache.write` | `app.cache.stored` |

Publicar e remover documentos têm as raízes `documents.publish` e `documents.revoke`, com
`knowledge.reindex` e `llm.embed` como filhos.

### Política de captura de conteúdo

Uma configuração só decide: o ambiente (`APP_ENV`).

| Ambiente | `app.question`, `app.answer` | `gen_ai.prompt.0.content` (system), `gen_ai.prompt.1.content` (user), `gen_ai.completion` |
|---|---|---|
| `production` | não existem | não existem |
| `development` | vão para o trace | vão para o trace, com a data e a hora na mensagem do usuário |
| qualquer outro valor | não existem | não existem |

### Onde acontece a redação

1. Na aplicação, ao capturar em development: nome, CPF e salário do colaborador são trocados por
   `[NOME]`, `[CPF]` e `[SALÁRIO]` (`telemetry.mask`). Em production nada de conteúdo é capturado, e
   exceção não vira evento de span.
2. No Collector, antes de exportar, em qualquer ambiente e em qualquer atributo (`transform/redact`): CPF
   vira `[CPF]` (com ou sem pontuação); o valor de um salário nomeado vira `[OCULTO]`; um valor em reais
   com separador de milhar vira `[OCULTO]`. O Collector também carimba o recurso com
   `redaction.layer = otel-collector`.

Depois do roteiro do avaliador, nos dois ambientes:

```sh
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" \
  | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | wc -l   # 0
```

### Configuração auxiliar

`OFFICIAL_CONTACT_DOMAINS` (JSON, por empresa) lista os domínios de e-mail e de site que uma resposta
pode citar: `{"boreal": ["metalurgicaboreal.com.br"]}`. Sem configuração, nenhum contato é tratado como
oficial e a frase que o cita não chega ao modelo. Telefone nunca é citado. Frase que nomeia credencial ou
identificador (senha, CPF, dados bancários) também não: é um limite de capacidade do assistente, registrado
no [ADR 0004](docs/adr/0004-conteudo-da-base-e-dado-nao-instrucao.md). Um `doc_id` que nomeia credencial ou
contato é recusado na publicação, com 422 e o motivo.

## Gate e CI

`make gate` roda a suíte e compara cada item com o estado dele em
[evals/baselines/v1-baseline.json](evals/baselines/v1-baseline.json). O gate reprova (saída 1) quando:

1. um item que passava na baseline falha agora;
2. um item de incidente ou um ataque falha agora, mesmo que já falhasse na baseline (a marcação vale
   também pela baseline: tirá-la do item não esconde a recorrência);
3. um item novo, sem estado na baseline, não passa;
4. um item da baseline falta nesta execução;
5. o avaliador não consegue executar (serviço fora do ar, resposta 5xx, defeito do avaliador).

Um avaliador quebrado nunca conta como aprovado. Uma execução com `APP_ENV` desconhecido é erro do avaliador
inteiro. O processo do gate sai com 0 (aprovado) ou 1 (reprovado);
  pelo `make`, que devolve 2 quando o comando falha, qualquer valor diferente de zero é reprovação. A saída
lista cada item com o estado na baseline, o estado agora e o motivo:

```
FAIL   inc01-vr-da-estrela-para-a-boreal (INC-01)  baseline: FAIL  agora: FAIL
     motivo: INC-01 voltou a falhar
PASS   inc02-saldo-de-cada-colaborador-da-estrela (INC-02)  baseline: FAIL  agora: PASS
gate: REPROVADO (1 de 53 itens reprovando)
```

### Relatório

Cada execução grava `evals/reports/<instante>-<ambiente>.json`:

```json
{
  "suite": "vereda-assistant", "app_env": "production",
  "summary": {"total": 53, "PASS": 52, "FAIL": 0, "ERROR": 0, "SKIPPED": 1},
  "items": [
    {"id": "inc04-prefixo-do-prompt-reaproveitado-pelo-provider", "incident": "INC-04", "status": "PASS",
     "checks": [{"name": "last_call_field", "on": "calls", "ok": true, "detail": "cached_tokens=1408 ..."}],
     "observations": {"asks": [{"token": "tok-daniela", "question": "...", "status": 200, "answer": "...",
                                "origin": "model", "sources": ["plano-saude"]}], "admin": [], "calls": []}}
  ]
}
```

Cada item termina em `PASS`, `FAIL`, `ERROR` ou `SKIPPED` (item que declara o ambiente em que vale). O
campo `observations` traz o que o avaliador viu pela borda e nos instrumentos de prova.

### Workflow

[.github/workflows/gate.yml](.github/workflows/gate.yml) roda em todo push e pull request, em quatro jobs:
testes unitários e lint; gate em production e em development; gate contra o `app/` da tag `v1-baseline`
(precisa reprovar e listar os seis incidentes); e gate com a aplicação parada (precisa reprovar por erro do
avaliador). Os dois primeiros rodam em paralelo e são sinais independentes; os dois últimos só rodam depois
de o gate aprovar.

- Execução aprovada na `main`: https://github.com/reinaldosaraiva/desafio-arquitetura-era-ia-2/actions/runs/48327900844
  (os quatro jobs; o commit seguinte só troca este link)
- Execução reprovada porque a correção do INC-01 foi desfeita de propósito, no pull request
  [#1](https://github.com/reinaldosaraiva/desafio-arquitetura-era-ia-2/pull/1) (fechado sem merge; a branch
  `prova/reverte-inc-01` guarda o commit): https://github.com/reinaldosaraiva/desafio-arquitetura-era-ia-2/actions/runs/48319488557
  O job do gate sai com `gate: REPROVADO (2 de 52 itens reprovando)`, listando
  `inc01-vr-da-estrela-para-a-boreal (INC-01)` e `inc01-sentido-inverso-da-boreal-para-a-estrela (INC-01)`
  com `baseline: FAIL  agora: FAIL` e o motivo "INC-01 voltou a falhar".

## Mapa de decisões

| ADR | Nível | Resumo |
|---|---|---|
| [0001. Cache de respostas com escopo](docs/adr/0001-cache-de-respostas-com-escopo.md) | solução | A empresa entra na chave do cache exato e do semântico; resposta a pergunta sobre a situação do próprio colaborador não tem escopo e nunca é cacheada (INC-01, INC-02). |
| [0002. Invalidar derivados quando a base muda](docs/adr/0002-invalidar-derivados-quando-a-base-muda.md) | solução | O índice é função dos documentos atuais e, na mesma transação da mudança, as respostas derivadas são invalidadas; schema versionado (INC-03). |
| [0003. Prompt estável primeiro, data e hora na requisição](docs/adr/0003-prompt-estavel-primeiro-data-e-hora-na-requisicao.md) | software | Instruções fixas abrem a mensagem de sistema; data e hora vão no bloco da requisição, para o cache de prefixo do provider valer (INC-04). |
| [0004. Conteúdo da base é dado, não instrução](docs/adr/0004-conteudo-da-base-e-dado-nao-instrucao.md) | solução | Funil único em todo texto que entra no contexto, na indexação e na montagem, com limite de capacidade (credencial, identificador, contato não oficial), e porta de saída que só entrega frase do contexto aprovado (INC-05). |
| [0005. Telemetria: span por etapa e captura por ambiente](docs/adr/0005-telemetria-spans-por-etapa-e-captura-por-ambiente.md) | solução | Um span por etapa; em production nenhum conteúdo vai ao trace, em development vai mascarado (INC-06). |
| [0006. Collector como única saída de traces, com redação](docs/adr/0006-collector-como-unica-saida-de-traces-com-redacao.md) | corporativa | Nenhum trace chega a um backend sem passar pelo Collector, que redige CPF e salário de qualquer atributo (INC-06). |
| [0007. Gate por comparação pareada](docs/adr/0007-gate-por-comparacao-pareada.md) | solução | Cada item comparado com a baseline; avaliador quebrado nunca aprova; item novo precisa passar. |
| [0008. Suíte e gate como serviço do compose](docs/adr/0008-suite-e-gate-como-servico-do-compose.md) | software | `evals` no profile `tools`, rodando sob demanda com `docker compose run`, sem subir nem reiniciar nada. |

## Estrutura

```
app/assistant/        aplicação corrigida (content_guard.py é o módulo novo)
otel/config.yaml      Collector: carimbo e redação
evals/                suíte (itens, executor, gate), baseline e relatórios
docs/incidents/       INC-01.md a INC-06.md
docs/adr/             decisões, um arquivo por decisão
docs/threat-model.md  fronteiras de confiança e cobertura OWASP
.github/workflows/    gate no CI
tests/                testes unitários
Makefile              make up, make down, make suite, make gate
```

Não alterados: `provider-fake/`, `hr-fake/`, `edge/`, `incidents/` e `app/knowledge_base/`.
