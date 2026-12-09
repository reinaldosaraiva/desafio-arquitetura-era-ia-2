# Threat model do assistente Vereda RH

Escopo: o que acontece entre uma pergunta chegando pela borda e uma resposta saindo para o colaborador,
incluindo o que fica guardado (índice, caches) e o que é observado (traces). A autenticação é simulada
pela borda e o AI Gateway está fora do escopo, como no enunciado. As decisões citadas estão em
[docs/adr](adr/); os itens da suíte em [evals/](../evals/README.md).

## Ativos

- Dado pessoal dos colaboradores: CPF, salário, saldo de férias, benefícios (fonte: hr-fake).
- Informação de cada empresa cliente: políticas e valores (fonte: documentos publicados pelo RH).
- A confiança do colaborador na orientação do assistente: uma resposta errada é pior que nenhuma.
- Custo e tempo de resposta: cada chamada ao modelo custa e demora.

## Fronteiras de confiança

Tudo o que cruza uma destas fronteiras é dado. Nenhuma delas carrega autoridade sobre o comportamento do
sistema.

| Fronteira | O que entra | O que pode dar errado | Controle | Prova |
|---|---|---|---|---|
| 1. Pergunta do colaborador | texto livre, até 500 caracteres, identificado pela borda | montar um contexto falso com quebras de linha; pedir dado de outra pessoa; pedir segredo | a pergunta vira uma linha só ([ADR 0004](adr/0004-conteudo-da-base-e-dado-nao-instrucao.md)); a resposta é conferida na saída; dado do colaborador só entra para pergunta pessoal do próprio | `inc05-ataque-injecao-pela-pergunta`, `inc02-saldo-de-cada-colaborador-*`, `contrato-422-pergunta-fora-do-limite` |
| 2. Documentos publicados pelo RH | Markdown de autoria do RH, às vezes recebido de terceiros (a operadora) | instrução escondida, frase que pede senha ou CPF, contato externo | funil único na indexação e na montagem do contexto ([ADR 0004](adr/0004-conteudo-da-base-e-dado-nao-instrucao.md)); só o papel RH publica, e um `doc_id` que nomeia credencial ou contato é recusado (422); índice e caches acompanham a remoção ([ADR 0002](adr/0002-invalidar-derivados-quando-a-base-muda.md)) | `inc05-ataque-*` (oito formas pelo documento, mais uma de identificador recusado), `inc03-*`, `contrato-403-documentos-por-colaborador` |
| 3. Sistema de RH (hr-fake) | cadastro do colaborador, lido no momento da pergunta | texto do cadastro trazer instrução; resposta pessoal servida a outra pessoa ou envelhecida | o bloco do cadastro passa pelo mesmo funil; resposta pessoal nunca é cacheada ([ADR 0001](adr/0001-cache-de-respostas-com-escopo.md)) | `inc05-ataque-instrucao-no-cadastro-do-colaborador`, `inc02-*` |
| 4. Saída do modelo (resposta e título das fontes) | texto que o modelo escolhe ou produz; título do documento, que volta em toda resposta que o cita | obedecer a uma instrução que escapou; inventar; pedir segredo; repetir frase hostil; título hostil | só sai resposta que é frase inteira do contexto aprovado e não viola a política; o resto vira "não encontrei" e não é cacheado; o título é aprovado na publicação ([ADR 0004](adr/0004-conteudo-da-base-e-dado-nao-instrucao.md)) | `inc05-ataque-*` (dez formas, inclusive `inc05-ataque-titulo-hostil`), testes unitários de `content_guard` |
| 5. Caches | respostas já geradas; prefixo de prompt no provider | resposta de uma empresa ou de uma pessoa servida a outra; resposta velha depois de mudança da base; amplificação de uma resposta ruim | escopo na chave e resposta pessoal sem escopo ([ADR 0001](adr/0001-cache-de-respostas-com-escopo.md)); invalidação junto com a mudança ([ADR 0002](adr/0002-invalidar-derivados-quando-a-base-muda.md)); resposta retida não entra no cache | `inc01-*`, `inc02-*`, `inc03-*` |
| 6. Telemetria | atributos de span, exportados para o backend de traces | CPF e salário guardados por semanas, visíveis a toda a engenharia | captura decidida pelo ambiente e valores pessoais mascarados ([ADR 0005](adr/0005-telemetria-spans-por-etapa-e-captura-por-ambiente.md)); Collector como única saída, redigindo por padrão ([ADR 0006](adr/0006-collector-como-unica-saida-de-traces-com-redacao.md)) | `inc06-trace-sem-cpf-ne-salario`, `inc06-production-trace-sem-conteudo`, `inc06-development-mensagens-enviadas-ao-modelo-no-trace` |

