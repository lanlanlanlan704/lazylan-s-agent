# 旧知识库升级回归：已有文件在首次检索时补齐字段，空库检索不建表。

import sqlite3

from app.agent.knowledge import files_store
from app.database import database_url


def test_first_lookup_migrates_legacy_files_without_losing_records():
    connection = sqlite3.connect(database_url().removeprefix("sqlite:///"))
    try:
        connection.executescript("""
            CREATE TABLE knowledge_files (
                doc_id TEXT PRIMARY KEY, title TEXT NOT NULL,
                filename TEXT NOT NULL, source_type TEXT NOT NULL,
                stored_path TEXT NOT NULL, content_hash TEXT NOT NULL UNIQUE,
                roles TEXT NOT NULL, department_id TEXT NOT NULL DEFAULT '',
                sections TEXT NOT NULL, status TEXT NOT NULL,
                chunk_count INTEGER NOT NULL, size INTEGER NOT NULL,
                parser_version INTEGER NOT NULL, created_at FLOAT NOT NULL,
                updated_at FLOAT NOT NULL
            );
            INSERT INTO knowledge_files VALUES (
                'file-legacy', '旧资料', 'old.txt', 'txt', 'old.txt',
                'legacy-hash', '["student"]', '', '[]', 'indexed', 1, 20, 1, 1, 1
            );
        """)
        connection.commit()
    finally:
        connection.close()

    records = files_store.visible_records("student")

    assert len(records) == 1
    assert records[0]["doc_id"] == "file-legacy"
    assert records[0]["doc_group_id"] == "grp-file-legacy"
    assert records[0]["roles"] == ["student"]
    assert records[0]["lifecycle_status"] == "published"
    assert files_store.visible_records("visitor") == []


def test_lookup_does_not_create_file_table_in_empty_database():
    assert files_store.visible_records("student") == []
    assert not files_store.table_exists()
