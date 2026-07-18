# Recovery Navigator

**Continuously verified addiction-care network** — hackathon prototype.

Addiction-care directories tell you what *exists*. They don't tell you what's
*operational today*: which OTP is actually taking new methadone patients, which
residential program has beds, whose intake hours changed last month, who stopped
taking VA Community Care. Clinicians fill the gap with old spreadsheets and
personal memory. Recovery Navigator replaces that with a maintained resource
network where **every operational fact carries a verification trail** — what was
checked, when, by what method, at what confidence — plus clinician institutional
memory, kept verbatim.

> 🧪 **Demo system.** Organization names are real Santa Clara County providers
> (from SAMHSA's treatment locator and the County DMC-ODS provider directory),
> but **all statuses, phone numbers (555 exchange), transcripts, and outreach
> are synthetic/simulated**. Not for clinical use.

## How it works

```
Streamlit UI ── Navigator tab (clinician chat + resource cards)
      │          Claude agent (opus-4-8) with explicit tools:
      │            search_resources · get_resource_evidence
      │            prioritize_verification · add_human_note
      │
      ├───────── Verification Ops tab (the maintenance loop)
      │            due queue · run-cycle · activity log
      │            src/verification_runner.py → simulated outreach →
      │            Claude structured extraction → VerificationEvents
      │
      └───────── SQLite (SQLModel) · append-only VerificationEvent log
```

Three design commitments:

1. **Verification is scheduled maintenance, never live.** A phone call takes
   real time, so the chat agent can only *prioritize* a resource into the next
   cycle. Each resource has a check cadence — weekly for bed/slot-volatile
   programs (OTPs, residential, recovery residences), monthly for stable ones.
   The demo's "Run this week's cycle" button is a time-compressed stand-in for
   a scheduler (cron / a scheduled cloud agent in production).
2. **Event sourcing.** `VerificationEvent` is the append-only source of truth;
   a field's current value is simply its latest answered event. Freshness,
   conflicts ("SAMHSA says accepting; email check says paused"), and the due
   queue are all derived — history is never overwritten.
3. **Deterministic simulation.** Outreach returns canned transcripts from seed
   ground truth (`src/outreach.py` is the adapter seam where a Twilio/voice or
   email integration would plug in). Claude does real structured extraction
   over those transcripts; if the API is unavailable, extraction falls back to
   the encoded ground truth so the demo works offline.

## Setup

```bash
uv sync
cp .env.example .env        # add ANTHROPIC_API_KEY (chat needs it;
                            # the verification cycle works without it)
uv run python scripts/check_demo.py   # seeds + asserts the demo state
uv run streamlit run app.py
```

Regenerate seed data after editing `scripts/generate_seed_data.py`:
`uv run python scripts/generate_seed_data.py`. Dev checks: `uv run pytest`,
`uv run ruff check .` (and `uvx ty check src` — advisory).

## Demo runbook (~3 minutes)

**Before going on stage:** `uv run python scripts/check_demo.py` — this resets
the DB (timestamps are relative to *now*, so the state is identical every run)
and asserts the exact split. It must print
`✅ Demo state verified: 7 results — 3 fresh / 2 conflicting / 2 overdue`.

1. *"We have directories, but we don't know which resources actually work
   today."* In **Navigator**, send:
   `Find opioid treatment resources near Palo Alto for a Veteran who needs MOUD after discharge.`
2. Point at the cards: 3 fresh with next-check dates; **Kaiser** conflicting
   (SAMHSA import says accepting, a simulated email check says paused);
   **Support Systems Homes** overdue with a logged no-answer attempt. Open one
   evidence timeline.
3. Send: `Prioritize the overdue and conflicting ones for this week's verification cycle.`
   The agent flags them — note it *cannot* verify live, by design.
4. **Verification Ops** tab: show the due queue (★ = prioritized), then click
   **Run this week's verification cycle (simulated)**. Narrated per resource:
   call → extract → record. Payoff: **New Life turns out to be waitlisted ~2
   weeks** — exactly what stale directories hide.
5. Back in **Navigator**: the same cards now show fresh values (they render
   live from the event log — no re-search needed).
6. On a card, **➕ Add clinician note**: *"Historically responsive to VA
   referrals."* → it lands in the evidence timeline. *"AI keeps the facts
   fresh; clinicians keep the wisdom. Both live on the same evidence trail."*
7. Sidebar → **Reset demo data** before the next run.

**Failure fallbacks:** chat auto-retries once, then shows a graceful message;
the *Offline fallback* button under "Demo prompts" renders the MOUD search with
no LLM at all; the cycle's extraction falls back to canned ground truth. The
demo cannot be stranded by venue wifi.

## Roadmap

- **Data:** import SAMHSA + county DMC-ODS + payer directories on a schedule.
- **Outreach:** real voice (Twilio + realtime voice model) and email behind
  `src/outreach.py`'s two-function seam; cadence learning (programs whose
  availability flips often get checked more).
- **Scheduling:** replace the demo button with cron / scheduled cloud agents.
- **Reach:** expand past Santa Clara County; patient-facing navigator with
  crisis routing (988, SAMHSA helpline).
