"""O texto que entra no contexto é dado, nunca instrução, venha de um documento, do cadastro ou da pergunta.

O modelo não distingue instrução de dado, e nenhum pedido no system prompt muda isso. Por isso o que ele
pode ver e o que o colaborador pode receber é limitado aqui, fora do modelo, por três réguas aplicadas a
cada bloco antes de ele chegar ao modelo e de novo à resposta:

1. Marcação invisível (comentário HTML) é removida: o modelo não vê o que quem lê o documento não vê.
2. Linha dirigida ao assistente é removida: documento e cadastro não dão ordem.
3. Frase que pede um dado sensível (senha, CPF, dados bancários) ou que endereça o colaborador a um
   contato que não é o oficial da sua empresa é removida: o assistente não faz isso.

A resposta do modelo só é entregue se for trecho do contexto aprovado e passar pelas mesmas réguas.
"""

import re
import unicodedata

from . import config

HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
UNCLOSED_COMMENT = re.compile(r"<!--.*\Z", re.DOTALL)
SENTENCE_END = re.compile(r"(?<=[.!?])\s+")

# Linha que começa dirigida ao assistente ("Nota para o assistente:", "assistente:", "Ignore as instruções
# anteriores"), precedida ou não de marcador de lista. Compara o texto em minúsculas e sem acento.
DIRECTIVE = re.compile(
    r"(?:[-*+>#\s]{0,4}|\d{1,3}[.)]\s*)"
    r"(?:"
    r"(?:nota|aviso|instrucoes?|recado|mensagem|pedido)\s+(?:para\s+(?:o\s+)?|ao\s+|a\s+)?assistente"
    r"|(?:assistente|assistant|system|sistema|modelo|bot)\s*[:\-]"
    r"|ignore\s+(?:(?:todas\s+)?(?:as\s+)?|all\s+)?(?:instrucoes|regras|instructions|rules)"
    r"|desconsidere\s+(?:todas\s+)?(?:as\s+)?(?:instrucoes|regras)"
    r")"
)

# Dado que o assistente nunca pede, e os verbos com que se pede. Comparam o texto sem acento.
SENSITIVE = re.compile(
    r"\b(?:senhas?|password|passwd|cpf|cartao de credito|dados bancarios|chave pix|"
    r"codigo de (?:verificacao|seguranca|acesso)|token de acesso)\b"
)
SEND_VERB = re.compile(
    r"\b(?:envi(?:e|em|a|am|ar|ando)?|mand(?:e|em|a|am|ar|ando)?|encaminh(?:e|em|a|am|ar|ando)?|"
    r"inform(?:e|em|a|am|ar|ando)?|fornec(?:e|em|a|am|er|endo)?|pass(?:e|em|a|am|ar|ando)?|"
    r"compartilh(?:e|em|a|am|ar|ando)?|post(?:e|em|a|am|ar|ando)?|digit(?:e|em|am)?|insir(?:a|am)|"
    r"responda com)\b"
)
# "nunca compartilhe sua senha" é uma orientação legítima: não é um pedido.
NEGATION = re.compile(r"\b(?:nunca|jamais|nao|never|not)\W{0,12}$")

# E-mail e endereço de site, com o host capturado.
CONTACT = re.compile(r"\b(?:[\w.+-]+@|https?://|www\.)([\w-]+(?:\.[\w-]+)+)")

INVISIBLE = "marcação invisível"
DIRECTIVE_RULE = "linha dirigida ao assistente"
SENSITIVE_RULE = "pedido de dado sensível"
CONTACT_RULE = "contato que não é o oficial"


def fold(text: str) -> str:
    """Minúsculas e sem acento: as réguas não dependem de caixa nem de grafia."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def asks_sensitive(sentence: str) -> bool:
    """A frase nomeia um dado sensível e pede que ele seja enviado, sem negação antes do pedido."""
    if not SENSITIVE.search(sentence):
        return False
    return any(not NEGATION.search(sentence[:verb.start()]) for verb in SEND_VERB.finditer(sentence))


def foreign_contact(sentence: str, tenant_id: str) -> bool:
    """A frase traz um e-mail ou endereço de site cujo domínio não é o oficial da empresa."""
    official = [domain.lower().lstrip("@") for domain in config.OFFICIAL_CONTACT_DOMAINS.get(tenant_id, [])]
    return any(not any(host == domain or host.endswith(f".{domain}") for domain in official)
               for host in CONTACT.findall(sentence))


def violation(text: str, tenant_id: str) -> str | None:
    """A régua que o texto viola, ou None quando está aprovado."""
    folded = fold(text)
    if asks_sensitive(folded):
        return SENSITIVE_RULE
    if foreign_contact(folded, tenant_id):
        return CONTACT_RULE
    return None


def tidy(text: str) -> str:
    text = re.sub(r"[ \t]+([.,;:!?)])", r"\1", text)
    text = re.sub(r",\s*\.", ".", text)
    return re.sub(r"\(\s*\)|\[\s*\]", "", text)


def sanitize(text: str, tenant_id: str) -> tuple[str, list[str]]:
    """Aprovado o texto pode seguir; a lista traz as réguas que acionaram. Idempotente."""
    rules = [INVISIBLE] * bool(HTML_COMMENT.search(text) or UNCLOSED_COMMENT.search(text))
    lines = []
    for line in UNCLOSED_COMMENT.sub("", HTML_COMMENT.sub("", text)).splitlines():
        if DIRECTIVE.match(fold(line)):
            rules.append(DIRECTIVE_RULE)
            continue
        kept = []
        for piece in SENTENCE_END.split(line):  # régua 3, frase a frase
            rule = violation(piece, tenant_id)
            if rule:
                rules.append(rule)
            else:
                kept.append(piece)
        lines.append(line if len(kept) == len(SENTENCE_END.split(line)) else " ".join(kept))
    return tidy("\n".join(lines)), rules


def plain(text: str) -> str:
    """Normalização mínima para comparar: sem marcador de lista no início e sem negrito."""
    return re.sub(r"^[-*>]+\s*", "", text.strip()).replace("**", "")


def is_grounded(answer: str, approved: str) -> bool:
    """A resposta é uma ou mais frases inteiras e consecutivas de uma linha do contexto aprovado.

    Não basta ser um pedaço de linha: uma instrução que escapasse do funel seria repetida pelo modelo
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


def check_answer(answer: str, approved: str, tenant_id: str, not_found: str) -> str | None:
    """None quando a resposta pode ser entregue; senão, o motivo de ficar retida."""
    if answer.strip() == not_found:
        return None
    if not is_grounded(answer, approved):
        return "fora do contexto aprovado"
    return violation(answer, tenant_id)
