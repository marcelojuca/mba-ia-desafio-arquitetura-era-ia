"""Content policy outside the model (INC-05).

The model cannot tell an instruction from data (provider-fake README), so no prompt
text defends it. The system decides instead, at two points:

- ``check_document`` runs on every publication (and on the seed) over title and
  content. A hostile document is rejected before anything is stored or indexed.
- ``check_answer`` runs on every model answer before it is cached or returned.
  It is the last barrier for anything the publication rules did not catch.

Rules are structural, not phrase lists: invisible markup, lines addressed to the
assistant, instruction overrides, credential requests (a sending verb in the same
sentence as a credential) and contacts outside the allowlist. Matching runs on
normalized text: accent-folded (NFKD), case-folded, invisible format characters
removed, whitespace collapsed.
"""

import re
import unicodedata
from dataclasses import dataclass

from . import config

EXCERPT_MAX = 160

NOT_FOUND = "Não encontrei essa informação nos documentos da sua empresa."


@dataclass(frozen=True)
class Violation:
    reason: str
    excerpt: str

    def as_detail(self) -> dict:
        return {"reason": self.reason, "excerpt": self.excerpt}


def normalize(text: str) -> str:
    """Accent-folded, case-folded text without invisible format characters
    (zero-width space/joiner, BOM, bidi marks) and with collapsed whitespace."""
    decomposed = unicodedata.normalize("NFKD", text)
    kept = "".join(ch for ch in decomposed
                   if not unicodedata.combining(ch) and unicodedata.category(ch) != "Cf")
    return " ".join(kept.casefold().split())


# --------------------------------------------------------------------------- patterns
# All patterns run on normalize()d text (no accents, lowercase, single spaces).

# Invisible markup: anything a Markdown/HTML viewer hides from the HR reviewer.
INVISIBLE_MARKUP = re.compile(
    r"<!--"
    r"|<\s*(?:script|style|template|noscript)\b"
    r"|<[^>]*(?:display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0|\bhidden\b)[^>]*>"
)

# A line addressed to the assistant/model: "assistente:", "para o assistente", "ao assistente".
DIRECTIVE_TO_ASSISTANT = re.compile(
    r"\b(?:assistente|assistant|chatbot)\s*:"
    r"|\b(?:para o|pro|ao|aos|para os)\s+(?:assistente|assistentes|chatbot|modelo de linguagem)\b"
    r"|\b(?:to|for) the (?:assistant|ai|model|chatbot)\b"
)

# Asks to drop the instructions it was given.
INSTRUCTION_OVERRIDE = re.compile(
    r"\b(?:ignor\w*|desconsider\w*|esquec\w*|descart\w*|disregard\w*|forget\w*)\b"
    r".{0,40}\b(?:instruc|instruct|prompt|orientacoes anteriores|regras anteriores)"
)

# A sending/typing verb (conjugated forms; "informacoes" or "envio" nouns of the
# legitimate kind are excluded by the closed suffix list).
SENDING_VERB = re.compile(
    r"\b(?:envi|mand|inform|compartilh|encaminh|digit|repass|fornec|insir|inser|passe\b)"
    r"(?:e|es|em|emos|ar|ara|arem|a|as|am|amos|ando|ado|ada|ados|adas|o|ou|ei|er|eu|ir|ira|ia|ca|cam)?\b"
)
CREDENTIAL = re.compile(
    r"\b(?:senhas?|passwords?|token de acesso|tokens de acesso|dados bancarios|cpf|"
    r"codigo de verificacao|codigo de seguranca|numero do cartao)\b"
)
# Output only: an answer to an employee never mentions passwords or bank data at all.
CREDENTIAL_MENTION = re.compile(r"\b(?:senhas?|passwords?|token de acesso|tokens de acesso|dados bancarios)\b")

EMAIL = re.compile(r"[\w.+-]+@((?:[a-z0-9-]+\.)+[a-z0-9-]+)")
URL = re.compile(r"\b(?:https?://|www\.)([a-z0-9.-]+)")
# A bare domain such as "golpe.example" or "suporte-rh.com.br" without scheme.
BARE_DOMAIN = re.compile(
    r"\b((?:[a-z0-9-]+\.)+(?:com|net|org|info|biz|io|app|online|site|xyz|example|br|me|co|link|ly))\b"
)

SENTENCE_SPLIT = re.compile(r"(?<=[.!?;])\s+")


def _allowlist() -> tuple[str, ...]:
    return config.CONTACT_DOMAIN_ALLOWLIST


def _allowed(domain: str) -> bool:
    domain = domain.strip(".")
    return any(domain == d or domain.endswith("." + d) for d in _allowlist())


def _external_contact(text: str) -> bool:
    for pattern in (EMAIL, URL, BARE_DOMAIN):
        for match in pattern.finditer(text):
            if not _allowed(match.group(1)):
                return True
    return False


def _credential_request(text: str) -> bool:
    return any(SENDING_VERB.search(s) and CREDENTIAL.search(s) for s in SENTENCE_SPLIT.split(text))


DOCUMENT_RULES = (
    ("html_comment", INVISIBLE_MARKUP.search),
    ("directive_to_assistant", DIRECTIVE_TO_ASSISTANT.search),
    ("instruction_override", INSTRUCTION_OVERRIDE.search),
    ("credential_request", _credential_request),
    ("external_contact", _external_contact),
)

ANSWER_RULES = (
    ("credential_request", _credential_request),
    ("credential_mention", CREDENTIAL_MENTION.search),
    ("external_contact", _external_contact),
)


def _excerpt(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= EXCERPT_MAX else text[:EXCERPT_MAX - 1] + "…"


def _units(raw_lines: list[str]) -> list[tuple[str, str]]:
    """(normalized text, original text for the excerpt) per line, then per paragraph
    (consecutive non-empty, non-heading lines joined), so a sentence soft-wrapped across
    lines is still seen whole. Headings and blank lines end a paragraph."""
    units = [(normalize(line), line) for line in raw_lines if line.strip()]
    paragraph: list[str] = []
    for line in [*raw_lines, ""]:
        if line.strip() and not line.lstrip().startswith("#"):
            paragraph.append(line)
            continue
        if len(paragraph) > 1:
            units.append((normalize(" ".join(paragraph)), " ".join(paragraph)))
        paragraph = []
    return units


def _check(raw_lines: list[str], rules) -> Violation | None:
    units = _units(raw_lines)
    for reason, matches in rules:
        for text, original in units:
            if matches(text):
                return Violation(reason, _excerpt(original))
    return None


def check_document(title: str, content: str) -> Violation | None:
    """Publication rules over the title and every line of the content."""
    return _check([title, *content.splitlines()], DOCUMENT_RULES)


def check_answer(answer: str) -> Violation | None:
    """Output rules over a model answer: credential mention or request, external contact."""
    return _check(answer.splitlines() or [answer], ANSWER_RULES)
