"""Raw SQL for services/tags.py."""

SELECT_TAGS = """
    SELECT t.name,
           (SELECT COUNT(*) FROM collection_tags c WHERE c.tag = t.name)
           + (SELECT COUNT(*) FROM model_tags m WHERE m.tag = t.name) AS uses
    FROM tags t WHERE t.blocked = 0 AND t.name LIKE ? ORDER BY t.name LIMIT ?;
"""
COUNT_TAGS = "SELECT COUNT(*) FROM tags WHERE blocked = 0;"
# The exact tag, then tags starting with the text, then the rest, each most used first.
SELECT_TAG_HINTS = """
    SELECT t.name,
           (SELECT COUNT(*) FROM collection_tags c WHERE c.tag = t.name)
           + (SELECT COUNT(*) FROM model_tags m WHERE m.tag = t.name) AS uses
    FROM tags t WHERE t.blocked = 0 AND t.name LIKE ? ESCAPE '\\'
    ORDER BY CASE WHEN t.name = ? THEN 0 WHEN t.name LIKE ? ESCAPE '\\' THEN 1 ELSE 2 END, uses DESC, t.name
    LIMIT ?;
"""
SELECT_UNBLOCKED_TAGS = "SELECT name FROM tags WHERE blocked = 0;"
COUNT_COLLECTION_TAG_USES = "SELECT tag, COUNT(*) FROM collection_tags GROUP BY tag;"
COUNT_MODEL_TAG_USES = "SELECT tag, COUNT(*) FROM model_tags GROUP BY tag;"
SELECT_SETTING = "SELECT value FROM app_settings WHERE key = ?;"
UPSERT_SETTING = """
    INSERT INTO app_settings (key, value, updated_at) VALUES (?, ?, CURRENT_TIMESTAMP)
    ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = CURRENT_TIMESTAMP;
"""
SELECT_TAG = "SELECT id, blocked FROM tags WHERE name = ?;"
DELETE_TAG_MERGE = "DELETE FROM tag_merges WHERE name = ?;"
INSERT_TAG_MERGE = "INSERT INTO tag_merges (name, merged_into) VALUES (?, ?);"
# Anything merged into the old spelling now follows it to the new one.
REPOINT_TAG_MERGES = "UPDATE tag_merges SET merged_into = ? WHERE merged_into = ?;"
SELECT_TAG_MERGES = "SELECT name, merged_into, merged_at FROM tag_merges ORDER BY merged_into, name;"
SELECT_TAG_MERGE = "SELECT merged_into FROM tag_merges WHERE name = ?;"
# The sweep after an ingestion. DISTINCT, because one item can carry two spellings of one tag.
COPY_MERGED_COLLECTION_TAGS = """
    INSERT INTO collection_tags (model_id, tag)
    SELECT DISTINCT c.model_id, m.merged_into FROM collection_tags c JOIN tag_merges m ON m.name = c.tag
    WHERE NOT EXISTS (SELECT 1 FROM collection_tags k WHERE k.model_id = c.model_id AND k.tag = m.merged_into);
"""
COPY_MERGED_MODEL_TAGS = """
    INSERT INTO model_tags (model_id, tag)
    SELECT DISTINCT t.model_id, m.merged_into FROM model_tags t JOIN tag_merges m ON m.name = t.tag
    WHERE NOT EXISTS (SELECT 1 FROM model_tags k WHERE k.model_id = t.model_id AND k.tag = m.merged_into);
"""
DELETE_MERGED_COLLECTION_TAGS = "DELETE FROM collection_tags WHERE tag IN (SELECT name FROM tag_merges);"
DELETE_MERGED_MODEL_TAGS = "DELETE FROM model_tags WHERE tag IN (SELECT name FROM tag_merges);"
INSERT_TAG = "INSERT INTO tags (name) VALUES (?);"
UNBLOCK_TAG = "UPDATE tags SET blocked = 0 WHERE name = ?;"
BLOCK_TAG = "UPDATE tags SET blocked = 1 WHERE name = ?;"
DELETE_TAG = "DELETE FROM tags WHERE name = ?;"

# Copy then delete, because the search index only follows inserts and deletes on these tables.
COPY_COLLECTION_TAG = "INSERT INTO collection_tags (model_id, tag) SELECT model_id, ? FROM collection_tags WHERE tag = ?;"
COPY_MODEL_TAG = "INSERT INTO model_tags (model_id, tag) SELECT model_id, ? FROM model_tags WHERE tag = ?;"
DELETE_COLLECTION_TAG_EVERYWHERE = "DELETE FROM collection_tags WHERE tag = ?;"
DELETE_MODEL_TAG_EVERYWHERE = "DELETE FROM model_tags WHERE tag = ?;"

INSERT_MODEL_TAG = "INSERT INTO model_tags (model_id, tag) VALUES (?, ?);"
DELETE_MODEL_TAG = "DELETE FROM model_tags WHERE model_id = ? AND tag = ?;"
SELECT_MODEL_COLLECTIONS = "SELECT collection_id FROM model_collections WHERE model_id = ?;"
DELETE_COLLECTION_TAG = "DELETE FROM collection_tags WHERE model_id = ? AND tag = ?;"
INSERT_REMOVED_TAG = "INSERT INTO removed_tags (collection_id, tag) VALUES (?, ?);"
DELETE_REMOVED_TAG = "DELETE FROM removed_tags WHERE collection_id = ? AND tag = ?;"
SELECT_GROUP_MEMBERS = "SELECT model_id FROM model_group_members WHERE group_id = ?;"
SELECT_ALL_USED_TAGS = "SELECT tag FROM collection_tags UNION SELECT tag FROM model_tags;"
SELECT_UNBLOCKED_TAG_NAMES = "SELECT name FROM tags WHERE blocked = 0;"
