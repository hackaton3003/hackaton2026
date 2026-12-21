"""run.sqlite schema, copied verbatim from docs/CONTRACT.md §4 (contract v1).

tests/unit/test_schema.py loads the DDL from CONTRACT.md and checks this copy still matches.
"""

CONTRACT_VERSION = 1

DDL = """\
-- contract: run.sqlite v1
CREATE TABLE run_info (
  run_id TEXT PRIMARY KEY,
  contract_version INTEGER NOT NULL DEFAULT 1,
  source TEXT NOT NULL CHECK (source IN ('gmail','fixtures')),
  started_at TEXT NOT NULL,
  finished_at TEXT NOT NULL,
  result TEXT NOT NULL CHECK (result IN ('ok','error')),
  error_code TEXT,            -- e.g. GMAIL_REAUTH, OLLAMA_DOWN, TIMEOUT, INTERNAL
  error_message TEXT,
  model TEXT,
  first_run INTEGER NOT NULL DEFAULT 0,  -- 1 = IN-4 first run, nothing fetched
  pending_count INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE person (
  email TEXT PRIMARY KEY,     -- lower-cased addr-spec; 'unknown@invalid' if unparseable
  display_name_hint TEXT      -- untrusted, hint only (PER-3)
);
CREATE TABLE mail (
  gmail_id TEXT PRIMARY KEY,  -- fixture mode: fixture file stem
  person_email TEXT NOT NULL REFERENCES person(email),
  via_account TEXT,
  attribution_method TEXT NOT NULL CHECK (attribution_method IN ('attached','inline','autoforward','direct')),
  original_sent_at TEXT NOT NULL,
  date_source TEXT NOT NULL CHECK (date_source IN ('header','gmail_internal')),
  week_start TEXT NOT NULL,   -- YYYY-MM-DD, the Sunday (BRN-2)
  internal_date INTEGER,      -- Gmail internalDate ms; NULL in fixture mode
  subject TEXT NOT NULL DEFAULT '',
  raw_path TEXT NOT NULL,     -- eml/<gmail_id>.eml
  headers_text TEXT NOT NULL, -- all headers as received, CRLF-joined (for the disc §8.1)
  body_text TEXT NOT NULL,    -- THE MAIL ITSELF (innermost original text)
  analysis_state TEXT NOT NULL CHECK (analysis_state IN ('analyzed','pending_analysis','failed')),
  style_features TEXT         -- JSON from compute_style() (§5.1); NULL until analyzed
);
CREATE TABLE attachment (
  mail_gmail_id TEXT NOT NULL REFERENCES mail(gmail_id),
  idx INTEGER NOT NULL,       -- 0-based, MIME order
  original_name TEXT NOT NULL,-- sanitized
  mime_declared TEXT,
  mime_sniffed TEXT,
  type_group TEXT NOT NULL CHECK (type_group IN ('Image','Video','PDF','File')),
  size INTEGER NOT NULL,
  sha256 TEXT NOT NULL,
  path TEXT NOT NULL,         -- attachments/<gmail_id>/<idx>
  text_status TEXT NOT NULL CHECK (text_status IN ('read','not_read_too_large','not_read_type','error')),
  PRIMARY KEY (mail_gmail_id, idx)
);
CREATE TABLE analysis (
  mail_gmail_id TEXT PRIMARY KEY REFERENCES mail(gmail_id),
  summary_he TEXT NOT NULL,
  urgency INTEGER NOT NULL CHECK (urgency BETWEEN 0 AND 10),
  urgency_reason_he TEXT NOT NULL,
  threat INTEGER NOT NULL CHECK (threat BETWEEN 0 AND 10),
  threat_reason_he TEXT NOT NULL,
  distress INTEGER NOT NULL CHECK (distress BETWEEN 0 AND 10),
  distress_reason_he TEXT NOT NULL,
  model TEXT NOT NULL,
  analyzed_at TEXT NOT NULL
);
CREATE TABLE keyword_hit (
  mail_gmail_id TEXT NOT NULL REFERENCES mail(gmail_id),
  keyword TEXT NOT NULL,
  PRIMARY KEY (mail_gmail_id, keyword)
);
CREATE TABLE area_hit (       -- only places named in the mail; profile fallback is computed in the app (AREA-2b)
  mail_gmail_id TEXT NOT NULL REFERENCES mail(gmail_id),
  area_id TEXT NOT NULL,
  alias TEXT NOT NULL,        -- the alias that matched
  PRIMARY KEY (mail_gmail_id, area_id)
);
CREATE TABLE mail_trigger (        -- per-mail importance triggers computed in the VM
  mail_gmail_id TEXT NOT NULL REFERENCES mail(gmail_id),
  type TEXT NOT NULL CHECK (type IN ('threat','urgency','keyword','distress','injection')),
  score INTEGER,              -- for threat/urgency/distress
  keyword TEXT,               -- for keyword
  reason_he TEXT
);
"""
