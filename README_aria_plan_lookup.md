# Aria Master Plan Lookup

Looks up an Aria billing account by BAN (account number) using a
[browser-use](https://github.com/browser-use/browser-use) agent driven by Azure OpenAI,
and returns the account's master plan status as JSON.

Built and tested against `browser-use==0.13.3`.

## 1. Install dependencies

```bash
pip install -r requirements-browser-lookups.txt
```

No separate browser download step is needed: `browser-use` 0.13.x drives Chrome/Chromium
directly over CDP (no Playwright dependency) and will use your system's installed Chrome
automatically.

## 2. Configure `.env`

Create/update a `.env` file in this directory with:

```ini
# Aria
ARIA_URL="https://secure.ariasystems.net/ui/app.php/AccountSearch"
ARIA_USERNAME="your-aria-username"
ARIA_PASSWORD="your-aria-password"
# Optional: comma-separated list of domains the agent/credentials are allowed to touch.
# Defaults to the host in ARIA_URL plus its base domain (e.g. secure.ariasystems.net,
# *.ariasystems.net). Add your SSO/IdP domain here too if Aria redirects to one for login.
# ARIA_ALLOWED_DOMAINS="secure.ariasystems.net,*.ariasystems.net"

# Azure OpenAI
AZURE_OPENAI_ENDPOINT="https://<your-resource>.openai.azure.com/"
AZURE_OPENAI_API_KEY="<your-azure-openai-key>"
AZURE_OPENAI_CHAT_DEPLOYMENT="gpt-4o-mini"        # your Azure deployment name
AZURE_OPENAI_API_VERSION="2024-05-01-preview"     # optional, has a sane default
```

Credentials and endpoints are only ever read from `.env` via `python-dotenv` — nothing
is hardcoded in the script.

## 3. Run it

```bash
python aria_plan_lookup.py 12345-67890
```

This opens a **visible** Chromium window (not headless, per the prototype requirement)
and logs each step to the console:

```
14:32:01 INFO    aria_plan_lookup: Starting Aria master-plan lookup for BAN=12345-67890 (headless=False)
14:32:01 INFO    aria_plan_lookup: Restricting browser/credentials to domains: ['*.ariasystems.net', 'secure.ariasystems.net']
14:32:02 INFO    Agent: 🚀 Starting task: ...
...
14:32:40 INFO    aria_plan_lookup: Lookup succeeded for BAN=12345-67890 -> plan_status=Active
{
  "ban": "12345-67890",
  "plan_status": "Active"
}
```

Useful flags:

- `--headless` — run without a visible window (once you're past prototyping)
- `--max-steps N` — cap agent steps before giving up (default: 40)
- `-v` / `--verbose` — debug-level logging (full agent reasoning/DOM detail)

Exit code is `1` on failure, with a `{"ban": ..., "error": ...}` JSON payload printed
to stdout so it's easy to parse from a wrapper script.

## 4. Use it from Python (for batch runs over many BANs)

```python
import asyncio
from aria_plan_lookup import lookup_master_plan_status, AriaLookupError

async def main():
    bans = ["12345-67890", "22222-33333"]
    results = []
    for ban in bans:
        try:
            results.append(await lookup_master_plan_status(ban))
        except AriaLookupError as exc:
            results.append({"ban": ban, "error": str(exc)})
    print(results)

asyncio.run(main())
```

Note: each call launches its own browser window sequentially — that's intentional for
now since the app is a prototype and you likely want to watch/debug each run. Once
selectors/flow are stable you can parallelize with `asyncio.gather` and `--headless`.

## How it works

- The task is described in plain English to the agent (login → Accounts tab → search
  BAN → open account → Plan tab → read master plan status → report JSON). browser-use's
  vision + DOM understanding finds the actual buttons/fields, so no hardcoded CSS/XPath
  selectors are needed — this should be resilient to minor Aria UI changes, but if
  navigation isn't working, run with `-v` to see the agent's step-by-step reasoning and
  adjust the task text in `_build_task()` in `aria_plan_lookup.py`.
- Credentials are passed via browser-use's `sensitive_data`, so the LLM only ever sees
  placeholders (`x_username`/`x_password`), not the real values — they're substituted
  in-browser and masked from logs/LLM context.
- `allowed_domains` locks the browser (and credential use) to Aria's domain, so even if
  the agent ends up on an unexpected page, it can't be tricked into leaking credentials
  elsewhere.
- The agent's final answer is required to be a strict JSON string; the script parses it
  (with a regex fallback in case the model adds stray text) and raises `AriaLookupError`
  for any failure mode: missing `.env` config, login failure, account not found, missing
  Plan tab, missing status field, a crashed browser session, or an unparsable/incomplete
  agent response.

## Troubleshooting

- **Login always fails**: check `ARIA_USERNAME`/`ARIA_PASSWORD` in `.env`, and whether
  Aria redirects to a separate SSO/IdP page — if so, add that domain to
  `ARIA_ALLOWED_DOMAINS`.
- **Agent gets stuck / times out**: run with `-v` and `--max-steps 60` to see where it
  stalls, then tighten the wording in `_build_task()` to match Aria's actual tab/label
  names.
- **`browser-use` API errors after upgrading**: the library's API changes across minor
  versions; re-check `Agent.__init__`, `ChatAzureOpenAI.__init__`, and `Browser.__init__`
  signatures with `python -c "import inspect; from browser_use import Agent; print(inspect.signature(Agent.__init__))"`.
