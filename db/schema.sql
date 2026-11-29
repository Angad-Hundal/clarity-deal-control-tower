PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE issuers (
  issuer_id        TEXT PRIMARY KEY,
  name             TEXT NOT NULL,
  last_round_price REAL,            -- reference price for premium checks
  last_round_date  TEXT,
  rofr_exercise_history_count INTEGER DEFAULT 0,  -- times issuer exercised in the past
  contact_name     TEXT,
  contact_email    TEXT
);

CREATE TABLE issuer_documents (
  doc_id       TEXT PRIMARY KEY,
  issuer_id    TEXT NOT NULL REFERENCES issuers(issuer_id),
  doc_type     TEXT NOT NULL,        -- 'rofr_agreement','bylaws','amendment','policy'
  effective_date TEXT,
  text_path    TEXT NOT NULL,
  sha256       TEXT NOT NULL
);

CREATE TABLE issuer_rules (
  rules_id     TEXT PRIMARY KEY,
  issuer_id    TEXT NOT NULL REFERENCES issuers(issuer_id),
  version      INTEGER NOT NULL,
  rules_json   TEXT NOT NULL,        -- validated IssuerRules (see 11.2)
  status       TEXT NOT NULL,        -- 'UNVERIFIED','VERIFIED','NEEDS_REVIEW'
  extracted_at TEXT NOT NULL,
  verified_by  TEXT,
  verified_at  TEXT,
  UNIQUE (issuer_id, version)
);

CREATE TABLE deals (
  deal_id        TEXT PRIMARY KEY,
  issuer_id      TEXT NOT NULL REFERENCES issuers(issuer_id),
  buyer_name     TEXT NOT NULL,
  buyer_type     TEXT NOT NULL,      -- 'individual','entity','institutional','fund'
  seller_name    TEXT NOT NULL,
  seller_type    TEXT NOT NULL,
  share_class    TEXT NOT NULL,
  shares         INTEGER NOT NULL,
  price_per_share REAL NOT NULL,
  deal_value     REAL GENERATED ALWAYS AS (shares * price_per_share) VIRTUAL,
  agreed_at      TEXT NOT NULL,
  stage          TEXT NOT NULL,
  stage_entered_at TEXT NOT NULL,
  stn_sent_at    TEXT,
  stn_received_at TEXT,              -- date issuer confirmed/was deemed to receive
  waiver_at      TEXT,
  owner          TEXT,               -- coordinator
  coordinator_notes TEXT
);

CREATE TABLE checklist_items (
  deal_id    TEXT NOT NULL REFERENCES deals(deal_id),
  item_key   TEXT NOT NULL,
  status     TEXT NOT NULL,          -- 'MISSING','RECEIVED','NA'
  received_at TEXT,
  PRIMARY KEY (deal_id, item_key)
);

CREATE TABLE events (                -- every inbound/outbound/internal event
  event_id    TEXT PRIMARY KEY,
  deal_id     TEXT NOT NULL REFERENCES deals(deal_id),
  occurred_at TEXT NOT NULL,
  direction   TEXT NOT NULL,         -- 'INBOUND','OUTBOUND','INTERNAL'
  channel     TEXT NOT NULL,         -- 'email','system','note'
  counterparty_role TEXT,            -- 'issuer','buyer','seller','internal'
  subject     TEXT,
  body        TEXT,
  classification_json TEXT           -- validated EventClassification, or NULL
);

CREATE TABLE flags (
  flag_id     INTEGER PRIMARY KEY AUTOINCREMENT,
  deal_id     TEXT NOT NULL REFERENCES deals(deal_id),
  rule_id     TEXT NOT NULL,         -- 'R01'..'R13'
  severity    TEXT NOT NULL,         -- 'CRITICAL','HIGH','MEDIUM','LOW'
  weight      INTEGER NOT NULL,
  details_json TEXT NOT NULL,        -- numbers/dates that triggered it
  status      TEXT NOT NULL,         -- 'OPEN','RESOLVED','SNOOZED'
  first_seen  TEXT NOT NULL,
  last_seen   TEXT NOT NULL,
  UNIQUE (deal_id, rule_id)
);

CREATE TABLE deal_scores (
  deal_id     TEXT NOT NULL,
  run_id      TEXT NOT NULL,
  as_of       TEXT NOT NULL,
  risk_score  REAL NOT NULL,
  exposure_score REAL NOT NULL,
  priority_score REAL NOT NULL,
  tier        TEXT NOT NULL,
  explanation TEXT,                  -- LLM plain-language reason
  PRIMARY KEY (deal_id, run_id)
);

CREATE TABLE drafts (
  draft_id    INTEGER PRIMARY KEY AUTOINCREMENT,
  deal_id     TEXT NOT NULL REFERENCES deals(deal_id),
  related_flag_rule TEXT,
  recipient_role TEXT NOT NULL,      -- 'issuer','buyer','seller','internal'
  subject     TEXT NOT NULL,
  body        TEXT NOT NULL,
  edited_body TEXT,
  status      TEXT NOT NULL,         -- 'DRAFTED','APPROVED','EDITED_APPROVED','REJECTED','EXPORTED'
  guardrail_report TEXT NOT NULL,    -- JSON of checks passed/failed
  created_at  TEXT NOT NULL,
  decided_by  TEXT,
  decided_at  TEXT,
  reject_reason TEXT
);

CREATE TABLE audit_log (
  seq         INTEGER PRIMARY KEY AUTOINCREMENT,
  ts          TEXT NOT NULL,
  actor       TEXT NOT NULL,         -- 'agent','user:<name>','system'
  action      TEXT NOT NULL,         -- e.g. 'FLAG_RAISED','DRAFT_APPROVED'
  entity_type TEXT NOT NULL,
  entity_id   TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  prev_hash   TEXT NOT NULL,
  hash        TEXT NOT NULL
);

CREATE TABLE llm_cache (
  cache_key   TEXT PRIMARY KEY,      -- sha256(model|prompt_version|input)
  response_json TEXT NOT NULL,
  created_at  TEXT NOT NULL
);

CREATE TABLE runs (
  run_id TEXT PRIMARY KEY, as_of TEXT NOT NULL, started_at TEXT NOT NULL,
  finished_at TEXT, mode TEXT NOT NULL, stats_json TEXT
);

CREATE INDEX idx_events_deal ON events(deal_id, occurred_at);
CREATE INDEX idx_flags_deal ON flags(deal_id, status);
CREATE INDEX idx_audit_entity ON audit_log(entity_type, entity_id);

-- Application code only INSERTs into audit_log. These triggers make that enforceable.
CREATE TRIGGER audit_no_update BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;

CREATE TRIGGER audit_no_delete BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
