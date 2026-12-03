from urllib.parse import urlparse


def normalize_domain(url: str) -> str:
    """Приводит URL к чистому домену для дедупликации."""
    if not url:
        return ""
    url = str(url).strip().lower()
    if not url.startswith(('http://', 'https://')):
        url = 'http://' + url

    try:
        parsed = urlparse(url)
        domain = parsed.netloc.replace('www.', '').strip('/')
        return domain
    except Exception:
        return ""


def fuzzy_match_name(name1: str, name2: str) -> bool:
    """Простое нечеткое сравнение названий (lowercase, без спецсимволов)."""

    def clean(s):
        return ''.join(c for c in s.lower() if c.isalnum())

    return clean(name1) == clean(name2)