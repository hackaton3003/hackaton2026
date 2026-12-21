-- contract: app.sqlite migration 002
CREATE TABLE important_trigger_new (mail_gmail_id TEXT NOT NULL REFERENCES mail(gmail_id),
  type TEXT NOT NULL CHECK (type IN ('threat','urgency','keyword','distress','style','injection')),
  score INTEGER, keyword TEXT, reason_he TEXT, signals_json TEXT);   -- keyword = family id for 'injection'
INSERT INTO important_trigger_new SELECT mail_gmail_id, type, score, keyword, reason_he, signals_json FROM important_trigger;
DROP TABLE important_trigger;
ALTER TABLE important_trigger_new RENAME TO important_trigger;
