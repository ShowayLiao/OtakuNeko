ALTER TABLE media_items ADD COLUMN canonical_title_source TEXT NULL
    CHECK(canonical_title_source IS NULL OR length(canonical_title_source) BETWEEN 1 AND 64);
ALTER TABLE library_items ADD COLUMN custom_title TEXT NULL
    CHECK(custom_title IS NULL OR length(custom_title) BETWEEN 1 AND 512);

UPDATE media_items
SET canonical_title_source = (
    SELECT source FROM media_titles
    WHERE media_titles.media_id = media_items.media_id AND is_primary = 1
    ORDER BY source, title LIMIT 1
)
WHERE EXISTS (
    SELECT 1 FROM media_titles
    WHERE media_titles.media_id = media_items.media_id AND is_primary = 1
);
UPDATE media_items SET canonical_title_source = 'local'
WHERE canonical_title_source IS NULL AND visibility = 'private';

DROP INDEX media_titles_one_primary;
CREATE TABLE media_titles_v0005 (
    media_title_id TEXT PRIMARY KEY CHECK(length(media_title_id) = 36),
    media_id TEXT NOT NULL REFERENCES media_items(media_id),
    title TEXT NOT NULL CHECK(length(title) BETWEEN 1 AND 512),
    title_type TEXT NOT NULL CHECK(title_type IN ('primary','original','translated','alias','short')),
    language TEXT NOT NULL DEFAULT '',
    normalized_title TEXT NOT NULL CHECK(length(normalized_title) BETWEEN 1 AND 1024),
    source TEXT NOT NULL,
    source_updated_at TEXT NULL,
    is_primary INTEGER NOT NULL DEFAULT 0 CHECK(is_primary IN (0,1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(media_id, source, title_type, language, title)
) STRICT;
INSERT INTO media_titles_v0005(
    media_title_id,media_id,title,title_type,language,normalized_title,source,
    source_updated_at,is_primary,created_at,updated_at
)
SELECT media_title_id,media_id,title,title_type,language,normalized_title,source,NULL,
       is_primary,created_at,updated_at
FROM media_titles;
DROP TABLE media_titles;
ALTER TABLE media_titles_v0005 RENAME TO media_titles;
CREATE UNIQUE INDEX media_titles_one_primary
    ON media_titles(media_id, source) WHERE is_primary = 1;
CREATE INDEX media_titles_normalized ON media_titles(normalized_title);
CREATE INDEX media_titles_media ON media_titles(media_id);
