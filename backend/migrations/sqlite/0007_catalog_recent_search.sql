CREATE INDEX media_items_recent_active
    ON media_items(updated_at DESC, media_id DESC)
    WHERE lifecycle='active';
