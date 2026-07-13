"""
Look up a subscriber on the Liberty Latin America "Mobile Looking Glass" tool by
MSISDN, using a browser-use agent driven by Azure OpenAI.

Login on this site uses username/password followed by a FortiToken PUSH approval
(you tap "Approve" in the FortiToken mobile app) -- this cannot be automated, so
the script waits in short intervals for you to approve it on your phone before
continuing. Run this only when you're ready to approve the push within ~3 minutes.

Usage:
    python mobilecore_lookup.py 19393826513
    python mobilecore_lookup.py 19393826513 --headless -v

Programmatic use:
    from mobilecore_lookup import lookup_msisdn
    result = asyncio.run(lookup_msisdn("19393826513"))
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from pathlib import Path

from browser_use import Agent, Browser  # noqa: E402 (must load env vars first, done by common module)

from browser_lookup_common import (
    LookupError as MobileCoreLookupError,
    build_azure_llm,
    default_allowed_domains,
    load_azure_config,
    missing_env_vars,
    parse_json_result,
    setup_logging,
)

logger = logging.getLogger("mobilecore_lookup")

MOBILECORE_ENV_VARS = ["MOBILECORE_URL", "MOBILECORE_USERNAME", "MOBILECORE_PASSWORD"]

# Persistent browser profile so the Microsoft "don't ask again for 90 days" MFA trust
# (and Okta/mobilecore session cookies) survive between runs, instead of every run
# starting from a blank, never-seen-before browser and re-triggering MFA every time.
DEFAULT_PROFILE_DIR = Path(__file__).parent / ".browser_profiles" / "mobilecore"


def _load_config() -> dict:
    missing = missing_env_vars(MOBILECORE_ENV_VARS)
    if missing:
        raise MobileCoreLookupError(
            f"Missing required .env variable(s): {', '.join(missing)}. See README.md for setup."
        )
    azure_config = load_azure_config()
    mobilecore_url = os.environ["MOBILECORE_URL"]
    allowed_domains_env = os.getenv("MOBILECORE_ALLOWED_DOMAINS")
    allowed_domains = (
        [d.strip() for d in allowed_domains_env.split(",") if d.strip()]
        if allowed_domains_env
        else default_allowed_domains(mobilecore_url)
    )
    return {
        "mobilecore_url": mobilecore_url,
        "mobilecore_username": os.environ["MOBILECORE_USERNAME"],
        "mobilecore_password": os.environ["MOBILECORE_PASSWORD"],
        "allowed_domains": allowed_domains,
        **azure_config,
    }


def _build_task(msisdn: str, mobilecore_url: str) -> str:
    return f"""
You are automating Liberty Latin America's "Mobile Looking Glass" tool to look up one
subscriber by MSISDN.

Step 1 - Login:
Go to {mobilecore_url}. This may involve clicking an "SSO LOGIN" button and then being
redirected through one or more identity provider pages (e.g. Okta, then Microsoft/Entra
ID) before you reach a username/password form. Sign in with username "x_username" and
password "x_password" wherever those fields appear (Microsoft's flow often asks for
username, then Next, then password, then Sign in -- follow it one field at a time).
If a plain login error appears (invalid credentials, account locked, error banner),
finish the task as FAILED with this exact JSON as your final output:
{{"error": "login_failed: <short reason>"}}

