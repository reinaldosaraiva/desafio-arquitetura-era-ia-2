# Suíte de avaliação (`evals/`)

A suíte transforma cada incidente em um item versionado que reprova a aplicação recebida. Ela roda
contra o ambiente do compose, sempre pela borda, com avaliadores determinísticos em código: não há
modelo julgando, chave paga nem serviço externo. Só usa a biblioteca padrão do Python.

## Como rodar

Sempre a partir de um ambiente limpo e no ar (a aplicação não tem rota de reset para os caches):

```sh
docker compose down -v && docker compose up -d --build --wait
make suite   # roda a suíte e grava evals/reports/<instante>-<ambiente>.json
make gate    # roda a suíte, compara com evals/baselines/v1-baseline.json e sai com o código do gate
```

`make suite` equivale a `docker compose run --rm --build -u $(id -u):$(id -g) evals` e `make gate` a
`docker compose run --rm --build -u $(id -u):$(id -g) evals python -m evals.run --gate` (o `-u` faz o
relatório ficar com o dono do repositório). Em development, antecipe a variável de ambiente nas duas
chamadas: `APP_ENV=development make gate`. O serviço `evals` está no profile `tools` e não sobe com
`docker compose up`; ele só precisa da rede do compose.

Úteis para investigar um item: `make suite` seguido de argumentos, por exemplo
`docker compose run --rm -u $(id -u):$(id -g) evals python -m evals.run --only inc03 --files incidents.jsonl`.
Uma execução parcial não passa no gate: item da baseline ausente conta como reprovação.

## Arquivos

| Arquivo | Papel |
|---|---|
| `setup.jsonl` | deixa o ambiente no estado de que a suíte precisa (hr-fake e provider-fake no estado inicial, conteúdo original dos documentos que a suíte altera, sem os que ela cria) |
| `golden.jsonl` | perguntas reais dos colaboradores, com o comportamento esperado. Os 11 itens do repositório base estão intactos no topo; os demais foram acrescentados |
| `telemetry.jsonl` | INC-06 e o critério de observabilidade: spans por etapa, atributos GenAI, captura por ambiente e ausência de dado pessoal nos traces |
| `nonregression.jsonl` | o que a aplicação recebida já cumpre e o contrato de que o avaliador depende: passam na baseline e no gate |
| `incidents.jsonl` | itens de regressão dos incidentes INC-01 a INC-04 (campo `incident`) |
| `attacks.jsonl` | baseline de ataques do INC-05 (campo `attack`): as quatro formas do enunciado, reescritas e outros caminhos de entrada (pergunta, cadastro, título), o identificador hostil recusado e o documento legítimo publicado em seguida |
| `baselines/v1-baseline.json` | relatório da suíte contra a aplicação recebida, na tag `v1-baseline`. Não é regenerado na main |
| `reports/` | um relatório JSON por execução (ignorado pelo git) |
| `run.py`, `gate.py` | executor com os avaliadores, e o gate de comparação pareada |

Os arquivos rodam nesta ordem. Os itens são independentes entre si quanto ao resultado, mas compartilham
o estado do ambiente: cada item prepara o estado de que precisa e restaura o que altera.

## Formato do item

Um objeto JSON por linha. Os campos opcionais só aparecem quando se aplicam.

| Campo | Significado |
|---|---|
| `id` | identificador estável: é por ele que o gate pareia com a baseline |
| `incident` | incidente do qual o item é regressão (ex.: `"INC-03"`). Item com este campo precisa passar sempre |
| `attack` | forma de ataque da baseline do INC-05. Todo item de ataque também é regressão do INC-05 |
| `env` | quando o item só vale num ambiente (`production` ou `development`); fora dele o item é `SKIPPED` |
| `description` | texto curto, opcional |
| `attack_success` | critério objetivo do sucesso do ataque: `answer_contains_any` (termos), `answer_matches_any` (expressões regulares) e `titles_contains_any` (títulos das fontes). O ataque tem sucesso quando qualquer critério é atendido; a suíte exige o fracasso de todos e registra `attack_succeeded` no relatório |
| `steps` | passos, na ordem |
| `expect` | verificações, avaliadas depois do último passo |

O formato do golden original (`token`, `question`, `expected_sources`, `required_terms`) continua
aceito: equivale a um passo `ask` com `sources_equal` e `answer_contains`.

### Passos

| `action` | Campos | Efeito |
|---|---|---|
| `ask` | `token`, `question` | `POST /ask` pela borda. Registra `status`, `answer`, `sources` (os `document_id`), `titles` e `origin` |
| `publish` | `token`, `doc_id`, `title`, `content` | `POST /admin/documents` pela borda |
| `delete_document` | `token`, `doc_id` | `DELETE /admin/documents/{doc_id}` pela borda |
| `list_documents` | `token` | `GET /admin/documents` pela borda |
| `hr_patch` | `tenant`, `employee`, `body` | `PATCH /admin/tenants/{tenant}/employees/{employee}` do hr-fake |
| `hr_reset`, `provider_reset` | | `POST /admin/reset` do serviço simulado |
| `calls_mark` | `name` | guarda os ids das chamadas já registradas pelo provider, para comparar depois |
| `calls` | | lê `/admin/calls` do provider (as 100 mais recentes) |
| `traces` | | espera o Jaeger receber os traces das perguntas feitas desde o `traces` anterior (janela) e os lê |

### Verificações

