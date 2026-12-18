-- Library "pinned" is a per-owner UI preference: it only reorders the owner's
-- poster grid and never changes Library membership or catalog data.
ALTER TABLE library_items ADD COLUMN pinned BOOLEAN NOT NULL DEFAULT FALSE;
