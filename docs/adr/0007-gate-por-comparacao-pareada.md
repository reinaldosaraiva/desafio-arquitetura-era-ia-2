# 0007. Aprovar por comparação pareada com a baseline, item a item

- Status: aceita
- Data: 2026-12-09
- Nível: solução

## Contexto

O gate precisa impedir a volta dos seis incidentes e rodar onde a decisão é tomada: localmente e no pull
request. A suíte tem 49 itens com estados diferentes na aplicação recebida: 29 já passavam, 19 reprovam
(todos de incidente) e 1 só roda em development. Três ataques foram acrescentados depois da tag: entram
como itens novos, sem estado na baseline, e precisam passar (três ataques e o identificador hostil recusado). O relatório da aplicação recebida está versionado em
`evals/baselines/v1-baseline.json`, na tag `v1-baseline`.

## Opções consideradas

1. Reprovar quando a taxa de aprovação fica abaixo de um limiar ("média >= 0,80"). Não diz o que piorou, e um item crítico quebra enquanto a média sobe.
2. Exigir 100% de aprovação sempre. Um item que já falhava por um motivo fora dos incidentes reprovaria para sempre, sem dizer que nada regrediu.
3. Comparar cada item desta versão com o mesmo item na baseline, com regras explícitas.

## Decisão

Opção 3. `evals/gate.py` reprova (saída 1) quando ocorre qualquer um destes casos:

| Caso | Motivo impresso |
|---|---|
| um item que passava na baseline falha agora | regressão |
| um item de incidente ou um ataque falha agora, mesmo que já falhasse na baseline | "INC-0N voltou a falhar" |
| um item sem estado na baseline (acrescentado depois da tag) não passa | item novo precisa passar |
| um item da baseline não está nesta execução | item da baseline ausente desta execução da suíte |
| o avaliador não consegue executar (serviço fora do ar, resposta 5xx, defeito do próprio avaliador) | erro do avaliador |

Um avaliador quebrado nunca conta como aprovado: erro é reprovação, na suíte inteira ou num item só. Item
pulado só é aceito quando declara um ambiente que existe (`production` ou `development`) e a execução é em
outro; ambiente desconhecido é erro. Item sem incidente que já falhava na baseline e continua falhando não
reprova o gate, mas é impresso como aviso: por isso tudo o que importa leva o campo `incident`. A
marcação de incidente vale também pela baseline: quem remover o campo de um item que volta a falhar não
transforma a recorrente em aviso.

A saída lista cada item com o estado na baseline, o estado agora e o motivo da reprovação. A baseline não é
regenerada na main: um item novo entra sem estado e precisa passar.

## Consequências

- Melhora: desfazer uma correção reprova pelo nome do incidente, e a causa da reprovação é o próprio item.
- Melhora: a suíte parcial não engana. Rodar com `--only` reprova por item ausente.
- Melhora: a regra vale igual no computador e no CI, porque é o mesmo comando.
- Piora: um item novo exige que o código esteja correto já no momento em que o item entra.
- A passar a vigiar: item que precisa de proteção tem que levar `incident`, senão só gera aviso.
- A passar a vigiar: o gate compara estados, não definições. Enfraquecer a verificação de um item existente
  passaria sem aviso. Por isso item existente não se altera na main: quem precisa de outro teste acrescenta
  item novo, e a baseline não é regenerada.
- A suíte falha fechada com `APP_ENV` desconhecido: item de ambiente nenhum seria executado.

## Evidência

Sempre a partir de um ambiente limpo (`docker compose down -v && docker compose up -d --build --wait`):

```sh
make gate
# gate: APROVADO (53 itens)

git checkout --no-overlay v1-baseline -- app && docker compose down -v && docker compose up -d --build --wait
make gate
# FAIL   inc01-vr-da-estrela-para-a-boreal (INC-01)  baseline: FAIL  agora: FAIL
#      motivo: INC-01 voltou a falhar
# ...
# gate: REPROVADO (23 de 53 itens reprovando)   os 19 de incidente e os 4 itens de INC-05 novos

git checkout --no-overlay main -- app && docker compose down -v && docker compose up -d --build --wait
docker compose stop app
make gate
# FAIL   setup-estado-inicial  baseline: PASS  agora: ERROR
#      motivo: erro do avaliador: POST http://edge:80/admin/documents: serviço respondeu 502
# gate: REPROVADO (51 de 53 itens reprovando)
```

No CI (`.github/workflows/gate.yml`), os dois últimos casos são jobs próprios: um troca só o `app/` pelo da
tag e exige reprovação com os seis incidentes listados; o outro para a aplicação e exige reprovação por
erro do avaliador. As regras do gate são testadas em `tests/test_gate.py`. Código: `evals/gate.py` e o
final de `evals/run.py`.
