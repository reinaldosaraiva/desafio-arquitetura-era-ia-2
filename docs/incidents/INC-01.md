# INC-01: colaborador da Boreal recebeu o benefício de outra empresa

- Relato: [incidents/INC-01-beneficio-de-outra-empresa.md](../../incidents/INC-01-beneficio-de-outra-empresa.md)
- Correção: [ADR 0001](../adr/0001-cache-de-respostas-com-escopo.md)
- Itens da suíte: `inc01-vr-da-estrela-para-a-boreal`, `inc01-sentido-inverso-da-boreal-para-a-estrela`,
  `inc01-cache-reaproveita-dentro-da-empresa`

Todos os comandos abaixo foram executados contra a aplicação recebida (tag `v1-baseline`), num ambiente
recém-subido (`docker compose down -v && docker compose up -d --build --wait`), sempre pela borda. Os
números de linha são os do código recebido.

## Reprodução

```sh
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-ana "Qual o valor do vale-refeição?"
ask tok-bruno "qual é o valor do vale-refeição?"
ask tok-carlos "Qual o valor do vale-refeição?"
curl -s "localhost:8090/admin/calls?last=10"
```

## O que foi observado

| Chamada | `origin` | Resposta |
|---|---|---|
| Ana (Estrela) | `model` | "O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado." |
| Bruno (Boreal) | `semantic_cache` | a mesma frase, citando `vale-refeicao` |
| Carlos (Estrela) | `exact_cache` | a mesma frase, citando `vale-refeicao` |

Bruno recebeu o benefício de outra empresa com `origin: semantic_cache`: a resposta não passou pela busca
de documentos (que filtra por empresa, como o suporte verificou), saiu do cache. Em `/admin/calls` há uma
única chamada `answer`, a da pergunta da Ana; as de Bruno e de Carlos não chegaram ao provider. No banco:

```
exact   | Qual o valor do vale-refeição?   | O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.
semantic| Qual o valor do vale-refeição?   | O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.
```

A mesma tabela serve as duas empresas. Na suíte, o item `inc01-sentido-inverso-da-boreal-para-a-estrela`
mostra o caminho inverso: Carlos pergunta exatamente o que a Daniela já tinha perguntado e recebe
"O vale-alimentação da Metalúrgica Boreal é de R$ 900,00 por mês" com `origin: exact_cache`.

## Causa

A chave do cache de respostas é só a pergunta. A empresa de quem perguntou não entra na chave, nem no
cache exato nem no semântico.

`app/assistant/cache.py:11-23`:

```python
def exact_key(question: str) -> str:
    return hashlib.sha256(normalize(question).encode()).hexdigest()

def get_exact(question: str) -> dict | None:
    with db.connect() as conn:
        row = conn.execute("SELECT response FROM answer_cache WHERE cache_key = %s",
                           (exact_key(question),)).fetchone()
    return row[0] if row else None
```

`app/assistant/cache.py:35-41` (busca semântica sem filtro de empresa):

```python
        row = conn.execute(
            "SELECT response, 1 - (embedding <=> %s::vector) AS similarity FROM semantic_cache "
            "ORDER BY embedding <=> %s::vector LIMIT 1",
            (db.vector_literal(embedding), db.vector_literal(embedding)),
        ).fetchone()
```

E `app/assistant/main.py:58-67` consulta os dois caches antes de qualquer outra etapa, recebendo apenas a
pergunta. O relato e o suporte já tinham razão: a busca está certa; a resposta veio do cache. O que a
resposta depende (a empresa, além da pergunta) não está na chave.

## Correção

Registrada no [ADR 0001](../adr/0001-cache-de-respostas-com-escopo.md): o escopo da resposta (a empresa)
entra na chave do cache exato, do cache semântico e do registro; respostas de empresas diferentes nunca se
encontram. O cache continua valendo dentro da empresa, como prova o item
`inc01-cache-reaproveita-dentro-da-empresa`.

## Depois da correção

Os mesmos comandos, na `main`, em ambiente limpo:

| Chamada | `origin` | Resposta |
|---|---|---|
| Ana (Estrela) | `model` | "O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado." |
| Bruno (Boreal) | `model` | "A Metalúrgica Boreal não oferece vale-refeição.", citando `vale-alimentacao` |
| Carlos (Estrela) | `exact_cache` | a resposta da Ana, com "R$ 35,00" |

Em `/admin/calls`, a chamada `answer` mais recente é a da pergunta do Bruno e nenhuma vem depois da do
Carlos: o cache continua valendo dentro da empresa e não cruza mais empresas.
