-- Bangumi public/account source split (PostgreSQL).
-- Mirrors sqlite/0017_bangumi_source_split.sql.

UPDATE source_settings
SET source_id = 'bangumi.public'
WHERE source_id = 'bangumi.api'
  AND NOT EXISTS (SELECT 1 FROM source_settings WHERE source_id = 'bangumi.public');

DELETE FROM source_settings WHERE source_id = 'bangumi.api';

CREATE TABLE source_connection_tests (
    tenant_id TEXT NOT NULL,
    owner_id UUID NOT NULL,
    source_id TEXT NOT NULL CHECK(char_length(source_id) BETWEEN 1 AND 128),
    state TEXT NOT NULL CHECK(state IN ('success','failed')),
    error_code TEXT NULL CHECK(error_code IS NULL OR char_length(error_code) BETWEEN 1 AND 64),
    message TEXT NULL CHECK(message IS NULL OR char_length(message) BETWEEN 1 AND 512),
    checked_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY(tenant_id, owner_id, source_id),
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
);

ALTER TABLE account_bindings ADD COLUMN profile_json JSONB NULL;

-- Mirrors the sqlite catalog provenance rename: rows already persisted under the
-- old mixed source id move to "bangumi.public" so their priority/freshness keep
-- resolving through the public source instead of the unknown-source fallback.
UPDATE media_titles
SET is_primary = FALSE
WHERE source = 'bangumi.api'
  AND is_primary
  AND EXISTS (
      SELECT 1 FROM media_titles AS public_title
      WHERE public_title.media_id = media_titles.media_id
        AND public_title.source = 'bangumi.public'
        AND public_title.is_primary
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
