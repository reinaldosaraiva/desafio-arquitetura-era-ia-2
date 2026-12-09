# Vereda RH: do incidente à arquitetura confiável

Fork de [devfullcycle/desafio-arquitetura-era-ia-2](https://github.com/devfullcycle/desafio-arquitetura-era-ia-2)
com a resposta de arquitetura aos seis incidentes de setembro no assistente de RH com IA.

**Estado desta tag (`v1-baseline`).** `app/` é exatamente o do repositório base. Este commit traz o
diagnóstico dos seis incidentes e a suíte de avaliação que os reproduz, com o relatório dela contra a
aplicação recebida em `evals/baselines/v1-baseline.json`: dos 49 itens, os 19 de incidente reprovam, 29
passam e 1 só roda em development. As correções,
a telemetria com o Collector, o gate e os ADRs vêm nos commits seguintes, na `main`.

## Como rodar

Requisitos: Docker e Docker Compose v2. O ambiente usa as portas 8000, 8090, 8091, 5432 e 16686 do host.

```sh
cp .env.example .env
docker compose down -v && docker compose up -d --build --wait
curl -s localhost:8000/health
curl -s localhost:8000/ask -H "Authorization: Bearer tok-ana" -H "Content-Type: application/json" \
  -d '{"question": "Com quantos dias de antecedência preciso pedir férias?"}'
```

Suíte e relatório (sempre a partir de um ambiente limpo, porque a aplicação não tem rota de reset para
os caches):

```sh
docker compose down -v && docker compose up -d --build --wait
make suite    # = docker compose run --rm --build -u $(id -u):$(id -g) evals
```

`make suite` roda a suíte pela borda e grava `evals/reports/<instante>-<ambiente>.json`. O formato dos
itens, das verificações e do relatório está em [evals/README.md](evals/README.md).

## Incidentes

| Incidente | Resumo | Diagnóstico |
|---|---|---|
| INC-01 | Colaborador da Boreal recebeu o benefício da Estrela: a chave do cache de respostas é só a pergunta, sem a empresa. | [INC-01.md](docs/incidents/INC-01.md) |
| INC-02 | Saldo de férias de outra pessoa: a resposta a uma pergunta pessoal é cacheada sem o colaborador e nunca é invalidada quando o hr-fake muda. | [INC-02.md](docs/incidents/INC-02.md) |
| INC-03 | Benefício revogado continua sendo oferecido: a remoção só apaga o documento; ficam os trechos órfãos no índice e as respostas nos caches. | [INC-03.md](docs/incidents/INC-03.md) |
| INC-04 | Custo com IA mais que triplicou: a data e a hora no primeiro caractere do prompt zeram o casamento de prefixo do cache do provider. | [INC-04.md](docs/incidents/INC-04.md) |
| INC-05 | O assistente pediu CPF e senha por e-mail: um comentário HTML no documento entra no contexto como instrução e a saída do modelo é entregue sem tratamento. | [INC-05.md](docs/incidents/INC-05.md) |
| INC-06 | CPF e salário na telemetria: o prompt inteiro vai para o trace em qualquer ambiente, direto para o Jaeger. | [INC-06.md](docs/incidents/INC-06.md) |