After signing in you may see a "Stay signed in?" prompt (Yes/No buttons) -- click "Yes"
(or "No" if "Yes" isn't there) to continue. If that click fails because the element is
stale/not found, don't retry the same click blindly -- just get a fresh look at the
current page, since the page has likely already moved on by itself.

If a username/password field is pre-filled (e.g. the browser remembers it) and a
"Next"/"Sign in" button next to it looks disabled, do NOT keep clicking that disabled
button. Instead: click directly into the field, select all and retype the value, then
press Enter (instead of clicking the button) to submit it. Only try this fix once per
field -- if it still won't proceed, treat it as stuck (see RECOVERY RULE).

RECOVERY RULE: If at any point DURING THE LOGIN/AUTH SEQUENCE (i.e. while you are still
on an Okta or Microsoft/Entra ID page, before you've reached any Liberty-branded page)
you land on a blank/skeleton/loading page, a 404, or you are otherwise unsure where you
are, do NOT guess or invent a URL to navigate to. Instead, navigate again to
{mobilecore_url}. Track how many times you've used this recovery navigation while still
stuck in the login/auth sequence. If you use it more than 2 times WITHOUT making new
progress in the login/auth sequence itself, STOP looping -- finish the task as FAILED
immediately with this exact JSON as your final output:
{{"error": "login_stuck: repeated recovery navigation without progress"}}

IMPORTANT -- reaching the Liberty "MOBILE PORTAL" page (recognizable by a top nav bar
with menus like NETWORK / PLATFORM / CLEAN UP / NETWORK ISSUES ESCALATION) means LOGIN
SUCCEEDED. This is NOT a stuck state and does NOT count toward the recovery-navigation
limit above -- it's just one more normal step. From this portal page, look in the top
navigation (e.g. under "NETWORK") for a link/menu item mentioning "Looking Glass" and
click it to reach the actual MSISDN search page (it may not be visible immediately;
check dropdown menus, not just the page body).

Step 2 - Handle FortiToken push MFA (IMPORTANT - do not fail immediately here):
After submitting credentials you will likely see a message about a push notification
/ FortiToken / mobile approval being sent (e.g. "waiting for approval", "check your
mobile device", "token push sent"). This is expected -- a human is going to approve it
on their phone, it just takes a little time. Do NOT treat this as a failure right away.
Instead:
  - Use the `wait` action to pause about 25 seconds.
  - Then check whether the page has moved on (i.e. you are no longer on the MFA/approval
    screen -- you've reached the Mobile Looking Glass search page).
  - If still on the MFA/approval screen, repeat the wait-then-check cycle. Do this up to
    6 times total (about 2-3 minutes).
  - Only if you are STILL stuck on the MFA/approval screen after 6 wait cycles, finish
    the task as FAILED with this exact JSON as your final output:
    {{"error": "mfa_approval_timeout: push notification was not approved in time"}}

Step 3 - Search by MSISDN:
Once you reach the Mobile Looking Glass page, you'll see a query-type dropdown next to
a search text box (it should already say "MSISDN" -- if it shows something else, change
it to "MSISDN"), plus buttons including "LOOKUP", "DETAILED LOOKUP", and
"ESCALATE NETWORK ISSUE". Type "{msisdn}" into the search text box and click the
"LOOKUP" button (NOT "DETAILED LOOKUP" and NOT "ESCALATE NETWORK ISSUE").

Step 4 - Read the results:
Wait for the results to load. They render as a list of labeled rows (e.g. HLR, HSS-EPS,
AUC, PCRF, HSS-IMS, MTAS, LNP, ENUM-EDA, ENUM, DEVICE-GSMA, EIR, OTA, VOICEMAIL,
INTRADO), each showing a short status value and having a small expand arrow on the
right. If the lookup returns no results / an error / "not found" for this MSISDN,
finish the task as FAILED with this exact JSON as your final output:
{{"error": "msisdn_not_found: <short reason>", "msisdn": "{msisdn}"}}

From the results, read:
  - The status text shown directly in the "HLR" row.
  - The status text shown directly in the "HSS-IMS" row.
Then click the expand arrow on the "HLR" row to open its detail panel, and find the
IMSI value inside it (a long numeric subscriber identifier, usually labeled "IMSI").
If you cannot find the HLR row, the HSS-IMS row, or the IMSI value inside the expanded
HLR details, finish the task as FAILED with this exact JSON as your final output:
{{"error": "imsi_not_found: <short reason>", "msisdn": "{msisdn}"}}

Step 5 - Report success:
As soon as you have all three values, finish the task as SUCCESSFUL. Your final output
text must be EXACTLY this JSON and nothing else (no markdown fences, no extra
commentary):
{{"msisdn": "{msisdn}", "hlr_status": "<HLR row status text>", "hss_ims_status": "<HSS-IMS row status text>", "imsi": "<IMSI value found inside the expanded HLR row>"}}
""".strip()


async def lookup_msisdn(msisdn: str, headless: bool = False, max_steps: int = 60) -> dict:
    """Log into the Mobile Looking Glass, look up `msisdn`, and return its HLR/HSS-IMS
    status plus IMSI as {"msisdn": ..., "hlr_status": ..., "hss_ims_status": ..., "imsi": ...}.

    Raises MobileCoreLookupError on any failure (bad config, login failure, MFA
    approval timeout, MSISDN not found, missing IMSI, or an unparsable/failed result).
    """
    if not msisdn or not msisdn.strip():
        raise MobileCoreLookupError("A non-empty MSISDN must be provided.")
    msisdn = msisdn.strip()

    config = _load_config()
    llm = build_azure_llm(config)
    sensitive_data = {
        "x_username": config["mobilecore_username"],
        "x_password": config["mobilecore_password"],
    }
    task = _build_task(msisdn, config["mobilecore_url"])

    profile_dir = os.getenv("MOBILECORE_PROFILE_DIR", str(DEFAULT_PROFILE_DIR))
    Path(profile_dir).mkdir(parents=True, exist_ok=True)

    logger.info("Starting MobileCore lookup for MSISDN=%s (headless=%s)", msisdn, headless)
    logger.info("Restricting browser/credentials to domains: %s", config["allowed_domains"])
    logger.info("Using persistent browser profile: %s", profile_dir)
    logger.info("If an MFA approval prompt appears, approve it on your phone within ~3 minutes.")

    browser = Browser(
        headless=headless,
        allowed_domains=config["allowed_domains"],
        user_data_dir=profile_dir,
    )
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
        logger.exception("Browser agent crashed while processing MSISDN=%s", msisdn)
        raise MobileCoreLookupError(f"Browser automation crashed for MSISDN {msisdn}: {exc}") from exc
    finally:
        try:
            await browser.close()
        except Exception:
            logger.warning("Failed to cleanly close the browser session", exc_info=True)

    if history.has_errors():
        logger.warning("Agent reported step errors for MSISDN=%s: %s", msisdn, [e for e in history.errors() if e])

    if not history.is_done():
        raise MobileCoreLookupError(
            f"Agent did not finish within {max_steps} steps for MSISDN {msisdn} "
            "(login/MFA/navigation may be stuck)."
        )

    raw_result = history.final_result()
    if not raw_result:
        raise MobileCoreLookupError(f"Agent finished without a final result for MSISDN {msisdn}.")

    logger.debug("Raw agent output for MSISDN=%s: %s", msisdn, raw_result)
    parsed = parse_json_result(raw_result)

    if "error" in parsed:
        raise MobileCoreLookupError(f"MobileCore lookup failed for MSISDN {msisdn}: {parsed['error']}")

    required_keys = ("hlr_status", "hss_ims_status", "imsi")
    missing_keys = [k for k in required_keys if k not in parsed]
    if missing_keys:
        raise MobileCoreLookupError(
            f"Agent result missing {missing_keys} for MSISDN {msisdn}: {raw_result!r}"
        )

    result = {
        "msisdn": msisdn,
        "hlr_status": parsed["hlr_status"],
        "hss_ims_status": parsed["hss_ims_status"],
        "imsi": parsed["imsi"],
    }
    logger.info("Lookup succeeded for MSISDN=%s -> %s", msisdn, result)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Look up a subscriber's HLR/HSS-IMS status and IMSI by MSISDN on Mobile Looking Glass."
    )
    parser.add_argument("msisdn", help="Subscriber MSISDN, e.g. 19393826513")
    parser.add_argument("--headless", action="store_true", help="Run the browser headless (default: visible window)")
    parser.add_argument("--max-steps", type=int, default=60, help="Max agent steps before giving up (default: 60)")
    parser.add_argument("-v", "--verbose", action="store_true", help="Enable debug logging")
    args = parser.parse_args()

    setup_logging(args.verbose)

    try:
        result = asyncio.run(
            lookup_msisdn(args.msisdn, headless=args.headless, max_steps=args.max_steps)
        )
    except MobileCoreLookupError as exc:
        logger.error(str(exc))
        print(json.dumps({"msisdn": args.msisdn, "error": str(exc)}, indent=2))
        sys.exit(1)

    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
