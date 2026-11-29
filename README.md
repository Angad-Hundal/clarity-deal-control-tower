# Clarity Deal Control Tower

When a pre-IPO transfer is agreed on Clarity, the issuer usually still has a right of first refusal. The trade is not finished until documents are collected and the issuer responds. This project is an internal control tower for Transaction Services: it turns issuer transfer rules into cited facts, computes deadlines in code, flags deals that can stall, ranks them by urgency and fee at risk, and drafts follow-ups for a person to approve. It does not send messages, price trades, or give legal advice.

The build is split into seven rounds. Round 1 is the skeleton: configuration, the SQLite schema, and a reset command.

## Assumptions

These are inferences about how Clarity works, not confirmed internal facts.

- Transaction Services currently tracks deal progress with a mix of internal tools, spreadsheets, and email.
- Coordinators handle many deals each and prioritise them manually.
- Issuer documents arrive as PDFs or text and vary a lot.
- The default fee rate used for money at risk is illustrative (3%) and configurable. It is not Clarity's actual rate.

## Setup

Requires Python 3.11 or newer.

```bash
cp .env.example .env
make setup
make reset
make test
make lint
```

Put `ANTHROPIC_API_KEY` in `.env`. That file is gitignored. `.env.example` is the template and stays in git with the key left blank. Leave the key empty to run without calling the API. With no `.env`, the database is created at `./data/control_tower.db` and the simulated as-of date is 2026-12-01.
