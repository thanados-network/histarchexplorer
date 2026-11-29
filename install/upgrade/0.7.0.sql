-- Deduplicate tng.files before enforcing unique (type, filename)
DELETE FROM tng.files f
USING tng.files dup
WHERE f.type = dup.type
  AND f.filename = dup.filename
  AND f.id > dup.id
  AND NOT EXISTS (
      SELECT 1 FROM tng.file_licenses fl WHERE fl.file_id = f.id)
  AND NOT EXISTS (
      SELECT 1 FROM tng.publications p WHERE p.file_id = f.id);

CREATE UNIQUE INDEX IF NOT EXISTS uq_files_type_filename
    ON tng.files (type, filename);
CREATE INDEX IF NOT EXISTS idx_files_type_active
    ON tng.files (type) WHERE is_active;
CREATE INDEX IF NOT EXISTS idx_entities_class_id
    ON tng.entities (class_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_entities_single_main_project
    ON tng.entities (class_id) WHERE class_id = 5;
CREATE INDEX IF NOT EXISTS idx_links_domain_id
    ON tng.links (domain_id);
CREATE INDEX IF NOT EXISTS idx_links_range_id
    ON tng.links (range_id);
CREATE INDEX IF NOT EXISTS idx_publication_entities_entity_id
    ON tng.publication_entities (entity_id);
CREATE INDEX IF NOT EXISTS idx_publications_file_id
    ON tng.publications (file_id);
