-- contract: app.sqlite migration 003
ALTER TABLE mail ADD COLUMN profile_area_id TEXT REFERENCES area(id);   -- sender's area when first ingested
UPDATE mail SET profile_area_id = (SELECT current_area_id FROM person WHERE person.email = mail.person_email);
