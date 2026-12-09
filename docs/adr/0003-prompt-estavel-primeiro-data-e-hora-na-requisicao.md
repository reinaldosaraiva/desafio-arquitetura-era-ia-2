# 0003. Ordenar o prompt por estabilidade: instruções fixas primeiro, data e hora no bloco da requisição

- Status: aceita
- Data: 2026-12-09
- Nível: software

## Contexto

O provider faz cache de prompt por prefixo: acima de 1.024 tokens em comum com uma chamada recente ao
mesmo modelo, os tokens do prefixo comum (arredondados para baixo em blocos de 128) são cobrados a 10%.
Qualquer caractere diferente no começo zera o aproveitamento daquele ponto em diante.

Desde 12/08 (`app/CHANGELOG.md`) a mensagem de sistema começa com `Data e hora atual: <carimbo com
microssegundos>`. Duas chamadas seguidas nunca têm um prefixo em comum. Foi o que o
[INC-04](../incidents/INC-04.md) mostrou: o custo por dia saltou de US$ 1,59 para US$ 5,43 com o mesmo
volume, sem nenhum erro, e os colaboradores notaram a demora.

Medido na aplicação recebida, duas perguntas seguidas que chegam ao modelo:

| Chamada | `input_tokens` | `cached_tokens` | `cost_usd` | `duration_ms` |
|---|---|---|---|---|
| 1ª | 1657 | 0 | 0,0044925 | 1314 |
| 2ª | 1643 | 0 | 0,0045175 | 1368 |

O manual de instruções tem 5.759 caracteres, uns 1.440 tokens, e é idêntico em toda chamada.

## Opções consideradas

1. Tirar a data e a hora do prompt. Devolve o cache, mas desfaz a feature de 12/08, que responde perguntas que dependem do dia.
2. Reduzir a precisão do carimbo (minuto, segundo) e mantê-lo no início. Só aproveita chamadas dentro do mesmo minuto ou segundo: depende do acaso.
3. Manter a data e a hora, fora do começo do prompt: o que nunca muda vem primeiro, o que muda a cada chamada vem depois.

## Decisão

Opção 3. A mensagem de sistema é só o manual. A mensagem do usuário é montada nesta ordem: `TASK`,
`QUESTION`, a linha `DATA E HORA`, `EMPRESA` e `CONTEXT`. O formato que o provider exige (primeira linha
`TASK: answer`, depois `QUESTION:`, linhas ignoradas até `CONTEXT:`) é respeitado; a data e a hora
seguem indo em toda chamada, agora como dado da requisição, que é o que são.

A pergunta vem antes da data de propósito: o prefixo comum de duas chamadas termina no primeiro caractere
diferente das perguntas, que é o máximo que se pode reaproveitar.

## Consequências

- Melhora: a segunda chamada em diante sai com 1.408 tokens lidos do cache, US$ 0,0013395 (70% a menos) e
  804 ms (38% a menos), na medição do INC-04.
- Melhora: o manual passa a ser um prefixo estável por construção, e um teste unitário fixa a folga.
- Piora: a data e a hora aparecem depois da pergunta no texto que o modelo lê, não nas instruções.
- A passar a vigiar: se o manual encolher abaixo de cerca de 4.000 caracteres, o prefixo comum cai do
  limite de 1.024 tokens. O teste `test_prefixo_comum_de_duas_chamadas_paga_como_cache` exige dois blocos
  (256 tokens) de folga, uns 5.070 caracteres, e falha antes disso.

## Evidência

```sh
curl -s -X POST localhost:8090/admin/reset
ask tok-daniela "Qual a operadora do plano de saúde?"
ask tok-daniela "As férias coletivas são descontadas do saldo?"
curl -s "localhost:8090/admin/calls?last=10"
```

A chamada `answer` mais recente traz `cached_tokens: 1408`. Em development, o trace mostra a data e a
hora na mensagem do usuário:

```sh
APP_ENV=development docker compose up -d --build --wait
ask tok-carlos "Quantos dias de férias eu tenho?"
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=20" | grep -o 'DATA E HORA: [^\\]*'
# DATA E HORA: 2026-12-09T09:27:45-03:00
```

Item da suíte que prova a decisão: `inc04-prefixo-do-prompt-reaproveitado-pelo-provider` (`cached_tokens >=
1024` na segunda chamada). A data e a hora no trace são provadas por
`inc06-development-mensagens-enviadas-ao-modelo-no-trace`. Código: `app/assistant/prompt.py`
(`system_prompt`, `build_messages`).
