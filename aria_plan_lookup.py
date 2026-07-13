"""
Look up an Aria billing account's master plan status by BAN (account number),
using a browser-use agent driven by Azure OpenAI.

Usage:
    python aria_plan_lookup.py 12345-67890
    python aria_plan_lookup.py 12345-67890 --headless -v

Programmatic use:
    from aria_plan_lookup import lookup_master_plan_status
    result = asyncio.run(lookup_master_plan_status("12345-67890"))
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys

from browser_use import Agent, Browser  # noqa: E402 (must load env vars first, done by common module)

from browser_lookup_common import (
    LookupError as AriaLookupError,
    build_azure_llm,
    default_allowed_domains,
    load_azure_config,
    missing_env_vars,
    parse_json_result,
    setup_logging,
)

logger = logging.getLogger("aria_plan_lookup")

ARIA_ENV_VARS = ["ARIA_URL", "ARIA_USERNAME", "ARIA_PASSWORD"]


def _load_config() -> dict:
    missing = missing_env_vars(ARIA_ENV_VARS)
    if missing:
        raise AriaLookupError(
            f"Missing required .env variable(s): {', '.join(missing)}. See README.md for setup."
        )
    azure_config = load_azure_config()
    aria_url = os.environ["ARIA_URL"]
    allowed_domains_env = os.getenv("ARIA_ALLOWED_DOMAINS")
    allowed_domains = (
        [d.strip() for d in allowed_domains_env.split(",") if d.strip()]
        if allowed_domains_env
        else default_allowed_domains(aria_url)
    )
    return {
        "aria_url": aria_url,
        "aria_username": os.environ["ARIA_USERNAME"],
        "aria_password": os.environ["ARIA_PASSWORD"],
        "allowed_domains": allowed_domains,
        **azure_config,
    }


def _build_task(ban: str, aria_url: str) -> str:
    return f"""
You are automating the Aria billing/account platform to look up one account's plan status.

Step 1 - Login:
Go to {aria_url}. If a login form is shown, sign in with username "x_username" and
password "x_password", then submit. Wait for the page to finish loading.
If login fails (invalid credentials, error banner, or you are stuck on the login page),
finish the task as FAILED with this exact JSON as your final output:
{{"error": "login_failed: <short reason>"}}

Step 2 - Find the account:
Make sure you are on the Accounts / Account Search area of Aria (open the "Accounts"
tab/nav item if you are not already there). Search for the account using account number
(BAN) "{ban}". If no account is found (e.g. empty results, "no records" message, or an
error), finish the task as FAILED with this exact JSON as your final output:
{{"error": "account_not_found: <short reason>", "ban": "{ban}"}}

Step 3 - Open the account and go to the Plan tab:
Open the matching account from the search results. Once the account detail page has
loaded, open its "Plan" tab. If the Plan tab cannot be found or fails to load, finish
the task as FAILED with this exact JSON as your final output:
{{"error": "plan_tab_not_found: <short reason>", "ban": "{ban}"}}

Step 4 - Extract the master plan status:
On the Plan tab, find the master plan for this account and read its status value
(e.g. Active, Cancelled, Pending, Suspended). If you cannot find a master plan or its
status field, finish the task as FAILED with this exact JSON as your final output:
{{"error": "status_field_not_found: <short reason>", "ban": "{ban}"}}

Step 5 - Report success:
As soon as you have the status, finish the task as SUCCESSFUL. Your final output text
must be EXACTLY this JSON and nothing else (no markdown fences, no extra commentary):
{{"ban": "{ban}", "plan_status": "<the exact status text you found>"}}
""".strip()


async def lookup_master_plan_status(ban: str, headless: bool = False, max_steps: int = 40) -> dict:
    """Log into Aria, look up `ban`, and return {"ban": ban, "plan_status": ...}.

    Raises AriaLookupError on any failure (bad config, login failure, account not
    found, plan tab missing, or an unparsable/failed agent result).
    """
    if not ban or not ban.strip():
        raise AriaLookupError("A non-empty BAN must be provided.")
    ban = ban.strip()

    config = _load_config()
    llm = build_azure_llm(config)
    sensitive_data = {
        "x_username": config["aria_username"],
        "x_password": config["aria_password"],
    }
    task = _build_task(ban, config["aria_url"])

    logger.info("Starting Aria master-plan lookup for BAN=%s (headless=%s)", ban, headless)
    logger.info("Restricting browser/credentials to domains: %s", config["allowed_domains"])

    browser = Browser(headless=headless, allowed_domains=config["allowed_domains"])
    agent = Agent(
        task=task,
        llm=llm,
        browser=browser,
        sensitive_data=sensitive_data,
        use_vision=True,
        use_judge=False,
        max_failures=3,
    )

    try:
        history = await agent.run(max_steps=max_steps)
    except Exception as exc:
        logger.exception("Browser agent crashed while processing BAN=%s", ban)
        raise AriaLookupError(f"Browser automation crashed for BAN {ban}: {exc}") from exc
    finally:
        try:
            await browser.close()
        except Exception:
            logger.warning("Failed to cleanly close the browser session", exc_info=True)

    if history.has_errors():
        logger.warning("Agent reported step errors for BAN=%s: %s", ban, [e for e in history.errors() if e])

    if not history.is_done():
        raise AriaLookupError(
            f"Agent did not finish within {max_steps} steps for BAN {ban} (login/navigation may be stuck)."
        )

    raw_result = history.final_result()
    if not raw_result:
        raise AriaLookupError(f"Agent finished without a final result for BAN {ban}.")

    logger.debug("Raw agent output for BAN=%s: %s", ban, raw_result)
    parsed = parse_json_result(raw_result)

    if "error" in parsed:
        raise AriaLookupError(f"Aria lookup failed for BAN {ban}: {parsed['error']}")

    if "plan_status" not in parsed:
        raise AriaLookupError(f"Agent result missing 'plan_status' for BAN {ban}: {raw_result!r}")

    result = {"ban": ban, "plan_status": parsed["plan_status"]}
    logger.info("Lookup succeeded for BAN=%s -> plan_status=%s", ban, result["plan_status"])
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Look up an Aria account's master plan status by BAN.")
    parser.add_argument("ban", help="Aria account number (BAN), e.g. 12345-67890")
    parser.add_argument("--headless", action="store_true", help="Run the browser headless (default: visible window)")
    parser.add_argument("--max-steps", type=int, default=40, help="Max agent steps before giving up (default: 40)")
    parser.add_argument("-v", "--verbose", action="store_true", help="Enable debug logging")
    args = parser.parse_args()

    setup_logging(args.verbose)

    try:
        result = asyncio.run(
            lookup_master_plan_status(args.ban, headless=args.headless, max_steps=args.max_steps)
        )
    except AriaLookupError as exc:
        logger.error(str(exc))
        print(json.dumps({"ban": args.ban, "error": str(exc)}, indent=2))
        sys.exit(1)

    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
