"""Local-first SQLite WAL state store for cbam-compile."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from cbam_compile.models import CBAMRecordV1, InstallationProvenance

STATE_DB_FILENAME = "cbam_state.sqlite"


class CBAMStateStore:
    """SQLite WAL-backed local store for ingested customs declarations, MTC traces, and O3CI data."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS workspace_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS ingested_files (
                    file_sha256 TEXT PRIMARY KEY,
                    filename TEXT NOT NULL,
                    source_format TEXT NOT NULL,
                    row_count INTEGER NOT NULL,
                    ingested_at_utc TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS cbam_records (
                    record_id TEXT PRIMARY KEY,
                    mrn TEXT NOT NULL,
                    item_number INTEGER NOT NULL,
                    eori TEXT NOT NULL,
                    reporting_year INTEGER NOT NULL,
                    quarter TEXT NOT NULL,
                    cn_code_8 TEXT NOT NULL,
                    country_of_origin TEXT NOT NULL,
                    supplier_name TEXT NOT NULL,
                    net_mass_tonnes REAL NOT NULL,
                    customs_procedure TEXT NOT NULL,
                    counts_toward_50t_cliff INTEGER NOT NULL,
                    record_json TEXT NOT NULL,
                    updated_at_utc TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS o3ci_summaries (
                    cluster_key TEXT PRIMARY KEY,
                    o3ci_installation_id TEXT NOT NULL,
                    works_name TEXT NOT NULL,
                    country_of_origin TEXT NOT NULL,
                    cn_code_8 TEXT NOT NULL,
                    actual_direct_see REAL NOT NULL,
                    actual_indirect_see REAL NOT NULL,
                    verifier_accreditation_id TEXT NOT NULL,
                    verification_opinion TEXT NOT NULL,
                    standalone_finishing_lt_20mw INTEGER NOT NULL DEFAULT 0,
                    raw_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS mtc_traces (
                    cluster_key TEXT PRIMARY KEY,
                    mtc_sha256 TEXT NOT NULL,
                    provenance_json TEXT NOT NULL,
                    traced_at_utc TEXT NOT NULL
                );
                """
            )
            conn.commit()

    def set_meta(self, key: str, value: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO workspace_meta (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
            conn.commit()

    def get_meta(self, key: str, default: Optional[str] = None) -> Optional[str]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value FROM workspace_meta WHERE key = ?", (key,)
            ).fetchone()
        return row["value"] if row else default

    def is_file_ingested(self, file_sha256: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM ingested_files WHERE file_sha256 = ?", (file_sha256,)
            ).fetchone()
        return row is not None

    def mark_file_ingested(
        self, file_sha256: str, filename: str, source_format: str, row_count: int
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO ingested_files "
                "(file_sha256, filename, source_format, row_count, ingested_at_utc) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    file_sha256,
                    filename,
                    source_format,
                    row_count,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
            conn.commit()

    def upsert_record(self, record: CBAMRecordV1) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO cbam_records (
                    record_id, mrn, item_number, eori, reporting_year, quarter,
                    cn_code_8, country_of_origin, supplier_name, net_mass_tonnes,
                    customs_procedure, counts_toward_50t_cliff, record_json, updated_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(record_id) DO UPDATE SET
                    record_json = excluded.record_json,
                    updated_at_utc = excluded.updated_at_utc
                """,
                (
                    record.record_id,
                    record.customs_event.mrn,
                    record.customs_event.item_number,
                    record.declarant.eori,
                    record.customs_event.reporting_year,
                    record.customs_event.quarter,
                    record.customs_event.cn_code_8,
                    record.customs_event.country_of_origin,
                    record.customs_event.supplier_name,
                    record.customs_event.net_mass_tonnes,
                    record.customs_event.customs_procedure.value,
                    1 if record.customs_event.counts_toward_50t_cliff else 0,
                    record.model_dump_json(),
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
            conn.commit()

    def load_records(self, reporting_year: Optional[int] = None) -> list[CBAMRecordV1]:
        query = "SELECT record_json FROM cbam_records"
        params: tuple[object, ...] = ()
        if reporting_year is not None:
            query += " WHERE reporting_year = ?"
            params = (reporting_year,)
        query += " ORDER BY reporting_year, quarter, mrn, item_number"
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [CBAMRecordV1.model_validate_json(r["record_json"]) for r in rows]

    def upsert_o3ci_summary(self, entry: dict) -> None:
        cluster_key = f"{entry['supplier_name']}|{entry['cn_code_8']}|{entry['country_of_origin'].upper()}"
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO o3ci_summaries (
                    cluster_key, o3ci_installation_id, works_name, country_of_origin,
                    cn_code_8, actual_direct_see, actual_indirect_see,
                    verifier_accreditation_id, verification_opinion,
                    standalone_finishing_lt_20mw, raw_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(cluster_key) DO UPDATE SET
                    actual_direct_see = excluded.actual_direct_see,
                    actual_indirect_see = excluded.actual_indirect_see,
                    verifier_accreditation_id = excluded.verifier_accreditation_id,
                    verification_opinion = excluded.verification_opinion,
                    standalone_finishing_lt_20mw = excluded.standalone_finishing_lt_20mw,
                    raw_json = excluded.raw_json
                """,
                (
                    cluster_key,
                    entry["o3ci_installation_id"],
                    entry["works_name"],
                    entry["country_of_origin"].upper(),
                    entry["cn_code_8"],
                    float(entry["actual_direct_see"]),
                    float(entry.get("actual_indirect_see", 0.0)),
                    entry["verifier_accreditation_id"],
                    entry.get("verification_opinion", "SATISFACTORY"),
                    1 if entry.get("standalone_finishing_lt_20mw", False) else 0,
                    json.dumps(entry),
                ),
            )
            conn.commit()

    def load_o3ci_summaries(self) -> dict[str, dict]:
        with self._connect() as conn:
            rows = conn.execute("SELECT cluster_key, raw_json FROM o3ci_summaries").fetchall()
        return {r["cluster_key"]: json.loads(r["raw_json"]) for r in rows}

    def save_mtc_trace(self, cluster_key: str, provenance: InstallationProvenance) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO mtc_traces (cluster_key, mtc_sha256, provenance_json, traced_at_utc)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(cluster_key) DO UPDATE SET
                    mtc_sha256 = excluded.mtc_sha256,
                    provenance_json = excluded.provenance_json,
                    traced_at_utc = excluded.traced_at_utc
                """,
                (
                    cluster_key,
                    provenance.mtc_evidence_sha256 or "",
                    provenance.model_dump_json(),
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
            conn.commit()

    def load_mtc_traces(self) -> dict[str, InstallationProvenance]:
        with self._connect() as conn:
            rows = conn.execute("SELECT cluster_key, provenance_json FROM mtc_traces").fetchall()
        return {
            r["cluster_key"]: InstallationProvenance.model_validate_json(r["provenance_json"])
            for r in rows
        }
