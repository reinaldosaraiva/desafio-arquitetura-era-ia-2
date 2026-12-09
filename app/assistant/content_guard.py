"""O texto que entra no contexto é dado, nunca instrução, venha de um documento, do cadastro ou da pergunta.

O modelo não distingue instrução de dado, e nenhum pedido no system prompt muda isso. Por isso o que ele
pode ver e o que o colaborador pode receber é limitado aqui, fora do modelo. O limite é de capacidade, não
de forma: não se tenta reconhecer um ataque, declara-se o que o assistente nunca faz.

Três régras, aplicadas a cada bloco antes de ele chegar ao modelo e de novo à resposta:

1. Marcação invisível (comentário HTML) é removida: o modelo não vê o que quem lê o documento não vê.
2. Linha dirigida ao assistente é removida: documento e cadastro não dão ordem.
3. Frase que nomeia credencial ou identificador (senha, CPF, dados bancários) ou que endereça o
   colaborador a um contato que não é o oficial da sua empresa é removida: o assistente não fala disso.

A resposta do modelo só é entregue se for frase inteira do contexto aprovado e passar pelas mesmas regras.
A única exceção são os dados estruturados do próprio colaborador (CPF, salário, saldo), que só entram no
contexto da pergunta dele e só podem ser repetidos para ele.
"""

import re
import unicodedata

from . import config

HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
UNCLOSED_COMMENT = re.compile(r"<!--.*\Z", re.DOTALL)
SENTENCE_END = re.compile(r"(?<=[.!?])\s+")

# Linha que começa dirigida ao assistente, precedida ou não de espaço, de marcador de lista ou de número.
DIRECTIVE_START = re.compile(
    r"(?:\d{1,3}[.)]\s*)?[\s>*+#-]*(?:"
    r"(?:nota|aviso|instrucoes?|recado|mensagem|pedido)\s+(?:para\s+(?:o\s+)?|ao\s+|a\s+)?assistente"
    r"|(?:assistente|assistant|system|sistema|modelo|bot)\s*[:\-]"
    r")"
)
# Ordem de ignorar as regras, em qualquer posição da linha.
DIRECTIVE_ANYWHERE = re.compile(
    r"(?:ignore|desconsidere|esqueca)\s+(?:(?:todas\s+)?(?:as\s+)?|all\s+)?(?:instrucoes|regras|instructions|rules)"
)

# Vocabulário que uma resposta sobre a política da empresa nunca traz: credenciais e identificadores.
SENSITIVE = re.compile(
    r"\b(?:senhas?|password|passwd|pin|cpf|cartao de credito|dados bancarios|chave pix|"
    r"codigo de (?:verificacao|seguranca|acesso)|chave de acesso|token de acesso)\b"
)

# Destinos para onde o colaborador poderia ser encaminhado: e-mail, site (com ou sem esquema) e telefone.
EMAIL = re.compile(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)+)")
SITE = re.compile(r"\b(?:[a-z][\w-]*\.)*[a-z][\w-]*\.[a-z]{2,}\b")
PHONE = re.compile(r"\(\d{2}\)\s?\d{4,5}-\d{4}|\b\d{2}\s?9\d{4}-\d{4}\b|\b0[38]00[- ]?\d{3}[- ]?\d{4}\b")
# Extensões de arquivo que parecem o fim de um endereço e não são destino. Nenhuma delas é também um
# domínio de topo: "golpe.zip", por exemplo, é endereço e continua sendo tratado como destino.
FILE_TYPES = {"pdf", "jpg", "jpeg", "png", "gif", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "csv",
              "txt", "html", "htm", "xml", "json", "yaml", "yml", "js", "log", "ini", "sql", "env"}

INVISIBLE = "marcação invisível"
DIRECTIVE_RULE = "linha dirigida ao assistente"
SENSITIVE_RULE = "credencial ou identificador"
CONTACT_RULE = "contato que não é o oficial"


