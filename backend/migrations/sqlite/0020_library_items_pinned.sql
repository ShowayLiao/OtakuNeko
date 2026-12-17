-- Library "pinned" is a per-owner UI preference: it only reorders the owner's
-- poster grid and never changes Library membership or catalog data.
ALTER TABLE library_items ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0
    CHECK(pinned IN (0,1));
