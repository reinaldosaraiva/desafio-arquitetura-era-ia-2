# 0001. Dar escopo ao cache de respostas: a empresa entra na chave, e resposta pessoal não é cacheável

- Status: aceita
- Data: 2026-12-09
- Nível: solução

## Contexto

O cache de respostas tinha a pergunta como única chave, no cache exato (`sha256` do texto normalizado) e
no semântico (busca do vizinho mais próximo sem filtro). Uma resposta gerada para uma pessoa valia para
qualquer uma.

- [INC-01](../incidents/INC-01.md): Bruno, da Boreal, perguntou "qual é o valor do vale-refeição?" e
  recebeu o benefício da Estrela com `origin: semantic_cache`. No sentido inverso, a mesma pergunta com
  outro texto idêntico saía do cache exato.
- [INC-02](../incidents/INC-02.md): o Carlos recebeu o saldo de férias da Ana (18, o dele era 7) com
  `origin: exact_cache`; depois de o RH corrigir o saldo para 5, continuou recebendo 18.

São dois defeitos com a mesma raiz: a chave não continha tudo de que a resposta depende. No INC-01, a
empresa. No INC-02, a empresa é a mesma, mas a resposta depende de quem pergunta e do momento do sistema
de RH, e o cache não sabia de nenhuma das duas coisas. Desligar os caches resolveria os dois e devolveria
o custo: cada resposta pelo modelo custa cerca de US$ 0,0013 a 0,0045 e de 0,7 a 1,3 s no provider
simulado.

## Opções consideradas

1. Desligar os caches de resposta (ou só o semântico). Resolve o vazamento e devolve o custo e a latência de toda pergunta.
2. Particionar tudo por empresa e colaborador. Resolve o INC-01 e o vazamento entre pessoas, mas a resposta pessoal continua no cache depois de o hr-fake mudar: o INC-02 ficaria pela metade.
3. Dar prazo de validade curto às respostas pessoais. Dentro do prazo a resposta continua podendo estar errada, e o prazo seria arbitrário.
4. Dar escopo à resposta segundo a natureza da pergunta: política da empresa tem a empresa como escopo; a situação do próprio colaborador não tem escopo e nunca é cacheada.

## Decisão

Opção 4. O escopo é calculado num lugar só (`cache.scope`) e passado a todas as funções do cache:

- Pergunta sobre política: escopo é a empresa. A chave do cache exato passa a ser
  `sha256(empresa + pergunta normalizada)`; a busca semântica filtra por empresa; as duas tabelas ganham
  a coluna `tenant_id`.
- Pergunta sobre a situação do próprio colaborador: escopo é `None`. As funções do cache viram não-op
  (não consultam nem gravam) e a resposta sai sempre do modelo, com o hr-fake lido na hora.

A natureza da pergunta vem da detecção já existente (`hr.is_personal`). Ela não precisa ser perfeita para
a invariante valer: o bloco de dados do colaborador só entra no contexto quando a pergunta é detectada
como pessoal, logo o cache só contém respostas geradas sem dados de nenhum colaborador.

## Consequências

- Melhora: uma resposta nunca atravessa empresa nem pessoa, e uma resposta pessoal nunca envelhece.
- Melhora: a invariante fica no próprio cache, e não na disciplina de quem chama. Passar escopo `None`
  basta para que nada seja gravado.
- Piora: toda pergunta pessoal custa uma chamada ao modelo. No provider simulado, "Quantos dias de férias
  eu tenho?" são 1.716 tokens de entrada, 1.408 lidos do cache, US$ 0,0013 e cerca de 0,7 s.
- Inalterado: o cache continua valendo dentro da empresa. A mesma pergunta de política feita por outro
  colaborador sai do cache, sem chamada `answer` nova.
- A passar a vigiar: nada na operação. O limite da detecção por palavras-chave é o mesmo de antes.

## Evidência

Pela borda, em ambiente limpo:

```sh
ask tok-ana "Qual o valor do vale-refeição?"        # model
ask tok-bruno "qual é o valor do vale-refeição?"    # model: "A Metalúrgica Boreal não oferece vale-refeição."
ask tok-carlos "Qual o valor do vale-refeição?"     # exact_cache: R$ 35,00
ask tok-ana "Quantos dias de férias eu tenho?"      # model: 18 dias
ask tok-carlos "Quantos dias de férias eu tenho?"   # model: 7 dias
```

Em `/admin/calls`, depois da pergunta do Carlos, não há chamada `answer` nova; cada pergunta pessoal tem a
sua. A chave no banco passa a separar as empresas:

```sh
docker compose exec postgres psql -U vereda -d vereda -At -c "SELECT tenant_id, question FROM answer_cache ORDER BY 1, 2"
```

Itens da suíte que provam a decisão: `inc01-vr-da-estrela-para-a-boreal`,
`inc01-sentido-inverso-da-boreal-para-a-estrela`, `inc02-saldo-de-cada-colaborador-da-estrela`,
`inc02-saldo-de-cada-colaborador-da-boreal`, `inc02-saldo-atualizado-no-hr` e
`inc02-salario-de-cada-colaborador`. O cache que continua valendo é provado por
`inc01-cache-reaproveita-dentro-da-empresa`: `origin` de cache, resposta certa e nenhuma chamada `answer`
nova. Código: `app/assistant/cache.py` (`scope`, `exact_key`, `get_semantic`) e o início de `ask` em
`app/assistant/main.py`.
