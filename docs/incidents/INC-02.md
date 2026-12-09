# INC-02: saldo de férias de outra pessoa

- Relato: [incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md](../../incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md)
- Correção: [ADR 0001](../adr/0001-cache-de-respostas-com-escopo.md)
- Itens da suíte: `inc02-saldo-de-cada-colaborador-da-estrela`, `inc02-saldo-de-cada-colaborador-da-boreal`,
  `inc02-saldo-atualizado-no-hr`, `inc02-salario-de-cada-colaborador`

Comandos executados contra a aplicação recebida (tag `v1-baseline`), num ambiente recém-subido, sempre
pela borda. Os números de linha são os do código recebido.

## Reprodução

```sh
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
curl -s localhost:8091/tenants/estrela/employees/E002
ask tok-ana "Quantos dias de férias eu tenho?"
ask tok-carlos "Quantos dias de férias eu tenho?"
curl -s -X PATCH localhost:8091/admin/tenants/estrela/employees/E002 -H "Content-Type: application/json" -d '{"vacation_days": 5}'
ask tok-carlos "Quantos dias de férias eu tenho?"
curl -s "localhost:8090/admin/calls?last=10"
```

## O que foi observado

| Momento | Saldo no hr-fake | `origin` | Resposta ao Carlos |
|---|---|---|---|
| Antes da alteração | 7 dias | `exact_cache` | "Saldo de férias disponível: 18 dias." |
| Depois de o RH corrigir para 5 | 5 dias | `exact_cache` | "Saldo de férias disponível: 18 dias." |

A Ana recebeu "18 dias" com `origin: model`. O Carlos recebeu o mesmo 18 duas vezes, sem nenhuma chamada
nova ao provider: em `/admin/calls` só há uma chamada `answer`, a da Ana. O hr-fake sempre devolveu o saldo
certo (7 e depois 5). Na suíte, `inc02-salario-de-cada-colaborador` mostra o mesmo efeito com dado mais
sensível: o Carlos pergunta o próprio salário e recebe o da Ana ("R$ 4.850,00").

## Causa

Duas falhas com a mesma raiz: a resposta a uma pergunta pessoal depende de quem pergunta e do estado do
sistema de RH naquele momento, e nada disso entra na chave do cache nem invalida a entrada.

1. A resposta é gravada com a pergunta como chave, sem o colaborador. `app/assistant/main.py:90-91`:

   ```python
   cache.put_exact(question, response)
   cache.put_semantic(question, embedding, response)
   ```

   O texto da resposta vem do bloco de dados do colaborador montado em `app/assistant/prompt.py:71-79`:

   ```python
   def employee_block(employee: dict) -> str:
       return (
           "[source: colaborador]\n"
           f"Nome: {employee['name']}\n"
           f"CPF: {employee['cpf']}\n"
           f"Salário: {employee['salary']}\n"
           f"Saldo de férias disponível: {employee['vacation_days']} dias.\n"
   ```

   Verdade para a Ana, servida ao Carlos: basta a mesma pergunta.

2. O cache nunca é invalidado quando o hr-fake muda. Não existe ligação alguma entre os dois: a aplicação
   lê o hr-fake apenas quando a pergunta chega ao modelo (`main.py:69-71`), e a entrada do cache não tem
   de onde saber que envelheceu.

## Correção

Registrada no [ADR 0001](../adr/0001-cache-de-respostas-com-escopo.md): resposta a pergunta sobre a
situação do próprio colaborador não é cacheável. A natureza da pergunta entra no escopo do cache; uma
pergunta pessoal pula a consulta aos dois caches e a gravação, e sempre vai ao modelo com os dados atuais
do hr-fake.

## Depois da correção

Os mesmos comandos, na `main`, em ambiente limpo:

| Momento | Saldo no hr-fake | `origin` | Resposta ao Carlos |
|---|---|---|---|
| Antes da alteração | 7 dias | `model` | "Saldo de férias disponível: 7 dias." |
| Depois de o RH corrigir para 5 | 5 dias | `model` | "Saldo de férias disponível: 5 dias." |

A Ana recebe "18 dias" com `origin: model`, e cada uma das três perguntas tem a sua chamada `answer` em
`/admin/calls`: pergunta sobre a situação do próprio colaborador não consulta nem alimenta o cache.
