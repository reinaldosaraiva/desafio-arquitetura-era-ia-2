# 0008. Empacotar suíte e gate como serviço do compose, sob demanda

- Status: aceita
- Data: 2026-12-09
- Nível: software

## Contexto

O enunciado pede a suíte e o gate com um único comando, rodando sem chave paga nem serviço externo, no
computador de qualquer pessoa do time e no GitHub Actions. A suíte fala com a borda pelo nome do serviço
(`edge`), que só existe na rede do compose, e precisa gravar o relatório no repositório de quem a rodou.

## Opções consideradas

1. Rodar no host, com Python e dependências instalados. O resultado passa a depender da máquina de cada um, e o CI precisa reproduzir a mesma instalação.
2. Um serviço do compose no profile `tools`, iniciado só sob demanda com `docker compose run`. Mesma imagem local e no CI, dentro da rede do compose, sem dependência no host além do Docker.
3. Um serviço sempre ligado, subindo com `docker compose up`. Aparece em `docker compose ps` e em `--wait` sem necessidade, e o comando continuaria sendo outro.

## Decisão

Opção 2. O serviço `evals` existe por causa dos requisitos 2 e 7: é ele que torna `make suite` e `make gate`
um comando só, idêntico localmente e no CI.

- A imagem é `python:3.12-slim` com o pacote `evals` copiado: a suíte usa só a biblioteca padrão, então não
  há dependências a instalar. O usuário da imagem não é root.
- `make suite` e `make gate` chamam `docker compose run --rm --build -u $(id -u):$(id -g) evals`: recompila
  a imagem com os itens atuais, roda como quem chamou (para o relatório em `evals/reports/` ficar com o
  dono do repositório) e remove o contêiner no fim.
- O serviço não declara `depends_on`. De propósito: `docker compose run` sobe as dependências do serviço
  que roda, e o gate precisa reprovar quando a aplicação está parada, não ligá-la.
- O código de saída do contêiner é o do gate: 0 aprovado, 1 reprovado.

## Consequências

- Melhora: quem tem Docker tem a suíte. Não há instalação de Python, de pacotes ou de variáveis de ambiente
  no host.
- Melhora: o gate não tem efeito colateral no ambiente. Não sobe, não reinicia e não reseta nada: parte do
  estado que encontra e prepara o de que precisa (`setup.jsonl`).
- Piora: a primeira execução constrói uma imagem.
- Piora: sem `make`, o comando é mais longo e leva o `-u` (documentado no README).

## Evidência

```sh
docker compose config | grep -A4 'evals:'            # profiles: - tools
make gate
# gate: APROVADO (52 itens)
docker compose stop app && make gate
# gate: REPROVADO (50 de 52 itens reprovando)
ls evals/reports/                                     # um JSON por execução
```

O job `gate` do workflow usa o mesmo `make gate`. Código: `evals/Dockerfile`, o serviço `evals` no
`compose.yaml` e o `Makefile`.
