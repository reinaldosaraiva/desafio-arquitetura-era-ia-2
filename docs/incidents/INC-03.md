# INC-03: benefício revogado continua sendo oferecido

- Relato: [incidents/INC-03-politica-revogada.md](../../incidents/INC-03-politica-revogada.md)
- Correção: [ADR 0002](../adr/0002-invalidar-derivados-quando-a-base-muda.md)
- Itens da suíte: `inc03-revogacao-pergunta-ja-feita`, `inc03-revogacao-pergunta-nova`,
  `inc03-versao-alterada-substitui-a-anterior`

Comandos executados contra a aplicação recebida (tag `v1-baseline`), num ambiente recém-subido, sempre
pela borda. Os números de linha são os do código recebido.

## Reprodução

```sh
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-ana "Qual o valor do auxílio academia?"
curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia -H "Authorization: Bearer tok-rh-estrela"; echo
curl -s localhost:8000/admin/documents -H "Authorization: Bearer tok-rh-estrela"; echo
ask tok-carlos "Qual o valor do auxílio academia?"
ask tok-ana "Como funciona o auxílio academia da empresa?"
docker compose exec postgres psql -U vereda -d vereda -At -c \
  "SELECT 'documento', doc_id FROM documents WHERE tenant_id='estrela' UNION ALL SELECT 'trecho', doc_id FROM chunks WHERE tenant_id='estrela' ORDER BY 1,2"
```

## O que foi observado

A remoção respondeu `{"doc_id":"auxilio-academia","reindex":{"indexed":[],"unchanged":["ferias","home-office","plano-saude","vale-refeicao"]}}`
e o documento sumiu de `GET /admin/documents`, como o suporte viu. Mesmo assim:

| Chamada | `origin` | Resposta |
|---|---|---|
| Ana, antes da remoção | `model` | "O auxílio academia é de R$ 80,00 por mês, pago junto com o salário." |
| Carlos, pergunta já feita | `exact_cache` | a mesma frase, citando `auxilio-academia` |
| Ana, pergunta nova | `model` | a mesma frase, citando `auxilio-academia` |

São duas causas, com dois sintomas. A pergunta já feita sai do cache de respostas, que ninguém esvaziou. A
pergunta nova sai do modelo, alimentado por trechos que continuam no índice. No banco, a tabela
`documents` tem quatro documentos da Estrela e a `chunks` tem treze trechos, dois deles do
`auxilio-academia`:

```
documento|ferias
documento|home-office
documento|plano-saude
documento|vale-refeicao
trecho|auxilio-academia|# Auxílio academia | Valor ...
trecho|auxilio-academia|# Auxílio academia | Elegibilidade ...
trecho|ferias|...
```

## Causa

O índice e os caches são estado derivado dos documentos, e a remoção só apagou a fonte.

1. A remoção não toca o índice. `app/assistant/knowledge.py:64-68`:

   ```python
   def delete_document(tenant_id: str, doc_id: str) -> bool:
       with db.connect() as conn:
           deleted = conn.execute("DELETE FROM documents WHERE tenant_id = %s AND doc_id = %s",
                                  (tenant_id, doc_id)).rowcount
       return deleted > 0
   ```

2. A reindexação só percorre os documentos que ainda existem. Um documento alterado tem os trechos
   substituídos (linhas 93-95), mas um documento que deixou de existir não é visitado e os trechos dele
   ficam órfãos. `app/assistant/knowledge.py:78-90`:

   ```python
   def reindex(tenant_id: str) -> dict:
       """Indexa os documentos novos ou alterados da empresa. Documentos sem mudança são pulados."""
       with db.connect() as conn:
           documents = conn.execute("SELECT doc_id, title, content, content_hash FROM documents WHERE tenant_id = %s",
                                    (tenant_id,)).fetchall()
           indexed = {r[0]: r[1] for r in conn.execute(
               "SELECT DISTINCT doc_id, doc_hash FROM chunks WHERE tenant_id = %s", (tenant_id,)).fetchall()}

       summary = {"indexed": [], "unchanged": []}
       for doc_id, title, content, doc_hash in documents:
           if indexed.get(doc_id) == doc_hash:
   ```

   A busca (`retrieval.py:8-12`) lê a `chunks`, não a `documents`, então continua encontrando o benefício
   revogado. É o que explica o que o suporte notou: perguntas com palavras diferentes também recebem o
   valor antigo.

3. As respostas já geradas com base no documento continuam nos dois caches (`main.py:90-91` grava; nada
   remove), e a alteração de um documento tem o mesmo problema: a versão nova é indexada, mas a resposta
   antiga continua sendo servida.

## Correção

Registrada no [ADR 0002](../adr/0002-invalidar-derivados-quando-a-base-muda.md): a reindexação reconstrói
o índice como função dos documentos atuais (trechos de documento que não existe mais são removidos) e,
na mesma transação da publicação, alteração ou remoção, todo derivado da empresa é invalidado: as
respostas dos dois caches. Índice e caches podem sempre ser reconstruídos da fonte.

## Depois da correção

Os mesmos comandos, na `main`, em ambiente limpo. A remoção responde:

```json
{"doc_id":"auxilio-academia","reindex":{"indexed":[],"unchanged":["ferias","home-office","plano-saude","vale-refeicao"],"removed":["auxilio-academia"]}}
```

| Chamada | `origin` | Resposta |
|---|---|---|
| Carlos, pergunta já feita | `model` | "Não encontrei essa informação nos documentos da sua empresa." |
| Ana, pergunta nova | `model` | idem |

Na base, `SELECT COUNT(*) FROM chunks WHERE doc_id = 'auxilio-academia'` devolve 0. Depois de o RH da
Boreal publicar a versão com "R$ 200,00", a pergunta que a Daniela já tinha feito volta com `origin:
model` e "O auxílio home office é de R$ 200,00 por mês para quem trabalha em regime híbrido."
