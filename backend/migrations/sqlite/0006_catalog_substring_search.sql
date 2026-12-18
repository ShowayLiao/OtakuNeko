INSERT INTO media_titles(
    media_title_id,media_id,title,title_type,language,normalized_title,source,
    source_updated_at,is_primary,created_at,updated_at
)
SELECT
    lower(hex(randomblob(4))) || '-' || lower(hex(randomblob(2))) || '-'
        || lower(hex(randomblob(2))) || '-' || lower(hex(randomblob(2))) || '-'
        || lower(hex(randomblob(6))),
    m.media_id,m.canonical_title,'primary','',lower(m.canonical_title),'local',NULL,
    CASE WHEN EXISTS (
        SELECT 1 FROM media_titles t WHERE t.media_id=m.media_id AND t.is_primary=1
    ) THEN 0 ELSE 1 END,
    m.created_at,m.updated_at
FROM media_items m
WHERE m.visibility='private'
  AND NOT EXISTS (
      SELECT 1 FROM media_titles t
      WHERE t.media_id=m.media_id AND t.title=m.canonical_title
        AND t.normalized_title=lower(m.canonical_title)
  );

CREATE VIRTUAL TABLE media_title_search USING fts5(
    media_id UNINDEXED,
    normalized_title,
    content='media_titles',
    tokenize='trigram'
);

INSERT INTO media_title_search(media_title_search) VALUES('rebuild');
