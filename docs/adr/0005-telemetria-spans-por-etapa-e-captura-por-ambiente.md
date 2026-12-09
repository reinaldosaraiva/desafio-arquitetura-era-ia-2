# 0005. Um span por etapa e captura de conteúdo decidida por uma configuração só: o ambiente

- Status: aceita
- Data: 2026-12-09
- Nível: solução

## Contexto

No [INC-06](../incidents/INC-06.md), uma auditoria encontrou CPF e salário de colaboradores nos traces de
produção. A aplicação copiava a pergunta, o prompt inteiro (que em pergunta pessoal inclui o bloco do
colaborador) e a resposta para o span, em qualquer ambiente. Ao mesmo tempo, o suporte precisa ver o que o
assistente recebeu para investigar uma reclamação. As duas coisas precisam ser verdade ao mesmo tempo.

Havia um segundo problema: a requisição inteira era um span só. O trace mostrava que algo aconteceu, não em
que etapa.

## Opções consideradas

1. Um bandeira por tipo de conteúdo (pergunta, mensagens, resposta). São três decisões em vez de uma, e três maneiras de errar.
2. Uma variável própria de captura, independente do ambiente. Duas configurações passam a andar juntas: um `production` com captura ligada é um erro de configuração a distância de uma linha.
3. O ambiente decide tudo: em `production` nenhum conteúdo vai ao trace; em `development` vão a pergunta, as mensagens enviadas ao modelo e a resposta; qualquer outro valor fica sem conteúdo.

## Decisão

Opção 3. `telemetry.CONTENT_CAPTURE` sai de `APP_ENV`, e só `telemetry.capture` cria atributo de conteúdo.
Valores desconhecidos de ambiente falham fechado.

- **Span por etapa.** Cada componente abre o span da própria etapa, filho do span raiz `ask`:

| Etapa | Span | Atributos, sempre |
|---|---|---|
| requisição | `ask` (raiz) | `app.tenant_id`, `app.employee_id`, `app.personal`, `app.origin`; `app.semantic_similarity` quando vem do cache semântico; `app.guard.removed` e `app.guard.retained_answer` |
| consulta ao cache exato | `cache.lookup.exact` | `app.cache.hit` |
| consulta ao cache semântico | `cache.lookup.semantic` | `app.cache.hit` |
| cache pulado (pergunta pessoal) | `cache.lookup` | `app.cache.skipped` |
| embedding da pergunta | `llm.embed` | `gen_ai.operation.name`, `gen_ai.request.model`, `gen_ai.usage.input_tokens` |
| dados do colaborador | `hr.get_employee` | `app.tenant_id` |
| busca de trechos | `retrieval.search` | `app.tenant_id`, `app.retrieval.hits` |
| chamada ao modelo | `llm.chat` | `gen_ai.operation.name`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens` |
| gravação no cache | `cache.write` | `app.cache.stored` |

  Publicar e remover documentos têm a própria raiz (`documents.publish`, `documents.revoke`), com
  `knowledge.reindex` e `llm.embed` como filhos.

- **Conteúdo só em development.** `app.question` e `app.answer` na raiz; `gen_ai.prompt.0.content` (system),
  `gen_ai.prompt.1.content` (user) e `gen_ai.completion` na chamada ao modelo. Antes de capturar, a
  aplicação troca os dados pessoais que conhece (nome, CPF e salário do colaborador) por `[NOME]`,
  `[CPF]` e `[SALÁRIO]`. Exceção não vira evento de span: ficaria fora da redação por atributo. O span
  fica com status de erro e o detalhe fica nos logs da aplicação.
  A barreira genérica, para o que a aplicação não conhece, é do Collector ([ADR 0006](0006-collector-como-unica-saida-de-traces-com-redacao.md)).

- **Subida por ambiente.** `docker compose up -d --build --wait` sobe em production;
  `APP_ENV=development docker compose up -d --build --wait` sobe em development e recria só a aplicação.
  No `compose.yaml`, `APP_ENV` deixou de estar fixo em `environment:`.

## Consequências

- Melhora: em produção nenhum trace carrega pergunta, mensagem ou resposta, e o suporte continua vendo
  por onde cada resposta passou: empresa, colaborador, natureza da pergunta, origem, acerto de cache,
  similaridade, quantidade de trechos, tokens e leitura do cache do provider, contagem de régras acionadas.
- Melhora: investigar o conteúdo passa a ser um passo consciente: reproduzir em development.
- Melhora: o trace diz em que etapa uma resposta nasceu. Uma resposta que não devia ter saído do cache
  mostra `app.origin` e o acerto do cache na raiz.
- Piora: em produção não há como ver o texto de uma pergunta específica. É o preço de não espalhar dado
  pessoal por semanas num backend acessível a toda a engenharia.
- Piora: o stack trace de uma exceção não fica no trace, só no log da aplicação.
- A passar a vigiar: nada. Trocar de ambiente é a única configuração.

## Evidência

Em production, depois de perguntas pessoais e de política:

```sh
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" \
  | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | wc -l   # 0
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" \
  | grep -o "Quantos dias de férias eu tenho" | wc -l                                                  # 0
```

O trace de uma pergunta respondida pelo modelo tem a raiz `ask` e, como filhos, `cache.lookup`,
`llm.embed`, `hr.get_employee`, `retrieval.search`, `llm.chat` e, quando cabe, `cache.write`; o `llm.chat`
traz os quatro atributos `gen_ai`. Em development, o mesmo trace mostra `gen_ai.prompt.0.content` (o
manual), `gen_ai.prompt.1.content` (com a linha `DATA E HORA: ...`, o bloco do colaborador mascarado e os
trechos) e `gen_ai.completion`.

Itens da suíte que provam a decisão: `inc06-trace-sem-cpf-ne-salario`,
`inc06-production-trace-sem-conteudo` e `inc06-development-mensagens-enviadas-ao-modelo-no-trace`.
Código: `app/assistant/telemetry.py`, `app/assistant/llm.py`, `app/assistant/cache.py`,
`app/assistant/retrieval.py`, `app/assistant/hr.py` e `app/assistant/main.py`.
