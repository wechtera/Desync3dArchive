-- Spellings merged into another tag, by Merge on Likely Duplicates or by a Rename onto any tag.
-- Before this a merged spelling was only blocked, so a later scan that brought it in dropped it and
-- the model got neither spelling. Now whatever writes one gets the kept tag instead.
CREATE TABLE tag_merges (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    merged_into TEXT NOT NULL,
    merged_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_tag_merges_name ON tag_merges(name);
CREATE INDEX idx_tag_merges_into ON tag_merges(merged_into);
-- One row per spelling, and the latest merge of it wins. A trigger, not UNIQUE, as 0007 requires.
CREATE TRIGGER tag_merge_replaces_earlier BEFORE INSERT ON tag_merges
BEGIN
    DELETE FROM tag_merges WHERE name = NEW.name;
END;

-- The merges and renames made before this table existed, from the audit log, oldest first so a
-- later one wins. A detail cut short at 4,000 characters isn't valid JSON, and is left out.
INSERT INTO tag_merges (name, merged_into, merged_at)
SELECT name, merged_into, created_at FROM (
    SELECT a.id, spelling.value AS name, json_extract(a.detail, '$.kept') AS merged_into, a.created_at
    FROM audit_log a, json_each(a.detail, '$.merged') spelling
    WHERE a.action = 'tag_merge' AND a.outcome = 'ok' AND json_valid(a.detail)
    UNION ALL
    -- clean_tag's spelling, near enough: a rename's new name was stored as typed.
    SELECT a.id, json_extract(a.detail, '$.tag'),
           replace(lower(trim(json_extract(a.detail, '$.new_name'))), ' ', '-'), a.created_at
    FROM audit_log a
    WHERE a.action = 'tag_rename' AND a.outcome = 'ok' AND json_valid(a.detail)
)
WHERE name IS NOT NULL AND merged_into IS NOT NULL AND name != merged_into
ORDER BY id;

-- A spelling merged into a tag that was itself merged later follows it to the end. The depth cap
-- only stops a loop, which no merge can make.
WITH RECURSIVE chain(id, target, depth) AS (
    SELECT id, merged_into, 0 FROM tag_merges
    UNION ALL
    SELECT chain.id, m.merged_into, chain.depth + 1
    FROM chain JOIN tag_merges m ON m.name = chain.target
    WHERE chain.depth < 50
)
UPDATE tag_merges SET merged_into = (
    SELECT target FROM chain WHERE chain.id = tag_merges.id ORDER BY depth DESC LIMIT 1
);
-- A spelling that's a tag in its own right again, made since on the Tags page, isn't merged.
DELETE FROM tag_merges WHERE name = merged_into OR name IN (SELECT name FROM tags WHERE blocked = 0);

-- 0015's blocks skip a merged spelling, which is blocked too, so the rule below can swap it. The
-- swapped write runs these checks itself, so a kept tag removed from a collection stays off it.
DROP TRIGGER collection_tag_respects_removal;
CREATE TRIGGER collection_tag_respects_removal BEFORE INSERT ON collection_tags
WHEN NOT EXISTS (SELECT 1 FROM tag_merges WHERE name = NEW.tag)
 AND (EXISTS (SELECT 1 FROM removed_tags WHERE collection_id = NEW.model_id AND tag = NEW.tag)
   OR EXISTS (SELECT 1 FROM tags WHERE name = NEW.tag AND blocked = 1))
BEGIN
    SELECT RAISE(IGNORE);
END;
DROP TRIGGER model_tag_respects_block;
CREATE TRIGGER model_tag_respects_block BEFORE INSERT ON model_tags
WHEN NOT EXISTS (SELECT 1 FROM tag_merges WHERE name = NEW.tag)
 AND EXISTS (SELECT 1 FROM tags WHERE name = NEW.tag AND blocked = 1)
BEGIN
    SELECT RAISE(IGNORE);
END;

-- The tag tables have no unique key, so the swap checks for a copy itself.
CREATE TRIGGER collection_tag_follows_merge BEFORE INSERT ON collection_tags
WHEN EXISTS (SELECT 1 FROM tag_merges WHERE name = NEW.tag)
BEGIN
    INSERT INTO collection_tags (model_id, tag)
    SELECT NEW.model_id, m.merged_into FROM tag_merges m
    WHERE m.name = NEW.tag
      AND NOT EXISTS (SELECT 1 FROM collection_tags c WHERE c.model_id = NEW.model_id AND c.tag = m.merged_into);
    SELECT RAISE(IGNORE);
END;
CREATE TRIGGER model_tag_follows_merge BEFORE INSERT ON model_tags
WHEN EXISTS (SELECT 1 FROM tag_merges WHERE name = NEW.tag)
BEGIN
    INSERT INTO model_tags (model_id, tag)
    SELECT NEW.model_id, m.merged_into FROM tag_merges m
    WHERE m.name = NEW.tag
      AND NOT EXISTS (SELECT 1 FROM model_tags t WHERE t.model_id = NEW.model_id AND t.tag = m.merged_into);
    SELECT RAISE(IGNORE);
END;
