"""Shared plumbing for browser-use lookup scripts (Aria, MobileCore Looking Glass, ...).

Each concrete lookup script owns its own env vars, task prompt, and result shape;
this module only holds the bits that would otherwise be duplicated verbatim.
"""

from __future__ import annotations

import json
import logging
import os
import re
from urllib.parse import urlparse

from dotenv import load_dotenv

load_dotenv()
os.environ.setdefault("BROWSER_USE_LOGGING_LEVEL", "info")

from browser_use import ChatAzureOpenAI  # noqa: E402 (must load env vars first)

AZURE_ENV_VARS = [
    "AZURE_OPENAI_ENDPOINT",
    "AZURE_OPENAI_API_KEY",
    "AZURE_OPENAI_CHAT_DEPLOYMENT",
]


class LookupError(Exception):
    """Raised when a browser-use lookup script fails for any reason."""


def missing_env_vars(names: list[str]) -> list[str]:
    return [name for name in names if not os.getenv(name)]


def load_azure_config() -> dict:
    missing = missing_env_vars(AZURE_ENV_VARS)
    if missing:
        raise LookupError(f"Missing required .env variable(s): {', '.join(missing)}.")
    return {
        "endpoint": os.environ["AZURE_OPENAI_ENDPOINT"],
        "api_key": os.environ["AZURE_OPENAI_API_KEY"],
        "deployment": os.environ["AZURE_OPENAI_CHAT_DEPLOYMENT"],
        "api_version": os.getenv("AZURE_OPENAI_API_VERSION", "2024-05-01-preview"),
    }


def build_azure_llm(config: dict) -> ChatAzureOpenAI:
    return ChatAzureOpenAI(
        model=config["deployment"],
        api_key=config["api_key"],
        azure_endpoint=config["endpoint"],
        api_version=config["api_version"],
    )


def default_allowed_domains(url: str) -> list[str]:
    """Lock browser/credential use to a site's own domain (and subdomains, for SSO)."""
    hostname = urlparse(url).hostname or ""
    parts = hostname.split(".")
    base_domain = ".".join(parts[-2:]) if len(parts) >= 2 else hostname
    domains = {d for d in (hostname, f"*.{base_domain}") if d}
    return sorted(domains)


def parse_json_result(raw: str) -> dict:
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(0))
        except json.JSONDecodeError:
            pass
    raise LookupError(f"Could not parse agent output as JSON: {raw!r}")


def setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
