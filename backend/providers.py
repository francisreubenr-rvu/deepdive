"""No legacy paid provider in DeepDive."""

MAX_INPUT = 24000
MAX_TOKENS = 0
DEFAULT_MODEL = "disabled"
SYSTEM = "Legacy synthesis is not available. Start DeepDive research."


def provider_options():
    return []


def run_opencode_synthesis(*args, **kwargs):
    raise RuntimeError("Legacy inference is disabled.")
