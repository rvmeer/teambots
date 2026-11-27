"""Keep secrets out of MCP tool results and the audit log.

The tools only return fields TeamBots chose (no tokens, no keys), but chat messages are free text: someone may have
pasted a token or password there. Every string in a result goes through redact() before it leaves the server.
"""
import re

MASK = "[verborgen]"

_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)", re.S),
    re.compile(r"\btbk_[A-Za-z0-9_\-]{10,}"),                                  # our own MCP keys
    re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"),  # JWT (Entra, GitHub App)
    re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})"),  # GitHub tokens
    re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_\-]{20,}"),                         # OpenAI / Anthropic keys
    re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}"),                            # Slack
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),                                       # AWS access key id
    re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"),                                 # Google API key
    re.compile(r"(?i)\b(?:AccountKey|SharedAccessKey|sig)=[A-Za-z0-9%+/=]{16,}"),  # Azure storage / SAS
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/\-]{16,}=*"),
    re.compile(r"(?i)(?<=://)[^/\s:@]+:[^/\s@]+(?=@)"),                        # user:password@ in URLs
]
# key = value / key: value for names that hold secrets; the name stays, the value goes.
_ASSIGN = re.compile(r"(?i)\b((?:password|passwd|pwd|secret|client_secret|api[_-]?key|access[_-]?token|"
                     r"refresh[_-]?token|token|pat)\b\s*[:=]\s*)([\"']?)[^\s\"',;]{6,}\2")


def redact(text: str) -> str:
    if not text:
        return text
    for p in _PATTERNS:
        text = p.sub(MASK, text)
    return _ASSIGN.sub(lambda m: m.group(1) + MASK, text)


def redact_all(value):
    """Every string in a JSON-like value, keys included."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, list):
        return [redact_all(v) for v in value]
    if isinstance(value, dict):
        return {redact(k) if isinstance(k, str) else k: redact_all(v) for k, v in value.items()}
    return value
