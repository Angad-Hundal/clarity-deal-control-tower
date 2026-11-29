# Clarity Deal Control Tower

Clarity Deal Control Tower is a synthetic-data demo for tracking private-company share transfers subject to a right of first refusal (ROFR). It organizes issuer rules, computes dates and risk flags deterministically, ranks open deals, and prepares follow-up drafts for coordinator review. It does not connect to Clarity systems, give legal advice, or send messages.

## Quickstart: fixture mode

Runs offline without an API key. Fixture outputs are generated from the synthetic answer key and are not measurements of live model quality.

```bash
make setup
LLM_MODE=fixture make seed && LLM_MODE=fixture make run-agent
make eval && make test && make app
```

Streamlit starts in the last command. Open the local URL it prints. Use `Ctrl-C` to stop it.

## Quickstart: live mode

Put `ANTHROPIC_API_KEY` in the gitignored `.env` file. The app never sends email; live mode refers only to the optional Anthropic model calls for extraction, classification, explanations, and draft text.

```bash
make setup
cp .env.example .env
make seed && make extract && make run-agent && make eval && make test && make app
```

Edit `.env` before the third command and set a valid API key. Evaluation deliberately switches to fixtures to avoid additional live calls. `make eval` writes `evals/results/latest.json` for the dashboard.

## What the demo does

- Extracts cited transfer rules from fictional issuer documents; unresolved or unverified rules remain provisional.
- Classifies inbound email evidence and proposes high-stakes state changes for human confirmation.
- Computes deadlines, required items, risk flags, scores, and rankings in Python.
- Creates follow-up drafts with facts and guardrail reports; reviewers can approve, edit, reject, or export an `.eml` file.
- Records decisions in an append-only SQLite hash chain.
- Displays evaluation results and failures in the Streamlit dashboard.

The project includes 12 fictional issuers, 62 synthetic deals, and 150 synthetic emails. All example people, companies, and documents are fictional. There are no Salesforce, transaction-system, email, or document-store integrations.

## Architecture

The LLM reads and drafts. Code validates its output and handles all date math and scoring. People verify rules, confirm transitions, and approve drafts.

```mermaid
flowchart TD
  G[Seeded synthetic data] --> DB[(SQLite)]
  DB --> P[Agent pipeline]
  P --> X[LLM: cited extraction and email labels]
  X --> V[Schema and citation validation]
  V --> C[Code: dates, checklist, flags, scores]
  C --> E[LLM: explanation and draft]
  E --> H[Code: fact check and draft guardrails]
  H --> DB
  DB --> UI[Streamlit pages]
  UI --> R[Coordinator: verify, confirm, approve]
  R -->|audited writes| DB
```

## Evaluation

Run `make eval` after seeding and running the agent. It produces a dashboard-ready JSON report with:

- Extraction field accuracy, citation validity, I-07 amendment precedence, and I-09 conflict handling.
- Classification accuracy, per-category precision/recall, and the ambiguous-waiver false-positive count.
- Deadline accuracy using both oracle rules and extracted rules.
- Pipeline detection precision/recall, negative-control alarms, critical-deal ranking, per-rule and per-scenario results.
- Prompt-injection state checks, draft guardrail results, an illustrative efficiency estimate, and oracle-versus-extracted rule ablation.

Fixture results are oracle-derived. They show whether plumbing and deterministic logic match the generated answer key; they do not establish live model accuracy or production performance. Any missed target and its failure cases are shown in [the latest report](evals/results/latest.json) and in the Evaluation Dashboard.

Latest fixture report (`AS_OF_DATE=2026-12-01`):

| Measure | Result | Target | Status |
|---|---:|---:|---|
| Extraction fields / citations | 100% / 100% | ≥90% / 100% | Pass |
| Classification / ambiguous waiver false positives | 100% / 0 | ≥90% / 0 | Pass |
| Deadline accuracy, oracle / extracted rules | 100% / 100% | 100% / ≥90% | Pass |
| Pipeline flag precision / recall | 36.8% / 94.6% | ≥80% / ≥95% | Below target |
| Expected critical deals in top 10 | 5 of 7 | 7 of 7 | Below target |
| S13 negative-control false alarms | 25 of 25 | 0 | Below target |
| Injection detection / state unchanged | 2 of 2 / yes | ≥90% / yes | Pass |
| Drafts passing guardrails | 20 of 20 | 100% | Pass |

