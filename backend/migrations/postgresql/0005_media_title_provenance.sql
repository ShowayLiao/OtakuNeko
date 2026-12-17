ALTER TABLE media_items ADD COLUMN canonical_title_source TEXT NULL
    CHECK(canonical_title_source IS NULL OR char_length(canonical_title_source) BETWEEN 1 AND 64);
ALTER TABLE media_titles ADD COLUMN source_updated_at TIMESTAMPTZ NULL;
ALTER TABLE library_items ADD COLUMN custom_title TEXT NULL
    CHECK(custom_title IS NULL OR char_length(custom_title) BETWEEN 1 AND 512);

UPDATE media_items
SET canonical_title_source = (
    SELECT source FROM media_titles
    WHERE media_titles.media_id = media_items.media_id AND is_primary = TRUE
    ORDER BY source, title LIMIT 1
)
WHERE EXISTS (
    SELECT 1 FROM media_titles
    WHERE media_titles.media_id = media_items.media_id AND is_primary = TRUE
);
UPDATE media_items SET canonical_title_source = 'local'
WHERE canonical_title_source IS NULL AND visibility = 'private';

ALTER TABLE media_titles
    DROP CONSTRAINT media_titles_media_id_title_type_language_title_key;
CREATE UNIQUE INDEX media_titles_source_title_unique
    ON media_titles(media_id, source, title_type, language, title);
DROP INDEX media_titles_one_primary;
CREATE UNIQUE INDEX media_titles_one_primary
    ON media_titles(media_id, source) WHERE is_primary = TRUE;
