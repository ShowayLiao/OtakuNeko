-- Bangumi public/account source split.
--
-- The former mixed source "bangumi.api" becomes "bangumi.public".  The account
-- source is a separate source with its own settings row, so only the public row
-- is renamed here.  Statements are written to be safe to replays so an operator
-- can recover a half-applied state manually.
--
-- source_connection_tests stores the last persisted connection test per owner and
-- source.  "untested"/"testing" are derived on read and never stored.
-- account_bindings gains the persisted Bangumi profile so detail views never need
-- an upstream identity request.

UPDATE source_settings
SET source_id = 'bangumi.public'
WHERE source_id = 'bangumi.api'
  AND NOT EXISTS (SELECT 1 FROM source_settings WHERE source_id = 'bangumi.public');

DELETE FROM source_settings WHERE source_id = 'bangumi.api';

CREATE TABLE source_connection_tests (
    tenant_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    source_id TEXT NOT NULL CHECK(length(source_id) BETWEEN 1 AND 128),
    state TEXT NOT NULL CHECK(state IN ('success','failed')),
    error_code TEXT NULL CHECK(error_code IS NULL OR length(error_code) BETWEEN 1 AND 64),
    message TEXT NULL CHECK(message IS NULL OR length(message) BETWEEN 1 AND 512),
    checked_at TEXT NOT NULL,
    PRIMARY KEY(tenant_id, owner_id, source_id),
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
) STRICT;

ALTER TABLE account_bindings ADD COLUMN profile_json TEXT NULL
    CHECK(profile_json IS NULL OR (json_valid(profile_json) AND json_type(profile_json) = 'object'));

-- Move persisted catalog provenance rows from the old mixed source id to the
-- renamed public source.  Without this the old rows would lose their configured
-- priority/freshness (they would resolve through the unknown-source fallback).
-- A row that already exists for "bangumi.public" wins. The legacy duplicate is
-- dropped before the rename to keep the per-source primary title unique.
UPDATE media_titles
SET is_primary = 0
WHERE source = 'bangumi.api'
  AND is_primary = 1
  AND EXISTS (
      SELECT 1 FROM media_titles AS public_title
      WHERE public_title.media_id = media_titles.media_id
        AND public_title.source = 'bangumi.public'
        AND public_title.is_primary = 1
  );

DELETE FROM media_titles
WHERE source = 'bangumi.api'
  AND EXISTS (
      SELECT 1 FROM media_titles AS public_title
      WHERE public_title.media_id = media_titles.media_id
        AND public_title.source = 'bangumi.public'
        AND public_title.title_type = media_titles.title_type
        AND public_title.language = media_titles.language
        AND public_title.title = media_titles.title
  );

UPDATE media_titles SET source = 'bangumi.public' WHERE source = 'bangumi.api';

DELETE FROM media_source_values
WHERE source_id = 'bangumi.api'
  AND EXISTS (
      SELECT 1 FROM media_source_values AS public_value
      WHERE public_value.media_id = media_source_values.media_id
        AND public_value.source_id = 'bangumi.public'
        AND public_value.field_name = media_source_values.field_name
  );

UPDATE media_source_values SET source_id = 'bangumi.public' WHERE source_id = 'bangumi.api';

DELETE FROM media_ratings
WHERE source_id = 'bangumi.api'
  AND EXISTS (
      SELECT 1 FROM media_ratings AS public_rating
      WHERE public_rating.media_id = media_ratings.media_id
        AND public_rating.source_id = 'bangumi.public'
  );

UPDATE media_ratings SET source_id = 'bangumi.public' WHERE source_id = 'bangumi.api';

DELETE FROM media_images
WHERE source_id = 'bangumi.api'
  AND EXISTS (
      SELECT 1 FROM media_images AS public_image
      WHERE public_image.media_id = media_images.media_id
        AND public_image.source_id = 'bangumi.public'
        AND public_image.image_kind = media_images.image_kind
  );

UPDATE media_images SET source_id = 'bangumi.public' WHERE source_id = 'bangumi.api';

UPDATE media_items
SET canonical_title_source = 'bangumi.public'
WHERE canonical_title_source = 'bangumi.api';