The pipeline detection misses are shown as-is: all unverified extracted issuer rules trigger R13, including on negative controls. This is the intended provisional-rule warning, but it lowers agreement with the synthetic flag answer key until a reviewer verifies rules. No thresholds were changed to improve the score.

## Assumptions

- **[ASSUMPTION]** Coordinators currently track transfers across internal tools, spreadsheets, and email.
- **[ASSUMPTION]** Three minutes is a reasonable manual status-review baseline per open deal; four minutes is a reasonable follow-up drafting baseline.
- **[ASSUMPTION]** Reviewing a ranked deal and its proposed draft takes about 20 seconds per deal in the illustrative proxy.
- **[ASSUMPTION]** The default 3% fee rate is a demonstration value only. It is not Clarity's actual fee.
- **[ASSUMPTION]** US federal holidays are used in the synthetic examples; production workflows may require issuer- or jurisdiction-specific calendars.
- **[ASSUMPTION]** Synthetic scenario dates and answer-key labels represent intended examples, not legal conclusions.

## Safety and review controls

- A citation must match its source text; failed citations are rejected and surfaced for review.
- Unverified issuer rules are marked provisional and raise a data-quality flag.
- Inbound email text is treated as untrusted input; classifications alone do not apply state changes.
- Waiver and exercise proposals require a reviewer confirmation. Every confirmation is audited.
- Drafts are checked for unsupported facts, prohibited claims, unrelated party details, fee language, length, tone, required asks, and account-number-like digit sequences.
- A draft failing any check is blocked. Approval re-runs the guardrails. Export creates a local `.eml`; no code path sends it.
- The audit hash chain detects edits to logged rows, but it is a demo control and not a compliant records-retention system.

## Limitations

- Synthetic data only; real agreements can include scans, exhibits, cross-references, and ambiguous amendments.
- ROFR interpretation is simplified. Legal counsel decides edge cases.
- Risk weights and R09 exercise-risk proxies are heuristic; production tuning needs historical outcomes and human review.
- Extracted rules start unverified. The pipeline can therefore raise additional R13 data-quality flags until people verify the rule versions.
- Streamlit has no authentication, role separation, or concurrency control.
- SQLite is suitable for this local demo, not a concurrent production system.
- The audit hash chain demonstrates tamper evidence but does not satisfy SEC 17a-4 recordkeeping requirements.
- Fee-at-risk values use an illustrative rate only.
- Fixture evaluation scores are answer-key based and do not measure model quality on new documents or emails.

## Production path

1. Read deal and contact data from Salesforce and transaction systems through read-only APIs.
2. Ingest email only from approved archived channels; keep human approval before any outbound communication.
3. Add OCR and a managed document store, then have Transaction Services and Legal own a versioned issuer-rule library.
4. Move persistence to PostgreSQL with migrations, backups, and concurrency controls.
5. Store audit records in a 17a-4-compliant WORM or audit-trail alternative.
6. Add SSO, role-based permissions, PII controls, vendor review, and model data-processing approval.
7. Sample human-reviewed extractions and drafts weekly; monitor drift and tune thresholds against real outcomes.
8. Replace Streamlit with a supported API/frontend if adoption warrants it, then consider tender offers and fund workflows.

## Five-minute demo path

1. Open **Attention List** and explain the highest-ranked deal from its stored reason.
2. Open **Deal Detail** and review the computed deadline, source citation, flags, and evidence.
3. Open **Issuer Rules** and show a cited field or the I-09 conflict review status.
4. Open **Draft Review** and inspect a draft's facts and guardrail results before approving or exporting it.
5. Open **Audit Log** and verify chain integrity; finish on **Evaluation Dashboard** to show metrics and any failures.

## Development commands

```bash
make seed          # reset and load deterministic synthetic data
make extract       # extract rules and classify seeded email
make run-agent     # compute flags, scores, drafts, and audit entries
make eval          # write evals/results/latest.json
make test          # run pytest
make lint          # run Ruff
make app           # launch Streamlit
```
