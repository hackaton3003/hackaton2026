-- contract: app.sqlite v1
CREATE TABLE run (run_id TEXT PRIMARY KEY, ingested_at TEXT NOT NULL, source TEXT NOT NULL, result TEXT NOT NULL,
  error_code TEXT, error_message TEXT, pending_count INTEGER NOT NULL DEFAULT 0, first_run INTEGER NOT NULL DEFAULT 0);
CREATE TABLE person (email TEXT PRIMARY KEY, name TEXT, display_name_hint TEXT,
  current_area_id TEXT REFERENCES area(id), notes_he TEXT CHECK (notes_he IS NULL OR length(notes_he) <= 500),
  first_seen_at TEXT NOT NULL);
CREATE TABLE mail (gmail_id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES run(run_id),
  person_email TEXT NOT NULL REFERENCES person(email), via_account TEXT, attribution_method TEXT NOT NULL,
  original_sent_at TEXT NOT NULL, date_source TEXT NOT NULL, week_start TEXT NOT NULL, internal_date INTEGER,
  subject TEXT NOT NULL, raw_path TEXT NOT NULL,          -- absolute: $DATA/runs/<run_id>/eml/<id>.eml
  headers_text TEXT NOT NULL, body_text TEXT NOT NULL, analysis_state TEXT NOT NULL, style_features TEXT,
  ingested_at TEXT NOT NULL);
CREATE INDEX mail_person_week ON mail(person_email, week_start);
CREATE TABLE attachment (mail_gmail_id TEXT NOT NULL REFERENCES mail(gmail_id), idx INTEGER NOT NULL,
  original_name TEXT NOT NULL, mime_declared TEXT, mime_sniffed TEXT, type_group TEXT NOT NULL, size INTEGER NOT NULL,
  sha256 TEXT NOT NULL, path TEXT NOT NULL,               -- absolute
  text_status TEXT NOT NULL, PRIMARY KEY (mail_gmail_id, idx));
CREATE TABLE analysis (mail_gmail_id TEXT PRIMARY KEY REFERENCES mail(gmail_id), summary_he TEXT NOT NULL,
  urgency INTEGER NOT NULL, urgency_reason_he TEXT NOT NULL, threat INTEGER NOT NULL, threat_reason_he TEXT NOT NULL,
  distress INTEGER NOT NULL, distress_reason_he TEXT NOT NULL, model TEXT NOT NULL, analyzed_at TEXT NOT NULL);
CREATE TABLE keyword (keyword TEXT PRIMARY KEY);
CREATE TABLE keyword_hit (mail_gmail_id TEXT NOT NULL REFERENCES mail(gmail_id), keyword TEXT NOT NULL,
  PRIMARY KEY (mail_gmail_id, keyword));
CREATE TABLE important (mail_gmail_id TEXT PRIMARY KEY REFERENCES mail(gmail_id), first_triggered_at TEXT NOT NULL,
  handled_at TEXT);
CREATE TABLE important_trigger (mail_gmail_id TEXT NOT NULL REFERENCES mail(gmail_id),
  type TEXT NOT NULL CHECK (type IN ('threat','urgency','keyword','distress','style')),
  score INTEGER, keyword TEXT, reason_he TEXT, signals_json TEXT);   -- signals_json only for 'style'
CREATE TABLE disc (id INTEGER PRIMARY KEY, label TEXT NOT NULL, person_email TEXT NOT NULL REFERENCES person(email),
  week_start TEXT NOT NULL, status TEXT NOT NULL CHECK (status IN ('ok','bad')), burned_at TEXT NOT NULL,
  iso_sha256 TEXT, error TEXT);
CREATE TABLE disc_mail (disc_id INTEGER NOT NULL REFERENCES disc(id), mail_gmail_id TEXT NOT NULL REFERENCES mail(gmail_id),
  PRIMARY KEY (disc_id, mail_gmail_id));
CREATE TABLE area (id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE area_alias (area_id TEXT NOT NULL REFERENCES area(id) ON DELETE CASCADE, alias TEXT NOT NULL,
  PRIMARY KEY (area_id, alias));
CREATE TABLE area_hit (mail_gmail_id TEXT NOT NULL REFERENCES mail(gmail_id), area_id TEXT NOT NULL, alias TEXT NOT NULL,
  PRIMARY KEY (mail_gmail_id, area_id));
CREATE TABLE style_baseline (person_email TEXT NOT NULL REFERENCES person(email), feature TEXT NOT NULL,
  mean REAL NOT NULL, std REAL NOT NULL, n INTEGER NOT NULL, updated_at TEXT NOT NULL,
  PRIMARY KEY (person_email, feature));
CREATE TABLE style_flag (mail_gmail_id TEXT PRIMARY KEY REFERENCES mail(gmail_id),
  person_email TEXT NOT NULL REFERENCES person(email), signals_json TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE incident (id INTEGER PRIMARY KEY, area_id TEXT NOT NULL REFERENCES area(id), started_at TEXT NOT NULL,
  ended_at TEXT NOT NULL, max_threat INTEGER NOT NULL, person_count INTEGER NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE incident_mail (incident_id INTEGER NOT NULL REFERENCES incident(id) ON DELETE CASCADE,
  mail_gmail_id TEXT NOT NULL REFERENCES mail(gmail_id), PRIMARY KEY (incident_id, mail_gmail_id));
CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