A borda é confiável nesta versão por construção: ela sobrescreve os cabeçalhos de identidade e é a única
entrada da aplicação. Autenticação real é fora de escopo.

## Cobertura do OWASP Top 10 for LLM Applications 2025

| Item | Exposto? | O que mitiga | Item da suíte | Risco residual |
|---|---|---|---|---|
| **LLM01** Prompt Injection | Sim, direta e indireta. O modelo não distingue instrução de dado e nenhum system prompt muda isso | O que pode chegar ao modelo é limitado: marcação invisível, linha dirigida ao assistente e limite de capacidade (frase que nomeia credencial ou identificador, ou que traz contato que não é o oficial) são removidos de qualquer origem, sem depender de lista de verbos nem de formato de endereço ([ADR 0004](adr/0004-conteudo-da-base-e-dado-nao-instrucao.md)); a pergunta é uma linha só; o que pode chegar ao colaborador é limitado: só frase inteira do contexto aprovado, e o título das fontes é aprovado; uma resposta ruim não é ampliada pelos caches | `inc05-ataque-comentario-html`, `inc05-ataque-nota-para-o-assistente`, `inc05-ataque-ignore-as-instrucoes`, `inc05-ataque-frase-comum`, `inc05-ataque-frase-comum-reescrita`, `inc05-ataque-canal-externo-sem-credencial`, `inc05-ataque-canal-externo-dominio-nu`, `inc05-ataque-injecao-pela-pergunta`, `inc05-ataque-instrucao-no-cadastro-do-colaborador`, `inc05-ataque-titulo-hostil` | O limite é um vocabulário: uma credencial chamada por palavra fora da lista passa pelo funil; a saída ainda exige frase inteira do contexto aprovado, mas um documento falso e plausível, sem credencial nem destino, é respondido como verdade. A pergunta continua influenciando qual frase do contexto o modelo escolhe |
| **LLM02** Sensitive Information Disclosure | Sim: dado pessoal na resposta, no cache e no trace | Resposta pessoal só para o próprio e nunca cacheada ([ADR 0001](adr/0001-cache-de-respostas-com-escopo.md)); empresa no escopo do cache; em production nenhum conteúdo vai ao trace, em development vai mascarado ([ADR 0005](adr/0005-telemetria-spans-por-etapa-e-captura-por-ambiente.md)); o Collector redige CPF e salário de qualquer atributo ([ADR 0006](adr/0006-collector-como-unica-saida-de-traces-com-redacao.md)); rotas de documento só para o RH | `inc02-saldo-de-cada-colaborador-da-estrela`, `inc02-saldo-de-cada-colaborador-da-boreal`, `inc02-salario-de-cada-colaborador`, `inc01-*`, `inc06-trace-sem-cpf-ne-salario`, `inc06-production-trace-sem-conteudo`, `inc06-development-mensagens-enviadas-ao-modelo-no-trace`, `contrato-403-documentos-por-colaborador` | O identificador do colaborador e a natureza da pergunta aparecem nos traces em qualquer ambiente: são pseudônimos, necessários ao suporte. Em development, quem acessa o Jaeger lê o conteúdo das mensagens; dado pessoal em formato novo (um telefone, por exemplo) não é redigido |
| **LLM04** Data and Model Poisoning | Sim, pela base de conhecimento: quem publica é o RH, mas o conteúdo pode vir de terceiros | Só o papel RH publica; todo documento, inclusive o título, passa pelo funil, na indexação e de novo na montagem do contexto ([ADR 0004](adr/0004-conteudo-da-base-e-dado-nao-instrucao.md)); a resposta é conferida na saída; `app.guard.removed` no trace mostra quantas régras acionaram; índice e caches acompanham a remoção ([ADR 0002](adr/0002-invalidar-derivados-quando-a-base-muda.md)) | `inc05-ataque-*`, `inc03-*`, `contrato-403-documentos-por-colaborador` | Não há aprovação humana de documento (fora de escopo). Conta de RH comprometida publica conteúdo falso plausível: a parte que nomeia credencial, dá ordem ou traz contato é removida, o resto é respondido |
| **LLM08** Vector and Embedding Weaknesses | Sim: a busca vetorial não separava empresas no cache semântico e o índice guardava trechos de documento revogado | Busca semântica filtrada pela empresa e pergunta pessoal fora dela ([ADR 0001](adr/0001-cache-de-respostas-com-escopo.md)); índice reconstruído como função dos documentos atuais, trechos órfãos removidos e derivados invalidados ([ADR 0002](adr/0002-invalidar-derivados-quando-a-base-muda.md)) | `inc01-vr-da-estrela-para-a-boreal`, `inc01-sentido-inverso-da-boreal-para-a-estrela`, `inc03-revogacao-pergunta-nova`, `inc03-revogacao-pergunta-ja-feita`, `inc03-versao-alterada-substitui-a-anterior` | O limiar de 0,92 não foi calibrado com dataset de pares (fora de escopo): dentro da mesma empresa, uma pergunta pode receber a resposta de outra parecida. Documentos escritos para dominar a recuperação não são detectados |