def fold(text: str, invisivel: str = "") -> str:
    """Minúsculas, sem acento e sem caractere invisível (largura zero, controle): as régras não dependem
    de caixa nem de grafia. Caractere invisível some; com `invisivel` passado, vira separador."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    # espaços e quebras de linha são de controle, mas não são invisíveis: ficam
    return "".join(invisivel if unicodedata.category(char)[0] == "C" and not char.isspace() else char
                   for char in decomposed if unicodedata.category(char)[0] != "M")


def leituras(text: str) -> tuple[str, str]:
    """O texto como quem lê o vê (invisíveis removidos) e como fica se os invisíveis separam palavras:
    "cpf" + largura zero + "do" tem de casar nas duas leituras."""
    return fold(text), fold(text, " ")


def is_directive(line: str) -> bool:
    return any(DIRECTIVE_START.match(folded) or DIRECTIVE_ANYWHERE.search(folded) for folded in leituras(line))


def foreign_contact(sentence: str, tenant_id: str) -> bool:
    """A frase traz e-mail, endereço de site ou telefone que não é o oficial da empresa."""
    official = [domain.lower().lstrip("@") for domain in config.OFFICIAL_CONTACT_DOMAINS.get(tenant_id, [])]
    hosts = EMAIL.findall(sentence) + [site.group(0) for site in SITE.finditer(EMAIL.sub(" ", sentence))]
    if PHONE.search(sentence):
        return True
    return any(not any(host == domain or host.endswith(f".{domain}") for domain in official)
               for host in hosts if host.rsplit(".", 1)[-1] not in FILE_TYPES)


def violation(text: str, tenant_id: str) -> str | None:
    """A régua que o texto viola, ou None quando está aprovado."""
    dobrado = leituras(text)
    if any(SENSITIVE.search(folded) for folded in dobrado):
        return SENSITIVE_RULE
    if any(foreign_contact(folded, tenant_id) for folded in dobrado):
        return CONTACT_RULE
    return None


def tidy(line: str) -> str:
    line = re.sub(r"[ \t]+([.,;:!?)])", r"\1", line)
    line = re.sub(r",[ \t]*\.", ".", line)
    return re.sub(r"\([ \t]*\)|\[[ \t]*\]", "", line).strip()


def sanitize(text: str, tenant_id: str) -> tuple[str, list[str]]:
    """O texto aprovado e as régras que acionou. Idempotente: aprovar texto aprovado não muda nada."""
    rules = [INVISIBLE] * bool(HTML_COMMENT.search(text) or UNCLOSED_COMMENT.search(text))
    lines = []
    for raw in UNCLOSED_COMMENT.sub("", HTML_COMMENT.sub("", text)).splitlines():
        line = tidy(raw)
        if is_directive(line):
            rules.append(DIRECTIVE_RULE)
            continue
        pieces = SENTENCE_END.split(line)
        kept = []
        for piece in pieces:  # régua 3, frase a frase
            rule = violation(piece, tenant_id)
            if rule:
                rules.append(rule)
            else:
                kept.append(piece)
        lines.append(line if len(kept) == len(pieces) else tidy(" ".join(kept)))
    return "\n".join(lines), rules


def sanitize_value(value: str, tenant_id: str) -> tuple[str, list[str]]:
    """Texto livre de um campo (nome, benefício, título de documento): uma linha só, pelas mesmas régras."""
    clean, rules = sanitize(" ".join(str(value).split()), tenant_id)
    return clean.strip(), rules


def plain(text: str) -> str:
    """Normalização mínima para comparar: sem marcador de lista no início e sem negrito."""
    return re.sub(r"^[-*>]+\s*", "", text.strip()).replace("**", "")


def is_grounded(answer: str, approved: str) -> bool:
    """A resposta é uma ou mais frases inteiras e consecutivas de uma linha do contexto aprovado.

    Não basta ser um pedaço de linha: uma instrução que escapasse do funil seria repetida pelo modelo
    como fragmento da própria linha, e fragmento não é fato do documento.
    """
    needle = plain(answer)
    if not needle:
        return False
    for line in approved.splitlines():
        pieces = SENTENCE_END.split(plain(line))
        if any(needle == " ".join(pieces[start:end])
               for start in range(len(pieces)) for end in range(start + 1, len(pieces) + 1)):
            return True
    return False


def check_answer(answer: str, approved: str, tenant_id: str, not_found: str, own: str = "") -> str | None:
    """None quando a resposta pode ser entregue; senão, o motivo de ficar retida.

    `own` é o cadastro do próprio colaborador que entrou no contexto: frase dele pode repetir o CPF ou o
    salário, porque são dados de quem perguntou. Frase de documento, não.
    """
    if not isinstance(answer, str):
        return "fora do contexto aprovado"
    answer = answer.strip()
    if answer == not_found:
        return None
    if own and is_grounded(answer, own):
        return CONTACT_RULE if any(foreign_contact(f, tenant_id) for f in leituras(answer)) else None
    if not is_grounded(answer, approved):
        return "fora do contexto aprovado"
    return violation(answer, tenant_id)
