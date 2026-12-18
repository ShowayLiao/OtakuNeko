CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public;

INSERT INTO media_titles(
    media_title_id,media_id,title,title_type,language,normalized_title,source,
    source_updated_at,is_primary,created_at,updated_at
)
SELECT
    gen_random_uuid(),m.media_id,m.canonical_title,'primary','',lower(m.canonical_title),
    'local',NULL,
    NOT EXISTS (
        SELECT 1 FROM media_titles t WHERE t.media_id=m.media_id AND t.is_primary
    ),
    m.created_at,m.updated_at
FROM media_items m
WHERE m.visibility='private'
  AND NOT EXISTS (
      SELECT 1 FROM media_titles t
      WHERE t.media_id=m.media_id AND t.title=m.canonical_title
        AND t.normalized_title=lower(m.canonical_title)
  )
ON CONFLICT DO NOTHING;

CREATE INDEX media_titles_normalized_trgm
    ON media_titles USING GIN (normalized_title public.gin_trgm_ops);
