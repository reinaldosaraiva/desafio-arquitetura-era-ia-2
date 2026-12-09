# 0006. Fazer do OpenTelemetry Collector a única saída de traces, com redação de dado pessoal

- Status: aceita
- Data: 2026-12-09
- Nível: corporativa

## Contexto

A aplicação exportava os traces direto para o Jaeger. Não existia ponto, fora da aplicação, onde decidir o
que sai e para onde vai; e a decisão de capturar era tomada uma vez, em código, por aplicação. O
[INC-06](../incidents/INC-06.md) mostrou o resultado: CPF e salário de clientes num backend acessível a
toda a engenharia e retido por semanas. Outros serviços da plataforma chegam ao mesmo backend.

Redigir na aplicação e redigir no Collector protegem coisas diferentes. A aplicação sabe o que está
capturando e conhece os valores exatos dos campos pessoais; o Collector é a última barreira antes do
backend, e protege inclusive do atributo que alguém capturar por engano amanhã.

## Opções consideradas

1. Redigir só na aplicação. Exato, mas cada aplicação precisa acertar sozinha, e um atributo novo amanhã fica desprotegido.
2. Redigir só no Collector. Protege de tudo que passe por ele, mas a aplicação continuaria capturando conteúdo em produção para depois ser apagado.
3. As duas barreiras. A aplicação decide o que capturar ([ADR 0005](0005-telemetria-spans-por-etapa-e-captura-por-ambiente.md)) e mascara os valores pessoais que conhece; o Collector redige por padrão, em qualquer atributo, em qualquer ambiente.

## Decisão

Opção 3, e vale para qualquer serviço que produza traces nesta plataforma: **nenhum trace chega a um
backend sem passar pelo Collector, e o Collector redige antes de exportar.**

- O destino do backend passa a ser configuração do Collector (`otel/config.yaml`). A aplicação só conhece o
  Collector (`OTEL_EXPORTER_OTLP_ENDPOINT`).
- O processador `transform` age em todos os valores de atributo de todos os spans:
  - carimba o recurso com `redaction.layer = otel-collector`, para o próprio trace provar o caminho;
  - troca CPF por `[CPF]`: com pontuação (`\d{3}\.\d{3}\.\d{3}-\d{2}`), ou com onze dígitos isolados,
    colados à palavra "cpf" ou a um separador (`_`, `-`);
  - troca o valor de um salário nomeado ("Salário: R$ 4.850,00") por `[OCULTO]`, mantendo o rótulo;
  - troca qualquer valor com separador de milhar ("R$ 4.850,00"), formato de salário e não de benefício, por
    `[OCULTO]`, mesmo sem rótulo.

A redação é substring, não atributo inteiro: o restante da mensagem continua legível ao suporte em
development.

## Consequências

- Melhora: CPF e salário não chegam ao Jaeger em nenhum ambiente, inclusive de um atributo que a aplicação
  não sabe que é pessoal (um CPF digitado pelo colaborador na pergunta).
- Melhora: o backend vira escolha reversível: trocar ou acrescentar destino é mudar o exportador do
  Collector, sem tocar nas aplicações.
- Melhora: qualquer serviço apontado para o Collector herda a redação.
- Piora: qualquer valor em reais acima de mil é ocultado nos traces, inclusive um teto de reembolso de uma
  política. Em trace, ocultar a mais é o erro aceitável.
- Piora: um ponto a mais na cadeia. Se o Collector cair na subida, `docker compose up --wait` falha e o
  motivo está em `docker compose logs otel-collector`.
- A passar a vigiar: cada novo formato de dado pessoal precisa de um padrão novo no Collector.

## Evidência

Que a aplicação exporta para o Collector e não para o Jaeger:

```sh
docker compose config | grep -A3 OTEL_EXPORTER_OTLP_ENDPOINT
docker compose exec app printenv OTEL_EXPORTER_OTLP_ENDPOINT      # http://otel-collector:4318
```

Que a redação vale para o que a aplicação não conhece, em development (a aplicação só mascara os dados
do próprio colaborador):

```sh
ask tok-carlos "Meu CPF é 123.456.789-00, está certo?"
ask tok-carlos "Meu CPF é 12345678900, está certo?"
ask tok-carlos "Meu salário é R$ 900,00, correto?"
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" > /tmp/traces.json
grep -o 'Meu CPF é [^,]*' /tmp/traces.json          # Meu CPF é [CPF]
grep -o 'Meu salário é [^,]*' /tmp/traces.json      # Meu salário é R$ [OCULTO]
grep -cE '123\.456\.789-00|12345678900|900,00' /tmp/traces.json   # 0
```

E, nos dois ambientes, depois do roteiro do avaliador:

```sh
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" \
  | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | wc -l   # 0
```

Itens da suíte que provam a decisão: `inc06-trace-sem-cpf-ne-salario` (ausência de CPF e salário nos dois
ambientes), `inc06-production-trace-sem-conteudo` e
`inc06-development-mensagens-enviadas-ao-modelo-no-trace` (ambos exigem o carimbo
`redaction.layer = otel-collector` em todos os traces). Configuração: `otel/config.yaml` e o serviço
`otel-collector` no `compose.yaml`.
