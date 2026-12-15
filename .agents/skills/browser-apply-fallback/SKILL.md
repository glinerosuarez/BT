---
name: browser-apply-fallback
description: >-
  Runbook for processing unsupported_portal blocked applications using the
  /browser subagent fallback, Built In redirect handoffs, and SQLite
  export/reconciliation CLI commands.
---

# Browser Apply Fallback Workflow

Use this skill after automated `apply_jobs batch` runs when approved jobs remain blocked with `blocked_reason = "unsupported_portal"` (for example SmartRecruiters, Lever, Rippling, Built In redirects, or custom company career portals).

## Guardrails (Non-Negotiable)

1. **Candidate Truthfulness**: Always load ground truth directly from the role's selected `profiles/<profile_name>/application_profile.json` and `profiles/<profile_name>/resume.md` (with `profiles/<profile_name>/application_answers.json` `field_defaults` for address/ZIP/voluntary self-ID). Gabriel Linero is completing an M.S. in Computer Science at the University of Southern California (USC); never claim US Citizenship, active security clearance, a currently enrolled Bachelor's degree, or unverified export-control/citizenship statuses. Answer `Yes` to US work authorization and match the profile's sponsorship settings honestly.
2. **Zero CAPTCHA / Anti-Bot Bypass**: Never solve, click through, wait out, or bypass any CAPTCHA, Turnstile, hCaptcha, reCAPTCHA, or Cloudflare human verification gate. Stop immediately and return `blocked_captcha`.
3. **Supported ATS Redirect Handoff**: If following a posting or clicking "Apply" redirects to a portal covered by deterministic adapters (`myworkdayjobs.com`, `greenhouse.io`, `grnh.se`, `ashbyhq.com`, `icims.com`, `eightfold.ai`, `joinhandshake.com`), **stop immediately** before submitting via browser and report `redirected_supported_ats` with the resolved `final_url`.
4. **Password & Governance Compliance**: Never modify password policy (`JOB_HUNTER_APPLY_DEFAULT_ACCOUNT_PASSWORD`), eligibility rules, or SQLite schema autonomously.

## Step 1: Export the Eligible Queue

Export candidates cleanly from `job_hunter.db`:

```bash
uv run python -m job_hunter.apply_jobs export-browser-queue --run-id <COHORT_RUN_ID>
```

Optional flags:
- `--job-id <ID>` (repeatable) to target specific jobs.
- `--limit <N>` to cap batch size.

`export-browser-queue` automatically restricts output to `status = "blocked"` + `blocked_reason = "unsupported_portal"` and filters out:
- Jobs already `submitted`
- Duplicate `(company, title)` roles already submitted elsewhere in `job_hunter.db` or duplicated inside the batch
- Foreign / non-US locations
- YC `workatastartup.com` / `ycombinator.com` login-gated links
- Jobs lacking a tailored `resume.pdf`

If `eligible_count` is `0`, no `/browser` run is needed.

## Step 2: Execute `/browser` Fallback

For each eligible entry (typically 1–3 jobs per batch for context isolation), invoke the `/browser` subagent and provide:
- The exact `job_id`, `company`, `title`, `target_url`, `resume_pdf_path`, and `cover_letter_pdf_path`
- Verified candidate profile data from `application_profile.json`
- Explicit instructions to:
  - Follow external Apply links up to 1–2 hops if starting from a job aggregator.
  - Stop and return `redirected_supported_ats` if the destination URL matches Workday, Greenhouse, Ashby, iCIMS, Eightfold, or Handshake.
  - Stop and return `blocked_captcha`, `login_wall`, `job_closed`, or `ineligible` instead of guessing or bypassing gates.
  - Submit only when the confirmation screen explicitly appears, and return a JSON block with:
    `{"status": "...", "final_url": "...", "confirmation_message": "...", "details": "..."}`.

## Step 3: Reconcile Every Attempt into `job_hunter.db`

For every attempted job, run `reconcile-browser-result` immediately:

```bash
uv run python -m job_hunter.apply_jobs reconcile-browser-result \
  --job-id <JOB_ID> \
  --status <submitted|redirected_supported_ats|blocked_captcha|login_wall|job_closed|ineligible|blocked_other> \
  --final-url "<FINAL_URL>" \
  --adapter-name "<smartrecruiters_browser|browser_fallback|...>" \
  --confirmation-message "<CONFIRMATION_TEXT>" \
  --details "<SUMMARY>" \
  --subagent-id "<SUBAGENT_CONVERSATION_ID>"
```

Mapping behavior:
- `submitted`: updates `application_runs.status = 'submitted'`, clears `blocked_reason`/`blocked_payload`, writes `confirmation.json`, and removes stale `blocker.json`.
- `redirected_supported_ats`: updates `application_runs.target_url`/`current_url`, merges `external_apply_url` + `discovered_apply_url` into `jobs.source_metadata`, and sets `blocked_reason = 'redirected_supported_ats'`.
- `blocked_captcha`, `login_wall`, `job_closed`, `ineligible`, `blocked_other`: updates `blocked_reason` (`captcha`, `login_wall`, `job_closed`, `ineligible`, `unsupported_portal`) and `blocker.json`.

## Step 4: Replay Supported ATS Redirects & Verify Receipts

For any job reconciled as `redirected_supported_ats`, replay it through the deterministic pipeline:

```bash
uv run python -m job_hunter.apply_jobs submit --job-id <JOB_ID> --force
```

Finally, cross-check recent confirmation emails (e.g. via Gmail MCP `search_emails`) and update `--gmail-id` on submitted runs when auditing cohorts.
