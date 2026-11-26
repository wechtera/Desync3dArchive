"""Raw SQL for services/file_check.py."""

SELECT_VAULT_ROOT = "SELECT value FROM app_settings WHERE key = 'download_root_path';"
SELECT_STORED_FILES = """
    SELECT d.file_id, d.model_id, d.cleaned_filename, d.vault_path, d.staging_path, d.actual_bytes,
        c.source, l.path AS library_path
    FROM downloaded_files d
    LEFT JOIN collections c ON c.id = d.model_id
    LEFT JOIN external_libraries l ON l.id = c.library_id
    ORDER BY d.file_id;
"""
