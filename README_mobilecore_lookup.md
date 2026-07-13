# MobileCore Looking Glass Lookup

Looks up a subscriber on Liberty Latin America's "Mobile Looking Glass" tool by
MSISDN, using a [browser-use](https://github.com/browser-use/browser-use) agent
driven by Azure OpenAI. Returns the HLR status, HSS-IMS status, and IMSI (read from
inside the expanded HLR row) as JSON.

Shares its Azure OpenAI / common plumbing with [aria_plan_lookup.py](aria_plan_lookup.py)
via [browser_lookup_common.py](browser_lookup_common.py) — see
[README_aria_plan_lookup.md](README_aria_plan_lookup.md) for background on that setup.

## Important: this login requires an MFA approval on your phone (first few runs)

Login is federated (mobilecore.lla.com → Okta → Microsoft Entra ID) and ends in an
MFA push/number-matching approval on your phone (FortiToken and/or Microsoft
Authenticator, depending on how your account is configured). **This cannot be
automated** — a human has to approve it. The script knows this is expected: instead
of failing right away, it waits in ~25 second intervals (up to ~6 times, about 2-3
minutes total) for you to approve it before giving up.

**Only run this script when you're at your phone and ready to approve within a few
minutes of starting it.**

The script uses a **persistent browser profile** (`.browser_profiles/mobilecore/` by
default, override with `MOBILECORE_PROFILE_DIR`) so that Microsoft's "don't ask again
for 90 days" device trust and session cookies survive between runs. In practice this
means you should only need to approve MFA the first time (or every ~90 days) —
without this, every run would look like a brand-new never-seen-before browser and
re-trigger MFA every single time.

**This profile directory holds live, authenticated session data for your account —
treat it like a credential.** Don't commit it to source control or share it. Delete
it (`rm -rf .browser_profiles/mobilecore`) if you ever need to force a fresh login.

## 1. Install dependencies

```bash
pip install -r requirements-browser-lookups.txt
```

No separate browser download step is needed — see the Aria README for why.

## 2. Configure `.env`

Add these to the same `.env` file used by the Aria script:

```ini
# MOBILECORE (Mobile Looking Glass)
MOBILECORE_URL="https://www.mobilecore.lla.com/"
MOBILECORE_USERNAME="your-username"
MOBILECORE_PASSWORD="your-password"
# Login is federated: mobilecore.lla.com -> Okta (lla.okta.com) -> Microsoft Entra ID
# (login.microsoftonline.com) -> FortiToken MFA. None of these are subdomains of
# lla.com, so each hop must be explicitly allow-listed or the browser blocks the
# redirect and strands the agent on a blank page.
MOBILECORE_ALLOWED_DOMAINS="www.mobilecore.lla.com,*.lla.com,lla.okta.com,login.microsoftonline.com,*.microsoftonline.com,*.msauth.net,*.msftauth.net,login.live.com"
```

**While the script is running, don't type or click into the automated browser
window yourself** (aside from switching to your phone to approve the MFA prompt) —
the script drives username/password entry on its own, and manual input racing
against it can cause the browser session to lose focus and crash.

(Azure OpenAI vars are the same `AZURE_OPENAI_*` ones already set up for the Aria
script — no need to duplicate them.)

## 3. Run it

```bash
python mobilecore_lookup.py 19393826513
```

This opens a **visible** Chromium window and logs each step:

```
14:40:01 INFO    mobilecore_lookup: Starting MobileCore lookup for MSISDN=19393826513 (headless=False)
14:40:01 INFO    mobilecore_lookup: Restricting browser/credentials to domains: [...]
14:40:01 INFO    mobilecore_lookup: Using persistent browser profile: .browser_profiles/mobilecore
14:40:01 INFO    mobilecore_lookup: If an MFA approval prompt appears, approve it on your phone within ~3 minutes.
...
14:41:15 INFO    mobilecore_lookup: Lookup succeeded for MSISDN=19393826513 -> {'msisdn': '19393826513', 'hlr_status': 'prepaid mobile subscription with VoLTE - LOCATED in Puerto Rico', 'hss_ims_status': 'REGISTERED', 'imsi': '313790820531894'}
{
  "msisdn": "19393826513",
  "hlr_status": "prepaid mobile subscription with VoLTE - LOCATED in Puerto Rico",
  "hss_ims_status": "REGISTERED",
  "imsi": "313790820531894"
}
```

Useful flags:

- `--headless` — run without a visible window (once you've validated the flow;
  you'll still need to approve the MFA prompt on your phone the first time / every
  ~90 days, you just won't see the browser doing it)
- `--max-steps N` — cap agent steps before giving up (default: 60, higher than
  Aria's default since the MFA wait cycles consume several steps)
- `-v` / `--verbose` — debug-level logging

Exit code is `1` on failure, with a `{"msisdn": ..., "error": ...}` JSON payload.

## 4. Use it from Python

```python
import asyncio
from mobilecore_lookup import lookup_msisdn, MobileCoreLookupError

async def main():
    try:
        result = await lookup_msisdn("19393826513")
        print(result)
    except MobileCoreLookupError as exc:
        print("failed:", exc)

asyncio.run(main())
```

## Error modes

- `login_failed: ...` — bad username/password, or a plain login error banner.
- `mfa_approval_timeout: ...` — the MFA prompt was not approved within ~2-3 minutes.
  Re-run and approve it faster, or increase the wait cycles in `_build_task()` in
  `mobilecore_lookup.py` if you need more time.
- `msisdn_not_found: ...` — the lookup returned no results / an error for that MSISDN.
- `imsi_not_found: ...` — results loaded but the HLR row, HSS-IMS row, or the IMSI
  inside the expanded HLR details couldn't be located (page layout may have changed —
  run with `-v` to see what the agent actually saw).

## Troubleshooting

Same notes as the Aria README apply (checking `.env`, adjusting
`MOBILECORE_ALLOWED_DOMAINS` if SSO redirects to an unexpected domain, re-checking
`browser-use` API signatures after upgrading). If navigation/search selectors stop
working because the Looking Glass UI changed, tighten the wording in `_build_task()`
in `mobilecore_lookup.py` to match the actual field/button/tab labels.