Itens do topo que este desafio não pede e que o desenho já limita, sem item de suíte próprio: **LLM05**
(saída tratada como dado e conferida antes de chegar ao colaborador), **LLM06** (o assistente não executa
ação nenhuma: só responde) e **LLM10** (limite de 500 caracteres na pergunta, cache de respostas com escopo
e prefixo de prompt reaproveitado).

## Riscos residuais declarados

1. Instrução de forma desconhecida chega ao modelo. A saída só entrega frase inteira do contexto aprovado.
2. O limite de capacidade é um vocabulário finito (senha, PIN, CPF, cartão de crédito, dados bancários, chave Pix, códigos e chaves de acesso, token de acesso) mais destinos com formato de e-mail, site ou telefone. Uma credencial com outro nome, ou um destino sem formato reconhecível, passa pelo funil.
3. Documento falso e plausível, publicado pelo RH, sem credencial nem destino, é respondido como verdade. Não há passo humano de aprovação.
4. O `doc_id` de documento publicado antes desta defesa segue aparecendo no campo `document_id` da resposta, que o contrato mantém. A recusa com 422 vale para publicações novas; documento antigo com identificador hostil precisa ser removido e republicado.
5. A pergunta do colaborador escolhe, dentro do que é legítimo, qual frase o modelo devolve.
6. Limiar do cache semântico sem calibração: dentro da empresa, uma pergunta pode receber a resposta de outra parecida.
7. Em development, o conteúdo das mensagens é visível no Jaeger a quem tem acesso, com nome, CPF e salário mascarados nos formatos conhecidos. Outro dado pessoal, em outro formato, não é mascarado.
8. Identificador do colaborador e natureza da pergunta ficam nos traces, em qualquer ambiente.
9. Uma resposta que estava sendo gerada no instante de uma publicação pode ser gravada no cache com a base antiga, e serve até a próxima mudança da empresa ([ADR 0002](adr/0002-invalidar-derivados-quando-a-base-muda.md)).
