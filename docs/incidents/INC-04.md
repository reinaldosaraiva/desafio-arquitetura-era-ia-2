# INC-04: o custo com IA mais que triplicou, sem nenhum erro

- Relato: [incidents/INC-04-custo-sem-erro.md](../../incidents/INC-04-custo-sem-erro.md)
- Correção: [ADR 0003](../adr/0003-prompt-estavel-primeiro-data-e-hora-na-requisicao.md)
- Item da suíte: `inc04-prefixo-do-prompt-reaproveitado-pelo-provider`

Comandos executados contra a aplicação recebida (tag `v1-baseline`), num ambiente recém-subido, sempre
pela borda. Os números de linha são os do código recebido.

## Reprodução

```sh
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
curl -s -X POST localhost:8090/admin/reset; echo
ask tok-daniela "Qual a operadora do plano de saúde?"
ask tok-daniela "As férias coletivas são descontadas do saldo?"
curl -s "localhost:8090/admin/calls?last=10"
```

## O que foi observado

Duas perguntas seguidas, de empresas e assuntos diferentes, cerca de um segundo e meio de intervalo,
ambas com `origin: model`. Em `/admin/calls`, da mais recente para a mais antiga:

| tarefa | `input_tokens` | `cached_tokens` | `output_tokens` | `cost_usd` | `duration_ms` |
|---|---|---|---|---|---|
| answer (férias coletivas) | 1643 | 0 | 41 | 0,0045175 | 1368 |
| answer (operadora) | 1657 | 0 | 35 | 0,0044925 | 1314 |

`cached_tokens` é zero nas duas: o cache de prompt do provider não aproveita nada. Cada chamada paga a
entrada inteira (US$ 2,50 por milhão de tokens), em vez de pagar 10% pelo prefixo comum. As duas chamadas
têm 1,6 mil tokens de entrada e quase tudo em comum; o custo delas é o mesmo de chamadas sem nada em
comum. É também a latência maior que os colaboradores notaram: o provider cobra 0,4 ms por token de
entrada que não veio do cache.

## Causa

O cache de prompt do provider é casamento de prefixo. A aplicação põe a data e a hora no primeiro
caractere da primeira mensagem, então o prefixo comum entre duas chamadas termina antes de começar.

`app/assistant/prompt.py:66-68`:

```python
def system_prompt() -> str:
    now = datetime.now(BRT).isoformat()
    return f"Data e hora atual: {now}\n\n{MANUAL}"
```

`app/assistant/CHANGELOG.md`, entrada de 2026-08-12, a data em que o custo pulou:

```markdown
- O assistente passa a receber a data e a hora atuais no início das instruções do modelo.
```

O manual inteiro (cerca de 1,4 mil tokens, idêntico em toda chamada) vem depois de um carimbo de tempo
com microssegundos. A feature é legítima: continua existindo depois da correção. O que muda é onde o dado
variável fica.

## Correção

Registrada no [ADR 0003](../adr/0003-prompt-estavel-primeiro-data-e-hora-na-requisicao.md): o prompt é
ordenado por estabilidade. As instruções fixas abrem a mensagem de sistema; a data e a hora vão no bloco
da requisição, depois da pergunta e antes do contexto. Duas chamadas seguidas passam a compartilhar o
prefixo das instruções, e a segunda sai com `cached_tokens >= 1024`.

## Depois da correção

Os mesmos comandos, na `main`, em ambiente limpo. As duas perguntas continuam chegando ao modelo:

| Chamada | `input_tokens` | `cached_tokens` | `output_tokens` | `cost_usd` | `duration_ms` |
|---|---|---|---|---|---|
| answer (operadora) | 1641 | 0 | 35 | 0,0044525 | 1308 |
| answer (férias coletivas) | 1639 | 1408 | 41 | 0,0013395 | 804 |

A segunda chamada lê 1.408 tokens do cache do provider, acima do mínimo de 1.024: custa 70% a menos e
responde em 38% menos tempo. A data e a hora seguem em toda chamada; em development o trace mostra a linha
`DATA E HORA: 2026-12-09T09:27:45-03:00` logo depois da pergunta.
