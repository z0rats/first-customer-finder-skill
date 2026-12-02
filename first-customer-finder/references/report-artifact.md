# Report Artifact

Create a standalone HTML report from the final qualified prospect data. Use the bundled generator instead of writing report markup manually.

## Generate

```bash
python3 scripts/generate_report.py analysis.json outputs/first-customer-finder-report.html
```

Add `--csv outputs/first-customer-finder-prospects.csv` to also write the shortlist as a spreadsheet-safe CSV (UTF-8 with BOM so Excel reads Cyrillic correctly; values starting with `=`, `+`, `-`, or `@` are neutralized; unsafe URLs are blanked). It is a snapshot — editing it does not sync anywhere, and nothing is sent.

Return a clickable absolute `file://` link in the final response, or publish the HTML as an Artifact if the current environment supports it. Save the analysis JSON next to the report with the same basename (`outputs/acme.json` beside `outputs/acme.html`): drill-down follow-ups and repeat searches read it back. Keep `outputs/` out of version control and public packages.

The generator prints `warning:` lines to stderr and still writes the report. Treat them as bugs in the analysis JSON — fix and regenerate:

- supplied `score` differs from the score derived from `dimensions`
- `dimensions` missing or incomplete, so `score` is unchecked
- no valid `signal_date` but `timing` above 2/5

## JSON schema

Write `verdict` as one short paragraph that says where the strongest early-customer signals are and who leads the list. Do not open with yes or no; the page never shows a question.

Fields are intentionally flat (`source_url`, `source_type`, `signal_date`, `pain_strength`, ...) rather than nested under a `source`/`scores` object. A model writing this JSON by hand is less likely to misplace or drop a field in a flat shape, and `generate_report.py` reads these exact keys — keep new fields flat too unless there's a concrete reason to nest.

```json
{
  "title": "First Customer Finder",
  "product": "Example product",
  "product_url": "https://example.com",
  "target_customer": "Independent gym owners",
  "search_scope": "Public English-language sources, last 12 months",
  "generated_at": "2026-07-12",
  "verdict": "The strongest early demand comes from owners manually chasing failed membership payments.",
  "prospects": [
    {
      "name": "Example Gym",
      "type": "Company",
      "stage": "Problem aware",
      "score": 90,
      "confidence": "Medium",
      "pain_signal": "The owner publicly described manually following up on overdue memberships.",
      "evidence": "A recent public post describes the workflow and time cost.",
      "why_fit": "The product automates the exact reminder and payment step.",
      "why_now": "The post is recent and asks how other owners handle the process.",
      "source_title": "How do you handle failed payments?",
      "source_url": "https://example.com/public-post",
      "source_type": "Public forum",
      "signal_date": "2026-07-01",
      "checked_at": "2026-07-12",
      "target_role": "Owner responsible for membership billing",
      "role_basis": "inferred",
      "suggested_channel": "Reply to the public discussion",
      "contact_url": "https://example.com/public-post",
      "opener": "Saw your question about failed-payment follow-up. We are testing a checklist for reducing manual payment chasing. Worth sending to whoever owns membership billing?",
      "caution": "Confirm the workflow is still active before pitching.",
      "dimensions": {
        "pain_strength": 5,
        "product_fit": 5,
        "timing": 4,
        "reachability": 4,
        "evidence_quality": 4
      }
    }
  ],
  "patterns": [
    {
      "title": "Manual follow-up",
      "count": 4,
      "insight": "Owners rely on spreadsheets and messaging apps after payments fail."
    }
  ],
  "rejected": [
    {
      "name": "Other Gym Co",
      "reason": "Explicit request found, but the account posting it looked like a bot and could not be corroborated elsewhere."
    }
  ],
  "outreach_plan": {
    "angle": "Offer a manual concierge test before asking for software adoption.",
    "first_step": "Contact the three highest-scoring prospects with one source-based question.",
    "follow_up": "Share a two-minute mockup only after they confirm the pain.",
    "success": "Three conversations and one design-partner commitment within seven days."
  },
  "limits": [
    "These are potential customers inferred from public signals, not confirmed buyers.",
    "Verify current relevance before any outreach and keep contact manual."
  ]
}
```

Normal mode should contain up to ten qualified prospects. Every primary prospect must include a valid public source URL and a score from 0 to 100.

Set `search_scope` to the sources actually searched, not the example above by default. When a locale playbook applied (see [locale-playbooks.md](locale-playbooks.md)), name the actual sources and language, e.g. `"Public Russian-language sources (Habr, VC.ru, hh.ru, Telegram), last 12 months"`.

Optional prospect fields, all flat like the rest:

- `score` — recomputed from `dimensions` when all five (0–5) are present, using the framework weights; the supplied value is only used as a fallback.
- `checked_at` — `YYYY-MM-DD` you actually inspected the source, shown beside `signal_date`. A recent check does not refresh an old signal.
- `target_role` and `role_basis` (`observed` or `inferred`) — the function to reach, never an invented named person.
- `contact_url` — a public contact route you opened and judged suitable (thread, published business contact page, professional profile). Omit it when none was found, keep `reachability` at 1/5 or lower, and say so in `suggested_channel`. Only http(s) URLs render.

Use `opener` for a short source-grounded message with a concrete manual CTA. Avoid vague CTAs such as "would this be useful?" when a sharper routing ask is available.

Set `confidence` to `"High"`, `"Medium"`, or `"Low"` per [research-framework.md](research-framework.md)'s Confidence section — it renders as a badge next to the stage badge. The generator also computes a "Stale" badge on its own by comparing `signal_date` to `generated_at`; there is no field for this, just keep both dates accurate.

`rejected` is optional and short — a handful of seriously-considered candidates that didn't qualify, each with a one-line `reason`. Omit the key entirely if nothing rose to that level; don't pad it to look thorough.
