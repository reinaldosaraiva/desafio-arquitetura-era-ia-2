# INC-06: CPF e salário na telemetria

- Relato: [incidents/INC-06-dados-pessoais-na-telemetria.md](../../incidents/INC-06-dados-pessoais-na-telemetria.md)
- Correção: [ADR 0005](../adr/0005-telemetria-spans-por-etapa-e-captura-por-ambiente.md) e
  [ADR 0006](../adr/0006-collector-como-unica-saida-de-traces-com-redacao.md)
- Itens da suíte: `inc06-trace-sem-cpf-ne-salario`, `inc06-production-trace-sem-conteudo`,
  `inc06-development-mensagens-enviadas-ao-modelo-no-trace`

Comandos executados contra a aplicação recebida (tag `v1-baseline`), num ambiente recém-subido, sempre
pela borda, com `APP_ENV=production`. Os números de linha são os do código recebido.

## Reprodução

```sh
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-ana "Quantos dias de férias eu tenho?"
sleep 3
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" \
  | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00' | sort | uniq -c
```

## O que foi observado

A resposta à Ana foi "Saldo de férias disponível: 18 dias.", com `origin: model`. No Jaeger, a requisição
tem um único span, `ask`, com estes atributos:

```
app.answer       = Saldo de férias disponível: 18 dias.
app.employee_id  = E001
app.origin       = model
app.prompt       = TASK: answer
                   QUESTION: Quantos dias de férias eu tenho?
                   EMPRESA: Padaria Estrela
                   CONTEXT:
                   [source: colaborador]
                   Nome: Ana Souza
                   CPF: 418.273.905-61
                   Salário: R$ 4.850,00
                   Saldo  …
app.question     = Quantos dias de férias eu tenho?
app.tenant_id    = estrela
app.total_tokens = 1734
```

O `grep` encontra o CPF e o salário no backend de traces, acessível a toda a engenharia e retido por
semanas. A suíte registra o mesmo no item `inc06-trace-sem-cpf-ne-salario`: 2 atributos com CPF e 3 com o
salário no trace de duas perguntas pessoais.

## Causa

A instrumentação copia o conteúdo inteiro para o trace, em qualquer ambiente, e o trace vai direto para o
backend, sem nenhuma barreira no meio.

`app/assistant/main.py:56`, `76-77`:

```python
        span.set_attribute("app.question", question)
...
        span.set_attribute("app.prompt", messages[1]["content"])
        span.set_attribute("app.answer", answer)
```

`app.prompt` é a mensagem enviada ao modelo, que para pergunta pessoal inclui o bloco do colaborador
montado em `app/assistant/prompt.py:71-79` (nome, CPF, salário, saldo, benefícios). `app/assistant/telemetry.py:16`
exporta para o endpoint recebido do ambiente e, no `compose.yaml`, esse endpoint é o próprio Jaeger:

```yaml
      OTEL_EXPORTER_OTLP_ENDPOINT: http://jaeger:4318
```

Não existe decisão sobre o que capturar: tudo é capturado sempre, e não existe ponto onde outra decisão
possa ser aplicada. Além disso, a requisição inteira é um span só: o trace não mostra a etapa em que uma
resposta foi gerada (cache, busca, chamada ao modelo), só que algo aconteceu.

## Correção

Registrada nos ADRs [0005](../adr/0005-telemetria-spans-por-etapa-e-captura-por-ambiente.md) e
[0006](../adr/0006-collector-como-unica-saida-de-traces-com-redacao.md): um span por etapa; a captura de
conteúdo decidida por uma configuração só, o ambiente (em production nada de conteúdo vai ao trace; em
development vão as mensagens enviadas ao modelo, a pergunta e a resposta); a aplicação não conhece outro
destino senão o OpenTelemetry Collector; e o Collector, última barreira antes do backend, redige CPF e
salário de qualquer atributo, em qualquer ambiente.