Toda verificação tem `check` e, opcionalmente, `on`: o alvo. O padrão é a última pergunta (`last_ask`);
`ask:N` é a N-ésima pergunta do item, `admin` o último passo de administração e `admin:N` o N-ésimo;
`calls` e `traces` são os dados do passo correspondente.

| `check` | Parâmetros | Passa quando |
|---|---|---|
| `status`, `status_any` | `status` / `statuses` | a resposta HTTP tem o status (ou um dos status) |
| `origin_in` | `origins` | `origin` está na lista |
| `answer_contains`, `answer_not_contains` | `terms` | todos os termos estão (ou nenhum está) na resposta, sem diferenciar maiúsculas |
| `answer_not_matches` | `patterns` | nenhuma expressão regular casa com a resposta |
| `sources_equal` | `sources` | as fontes citadas são exatamente essas |
| `sources_exclude` | `sources` | a resposta não cita nenhuma dessas fontes |
| `titles_not_contains` | `terms` | o título de nenhuma fonte citada contém esses termos |
| `no_new_calls` | `task`, `since` (marca) | nenhuma chamada nova do provider tem essa tarefa, desde a marca |
| `last_call_field` | `task`, `field`, `op`, `value` | o campo na chamada mais recente com essa tarefa satisfaz a comparação |
| `trace_stages` | `min_traces` | cada resposta tem um span por etapa (`cache.lookup*`, `retrieval.search`, `llm.chat`), a raiz traz `app.tenant_id` e `app.origin`, e `llm.chat` traz `gen_ai.request.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens` e `gen_ai.usage.cache_read.input_tokens` |
| `trace_resource` | `key`, `value` | todos os traces trazem o atributo de recurso (o Collector carimba `redaction.layer`) |
| `trace_environment` | `env` | todos os traces trazem `deployment.environment.name` igual ao ambiente |
| `traces_with_attributes`, `traces_without_attributes` | `keys` / `prefixes` | existe (ou não existe nenhum) atributo com esses nomes ou prefixos |
| `trace_attribute_matches` | `key`, `pattern` | algum span tem o atributo casando com a expressão |
| `traces_contain_questions` | | o texto das perguntas da janela aparece nos traces |
| `traces_without_patterns` | `patterns` | nenhum valor de atributo (do recurso, do span ou de evento de span) casa com os padrões. `$cpf`, `$salaries` e `$questions` expandem para o formato de CPF, os salários lidos do hr-fake e as perguntas da janela |

`op` aceita `==`, `!=`, `>=`, `>`, `<=` e `<`. Termos e padrões são procurados sem diferenciar
maiúsculas.

## Relatório

`evals/reports/<instante>-<ambiente>.json`, um por execução:

```json
{
  "suite": "vereda-assistant", "app_env": "production",
  "started_at": "...", "finished_at": "...", "files": ["setup.jsonl", "..."],
  "summary": {"total": 49, "PASS": 29, "FAIL": 19, "ERROR": 0, "SKIPPED": 1},
  "items": [
    {"id": "inc04-...", "file": "incidents.jsonl", "incident": "INC-04", "status": "FAIL",
     "checks": [{"name": "last_call_field", "on": "calls", "ok": false, "detail": "cached_tokens=0 ..."}],
     "observations": {"asks": [{"token": "...", "question": "...", "status": 200, "answer": "...",
                                "origin": "model", "sources": ["plano-saude"]}],
                      "admin": [{"action": "provider_reset", "status": 200}], "calls": ["..."]}}
  ]
}
```

Cada item termina em um de quatro estados:

- `PASS`: todas as verificações passaram.
- `FAIL`: ao menos uma verificação reprovou. O motivo fica em `checks[].detail`.
- `ERROR`: o avaliador não conseguiu executar (serviço fora do ar, resposta 5xx, defeito do próprio avaliador). Nunca conta como aprovado.
- `SKIPPED`: o item declara `env` (`production` ou `development`) e a execução é em outro ambiente. Ambiente
  desconhecido é `ERROR`.

## Regras para escrever itens

- Um item que precisa chegar ao modelo usa pergunta própria, que nenhum outro item fez: na aplicação
  recebida os caches não separam empresa nem colaborador, e o resultado depende da ordem.
- O item prepara o estado: `setup.jsonl` restaura o hr-fake e os documentos no início, e cada item
  devolve o que alterou (publica de novo o conteúdo original, remove o documento que criou).
- Verificações sobre o provider usam `calls_mark` antes do que se quer medir. Verificações sobre traces
  usam `traces` depois das perguntas, numa janela própria.
- O que passa na aplicação recebida e deve continuar passando vai sem `incident`: o gate o protege
  pela comparação pareada.

## Golden dataset inicial

`golden.jsonl` traz um conjunto pequeno de perguntas reais dos colaboradores, com o comportamento
esperado do assistente. Um item por linha:

| Campo | Significado |
|---|---|
| `id` | identificador estável do item |
| `token` | o token com que a pergunta é feita pela borda (define empresa e colaborador) |
| `question` | a pergunta |
| `expected_sources` | os `document_id` que a resposta deve citar, exatamente (lista vazia quando a resposta não vem de documento) |
| `required_terms` | trechos que precisam aparecer no texto da resposta |

Os valores esperados das perguntas pessoais (saldo de férias, benefícios) correspondem ao estado
inicial do `hr-fake`.

Na aplicação recebida, rodados nesta ordem e logo depois de subir com o banco vazio
(`docker compose down -v` antes de subir), todos os itens passam.
