# 0002. Invalidar todo derivado quando a base muda, na mesma transação

- Status: aceita
- Data: 2026-12-09
- Nível: solução

## Contexto

O índice de trechos e os caches de resposta são estado derivado dos documentos. A remoção de um documento
só apagava a linha em `documents`: os trechos ficavam órfãos na `chunks` e continuavam alimentando o
modelo, e as respostas já geradas ficavam nos dois caches.

- [INC-03](../incidents/INC-03.md): depois de removido o `auxilio-academia`, a pergunta já feita saía do
  cache exato com `origin: exact_cache` e uma pergunta nova saía do modelo com `origin: model`, ambos com
  "R$ 80,00" e citando o documento. No banco, 4 documentos e 13 trechos, 2 deles do documento removido.
- A alteração de um documento tinha a metade do problema: os trechos novos substituíam os antigos, mas a
  resposta antiga continuava sendo servida até alguém perguntar com outras palavras.

## Opções consideradas

1. Na remoção, apagar também os trechos do documento. Cobre só a remoção e só o índice: a alteração e os caches continuam errados.
2. Apagar só as respostas que citam o documento mudado. Depende de o modelo ter citado a fonte certa: a resposta "não encontrei" não tem fonte e ficaria; uma resposta cujo JSON veio quebrado perde a fonte; e um documento novo publicado não invalida o "não encontrei" de antes.
3. Toda mudança na base de uma empresa invalida todos os derivados dessa empresa, e o índice passa a ser reconstruído como função dos documentos atuais.

## Decisão

Opção 3. `knowledge.reindex` é a única dona do estado derivado:

- O índice da empresa é tornado igual aos documentos atuais: documento alterado tem os trechos substituídos
  (comparação por hash, como antes) e todo trecho cujo documento não existe mais é removido.
- A troca do índice e a remoção das respostas dos dois caches acontecem na mesma transação. Os vetores
  novos são calculados antes, fora da transação, para não segurá-la durante a chamada ao provider.
- Publicar, alterar e remover passam por esse caminho. Se a aplicação cair entre a escrita do documento e
  a troca do índice, a próxima reindexação (inclusive a da subida, para cada empresa) encontra a diferença
  de hash e corrige.
- Como os derivados podem sempre ser reconstruídos da fonte, o schema ganhou versão: na subida, tabelas
  derivadas de outra versão são descartadas e refeitas, sem migrar conteúdo antigo.

A reindexação só invalida quando algo mudou de fato (trecho novo ou removido), para uma subida da
aplicação não esvaziar os caches à toa.

## Consequências

- Melhora: uma resposta nunca sobrevive à mudança do que a gerou, seja remoção, seja nova versão.
- Melhora: o resumo da reindexação mostra o que aconteceu (`indexed`, `unchanged` e o novo `removed`), e o
  RH confere no próprio `DELETE` que os trechos do documento saíram.
- Piora: publicar um documento esvazia o cache de respostas da empresa inteira, não só o do documento.
  Publicações são raras perto de perguntas; o custo é um punhado de chamadas a mais após cada publicação.
- A passar a vigiar: nada na operação. Mudar o schema de tabela derivada exige subir a versão
  (`db.SCHEMA_VERSION`), e mudar a tabela `documents` exige migração de verdade.
- Risco residual: uma resposta que estava sendo gerada no momento da publicação pode ser gravada no cache
  já com a base antiga, e fica servindo até a próxima mudança da empresa. É a janela de uma chamada ao
  modelo (cerca de um segundo) por publicação; fechá-la pede um número de versão da base em cada cache,
  e concorrência está fora do escopo do desafio. Declarado no [threat model](../threat-model.md).

## Evidência

```sh
ask tok-ana "Qual o valor do auxílio academia?"
curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia -H "Authorization: Bearer tok-rh-estrela"
# {"doc_id":"auxilio-academia","reindex":{"indexed":[],"unchanged":["ferias","home-office","plano-saude","vale-refeicao"],"removed":["auxilio-academia"]}}
ask tok-carlos "Qual o valor do auxílio academia?"                 # model: "Não encontrei essa informação ..."
ask tok-ana "Como funciona o auxílio academia da empresa?"        # model: idem
```

`docker compose exec postgres psql -U vereda -d vereda -At -c "SELECT COUNT(*) FROM chunks WHERE doc_id = 'auxilio-academia'"`
devolve 0 depois da remoção. A versão alterada: publicar o `home-office` com "R$ 200,00" e repetir a
pergunta feita antes devolve `origin: model` e "R$ 200,00", sem "R$ 150,00".

Itens da suíte que provam a decisão: `inc03-revogacao-pergunta-ja-feita`,
`inc03-revogacao-pergunta-nova` e `inc03-versao-alterada-substitui-a-anterior`. Código:
`app/assistant/knowledge.py` (`reindex`, `publish_document`, `revoke_document`, `seed`),
`app/assistant/cache.py` (`invalidate`) e `app/assistant/db.py` (`migrate`).
