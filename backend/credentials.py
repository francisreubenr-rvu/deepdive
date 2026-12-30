"""Spot an access key in text a person typed, without refusing names such as SK-II, SK-Hynix or Bearer Security."""

import os
import re

STORED = (
    'GROQ_API_KEY',
    'DEEPSEEK_API_KEY',
    'OPENAI_API_KEY',
    'ANTHROPIC_API_KEY',
    'GEMINI_API_KEY',
    'OPENROUTER_API_KEY',
    'TAVILY_API_KEY',
)
_PREFIXED = re.compile(r'(?i)(?<![a-z0-9])(?:(?:sk|tvly|gsk)[-_]|gh[pousr]_|github_pat_|bearer[\s_-]+)([\w.~+/=-]+)')
# Anthropic, OpenRouter and Google keys have their own shapes, with short runs between the separators.
_VENDOR = re.compile(
    r'(?<![A-Za-z0-9])(?:(?i:sk-(?:ant|or)-)(?=[A-Za-z_-]*[0-9])[A-Za-z0-9_-]{20,}|AIza[A-Za-z0-9_-]{30,}|AQ\.[A-Za-z0-9_-]{20,})'
)
_LABELLED = re.compile(r'(?i)\bapi[\s_-]?key\s*[:=]\s*["\']?([^\s"\']+)')
_LONG = re.compile(r'[A-Za-z0-9_=-]{40,}')


def _random(text, mixed, plain):
    """True when one unbroken run of letters and digits is too long to be a word."""
    return any(
        len(run) >= plain or len(run) >= mixed and re.search('[0-9]', run) and re.search('[A-Za-z]', run)
        for run in re.split(r'[^A-Za-z0-9]+', text)
    )


def found(text):
    if any(len(os.environ.get(n, '')) >= 8 and os.environ[n] in text for n in STORED):
        return True
    if _VENDOR.search(text):
        return True
    if any(_random(m[1], 16, 24) for m in _PREFIXED.finditer(text)):
        return True
    if any(len(v) >= 16 or len(v) >= 8 and re.search('[0-9]', v) for v in _LABELLED.findall(text)):
        return True
    return any(_random(m[0], 20, 40) for m in _LONG.finditer(text))
