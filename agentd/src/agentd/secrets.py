"""Notices text that looks like a password, a key or a card number, so that it is not remembered.

It knows common forms, mostly in English. It cannot notice every secret.
"""

import re

KNOWN_KEYS = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY|\b(?:sk|pk|rk)[-_][\w-]{16,}|\bgh[a-z]_\w{20,}|\bgithub_pat_\w{20,}|\bglpat-[\w-]{16,}"
    r"|\bxox[a-z]-[\w-]{10,}|\bA[KS]IA[0-9A-Z]{16}\b|\bAIza[\w-]{30,}|\bhf_\w{20,}|\beyJ[\w-]{10,}\.[\w-]{10,}"
    r"|://[^\s/:@]*:[^\s/@]+@"
)
NAME = (r"\b(?:pass(?:word|code|phrase|wort)|pwd|(?:api|access|secret|private|recovery|security|product|licen[cs]e)[ -]?key"
        r"|(?:access|api|auth)?[ -]?token|client secret|seed phrase|security code|cvv|cvc)s?\b")  # fmt: skip
# "The password manager is Bitwarden" and "the password is in KeePass" say nothing secret.
OF_SOMETHING = r"(?!\s+(?:manager|generator|field|prompt|length|polic|reset|app|rule|limit|count|budget|usage))"
PLAIN = (r"(?!(?:in|stored|kept|saved|managed|not|never|required|needed|asked|on|with|the|an?|to|different|always|only"
         r"|handled|set|by|at|from|under|inside|written)\b)")  # fmt: skip
TOLD = [
    re.compile(rf"{NAME}{OF_SOMETHING}(?:\s+[\w'-]+){{0,4}}?\s*[:=]\s*\S", re.I),
    re.compile(rf"{NAME}{OF_SOMETHING}(?:\s+[\w'-]+){{0,4}}?\s+(?:is|are|was)\s+{PLAIN}\S", re.I),
    re.compile(rf"{NAME}{OF_SOMETHING}\s+[\"'`]?(?=\S*[a-z])(?=\S*\d)\S{{6,}}", re.I),
    re.compile(r"\bpin(?:\s+(?:code|number))?(?:\s+[\w'-]+){0,4}?\s*(?:is|:|=|\s)\s*\d{4,8}\b", re.I),
]
CARD = re.compile(r"(?<!\d)\d(?:[ -]?\d){12,18}(?!\d)")
LONG = re.compile(r"[A-Za-z0-9+_=]{24,}")


def looks_secret(text: str) -> bool:
    if KNOWN_KEYS.search(text) or any(form.search(text) for form in TOLD):
        return True
    if any(_is_card(found) for found in CARD.findall(text)):
        return True
    # Random keys go back and forth between letters and digits; words and dates do not.
    return any(len(re.findall(r"[A-Za-z](?=\d)|\d(?=[A-Za-z])", word)) >= 4 for word in LONG.findall(text))


def _is_card(number: str) -> bool:
    digits = [int(c) for c in reversed(number) if c.isdigit()]
    doubled = [sum(divmod(2 * d, 10)) for d in digits[1::2]]
    return (sum(digits[::2]) + sum(doubled)) % 10 == 0
