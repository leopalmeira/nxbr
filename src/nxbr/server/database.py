"""Camada de persistência SQLite/libSQL com ledger append-only.

Quando TURSO_DATABASE_URL e TURSO_AUTH_TOKEN estão definidos, usa Turso Cloud.
Sem essas variáveis, mantém SQLite local para desenvolvimento e testes.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Sequence

from ..core.crypto import advance_chain_hash, canonical_json, sha256_hex

MASTER_GENESIS_HASH = sha256_hex(b"NXBR:v1:MASTER_AUDIT_GENESIS")


class _CompatRow(tuple):
    """Adapta linhas do driver libSQL para acesso por índice e por nome."""

    def __new__(cls, values: Sequence[Any], columns: Sequence[str]):
        instance = super().__new__(cls, values)
        instance._columns = tuple(columns)
        return instance

    def __getitem__(self, key):
        if isinstance(key, str):
            try:
                key = self._columns.index(key)
            except ValueError as exc:
                raise IndexError(key) from exc
        return super().__getitem__(key)

    def keys(self) -> tuple[str, ...]:
        return self._columns


class _CompatCursor:
    def __init__(self, cursor):
        self._cursor = cursor

    @property
    def description(self):
        return self._cursor.description

    @property
    def lastrowid(self):
        return self._cursor.lastrowid

    @property
    def rowcount(self):
        return self._cursor.rowcount

    def _row(self, row):
        if row is None:
            return None
        description = self._cursor.description or ()
        columns = [column[0] for column in description]
        return _CompatRow(row, columns)

    def fetchone(self):
        return self._row(self._cursor.fetchone())

    def fetchall(self):
        return [self._row(row) for row in self._cursor.fetchall()]

    def fetchmany(self, size=None):
        rows = self._cursor.fetchmany() if size is None else self._cursor.fetchmany(size)
        return [self._row(row) for row in rows]

    def __iter__(self):
        while True:
            row = self.fetchone()
            if row is None:
                return
            yield row


class _CompatConnection:
    """Pequena camada DB-API para preservar a interface sqlite3 usada pelo NXBR."""

    def __init__(self, connection):
        self._connection = connection

    def execute(self, sql, parameters=()):
        return _CompatCursor(self._connection.execute(sql, parameters))

    def executemany(self, sql, parameters):
        return _CompatCursor(self._connection.executemany(sql, parameters))

    def executescript(self, script: str):
        # O driver remoto não implementa executescript; separar instruções SQL
        # sem quebrar strings, comentários ou blocos terminados por ponto-e-vírgula.
        statement = ""
        for line in script.splitlines(keepends=True):
            statement += line
            if sqlite3.complete_statement(statement):
                sql = statement.strip()
                if sql:
                    self.execute(sql)
                statement = ""
        if statement.strip():
            self.execute(statement.strip())
        return None

    def commit(self):
        return self._connection.commit()

    def rollback(self):
        return self._connection.rollback()

    def close(self):
        return self._connection.close()

    def __getattr__(self, name):
        return getattr(self._connection, name)


class NxBrDatabase:
    """Banco de dados transacional SQLite com WAL, Foreign Keys e trilha imutável."""

    def __init__(self, db_path: str | Path = ":memory:") -> None:
        database_url = os.environ.get("TURSO_DATABASE_URL", "").strip()
        auth_token = os.environ.get("TURSO_AUTH_TOKEN", "").strip()
        if bool(database_url) != bool(auth_token):
            raise RuntimeError(
                "TURSO_DATABASE_URL e TURSO_AUTH_TOKEN devem ser configurados juntos."
            )

        self.is_remote = bool(database_url)
        self.db_path = f"turso:{database_url}" if self.is_remote else str(db_path)
        if self.is_remote:
            try:
                import libsql
            except ImportError as exc:
                raise RuntimeError(
                    "Dependência libsql ausente. Instale libsql-py para conectar ao Turso."
                ) from exc
            raw_connection = libsql.connect(database=database_url, auth_token=auth_token)
            self.conn = _CompatConnection(raw_connection)
        else:
            if self.db_path != ":memory:":
                Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
            self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
            self.conn.row_factory = sqlite3.Row

        self._lock = threading.RLock()
        with self._lock:
            self.conn.execute("PRAGMA foreign_keys = ON;")
            if not self.is_remote and self.db_path != ":memory:":
                self.conn.execute("PRAGMA journal_mode = WAL;")
                self.conn.execute("PRAGMA synchronous = FULL;")
            self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS account_credentials (
                email TEXT PRIMARY KEY COLLATE NOCASE,
                wallet_id TEXT NOT NULL UNIQUE,
                password_salt BLOB NOT NULL,
                password_hash BLOB NOT NULL,
                failed_attempts INTEGER NOT NULL DEFAULT 0,
                locked_until INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL,
                FOREIGN KEY (wallet_id) REFERENCES wallets(wallet_id)
            );
            CREATE INDEX IF NOT EXISTS idx_account_credentials_wallet ON account_credentials(wallet_id);

            CREATE TABLE IF NOT EXISTS wallet_encrypted_backups (
                wallet_id TEXT PRIMARY KEY,
                salt_hex TEXT NOT NULL,
                iv_hex TEXT NOT NULL,
                cipher_b64 TEXT NOT NULL,
                version INTEGER NOT NULL DEFAULT 1,
                updated_at INTEGER NOT NULL,
                FOREIGN KEY (wallet_id) REFERENCES wallets(wallet_id)
            );

            CREATE TABLE IF NOT EXISTS ca_state (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                public_key_hex TEXT NOT NULL,
                private_key_hex TEXT NOT NULL,
                created_at INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS wallets (
                wallet_id TEXT PRIMARY KEY,
                holder_name TEXT NOT NULL,
                document_hash TEXT NOT NULL,
                role TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'ACTIVE',
                active_device_id TEXT NOT NULL UNIQUE,
                active_cert_serial TEXT NOT NULL UNIQUE,
                active_public_key TEXT NOT NULL UNIQUE,
                recovery_secret_hash TEXT NOT NULL,
                server_balance_cents INTEGER NOT NULL DEFAULT 0,
                quarantined_cents INTEGER NOT NULL DEFAULT 0,
                quarantine_release_at INTEGER NOT NULL DEFAULT 0,
                last_sync_at INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS certificates (
                cert_serial TEXT PRIMARY KEY,
                wallet_id TEXT NOT NULL,
                device_id TEXT NOT NULL,
                public_key TEXT NOT NULL,
                cert_json TEXT NOT NULL,
                issued_at INTEGER NOT NULL,
                expires_at INTEGER NOT NULL,
                revoked INTEGER NOT NULL DEFAULT 0,
                revoked_at INTEGER,
                revoke_reason TEXT,
                FOREIGN KEY (wallet_id) REFERENCES wallets(wallet_id)
            );

            CREATE TABLE IF NOT EXISTS crl_history (
                crl_version INTEGER PRIMARY KEY,
                crl_json TEXT NOT NULL,
                issued_at INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS pix_loads (
                load_id TEXT PRIMARY KEY,
                pix_txid TEXT NOT NULL UNIQUE,
                wallet_id TEXT NOT NULL,
                amount_cents INTEGER NOT NULL,
                status TEXT NOT NULL,
                pix_copy_paste TEXT NOT NULL,
                voucher_json TEXT,
                created_at INTEGER NOT NULL,
                confirmed_at INTEGER,
                FOREIGN KEY (wallet_id) REFERENCES wallets(wallet_id)
            );

            CREATE TABLE IF NOT EXISTS test_credit_grants (
                wallet_id TEXT PRIMARY KEY,
                identity_hash TEXT NOT NULL UNIQUE,
                amount_cents INTEGER NOT NULL CHECK(amount_cents > 0),
                load_id TEXT NOT NULL UNIQUE,
                voucher_json TEXT NOT NULL,
                granted_at INTEGER NOT NULL,
                FOREIGN KEY (wallet_id) REFERENCES wallets(wallet_id)
            );

            CREATE TABLE IF NOT EXISTS redeemed_credit_codes (
                code_hash TEXT PRIMARY KEY,
                wallet_id TEXT NOT NULL,
                load_id TEXT NOT NULL UNIQUE,
                amount_cents INTEGER NOT NULL,
                redeemed_at INTEGER NOT NULL,
                FOREIGN KEY (wallet_id) REFERENCES wallets(wallet_id)
            );

            CREATE TABLE IF NOT EXISTS available_credit_codes (
                code_hash TEXT PRIMARY KEY,
                amount_cents INTEGER NOT NULL CHECK(amount_cents > 0),
                created_at INTEGER NOT NULL
            );

            -- Código de teste inserido uma única vez no banco; após o resgate,
            -- a linha é removida e a tabela redeemed_credit_codes impede reuso.
            INSERT OR IGNORE INTO available_credit_codes (code_hash, amount_cents, created_at)
            SELECT '58a3d54f8c961f3069923870ffa6461072b11c635c95c50564a1d81b65b59f5e',
                   100000000, CAST(strftime('%s','now') AS INTEGER)
            WHERE NOT EXISTS (
                SELECT 1 FROM redeemed_credit_codes
                WHERE code_hash = '58a3d54f8c961f3069923870ffa6461072b11c635c95c50564a1d81b65b59f5e'
            );

            CREATE TABLE IF NOT EXISTS pix_withdrawals (
                withdraw_id TEXT PRIMARY KEY,
                wallet_id TEXT NOT NULL,
                pix_key TEXT NOT NULL,
                gross_cents INTEGER NOT NULL,
                fee_cents INTEGER NOT NULL,
                net_cents INTEGER NOT NULL,
                status TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                FOREIGN KEY (wallet_id) REFERENCES wallets(wallet_id)
            );

            CREATE TABLE IF NOT EXISTS settled_transactions (
                tx_id TEXT PRIMARY KEY,
                charge_id TEXT NOT NULL,
                sender_id TEXT NOT NULL,
                receiver_id TEXT NOT NULL,
                amount_cents INTEGER NOT NULL,
                seq_counter INTEGER NOT NULL,
                prev_tx_hash TEXT NOT NULL,
                short_code TEXT NOT NULL,
                tx_timestamp INTEGER NOT NULL,
                token_json TEXT NOT NULL,
                sender_synced INTEGER NOT NULL DEFAULT 0,
                receiver_synced INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'SETTLED',
                first_seen_at INTEGER NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_tx_sender_seq
                ON settled_transactions(sender_id, seq_counter);

            CREATE TABLE IF NOT EXISTS visual_objects (
                object_id TEXT PRIMARY KEY,
                creator_wallet_id TEXT NOT NULL,
                balance_cents INTEGER NOT NULL CHECK(balance_cents >= 0),
                status TEXT NOT NULL DEFAULT 'ACTIVE',
                fingerprint_json TEXT NOT NULL,
                image_b64 TEXT NOT NULL DEFAULT '',
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                FOREIGN KEY (creator_wallet_id) REFERENCES wallets(wallet_id)
            );

            CREATE INDEX IF NOT EXISTS idx_visual_objects_status
                ON visual_objects(status, balance_cents);

            CREATE TABLE IF NOT EXISTS network_fee_pool (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                balance_cents INTEGER NOT NULL DEFAULT 0,
                updated_at INTEGER NOT NULL DEFAULT 0
            );
            INSERT OR IGNORE INTO network_fee_pool (id, balance_cents, updated_at) VALUES (1, 0, 0);

            CREATE TABLE IF NOT EXISTS visual_transactions (
                tx_id TEXT PRIMARY KEY,
                object_id TEXT NOT NULL,
                seller_wallet_id TEXT NOT NULL,
                amount_cents INTEGER NOT NULL CHECK(amount_cents > 0),
                remaining_cents INTEGER NOT NULL CHECK(remaining_cents >= 0),
                anchors_matched INTEGER NOT NULL,
                features_matched INTEGER NOT NULL,
                created_at INTEGER NOT NULL,
                FOREIGN KEY (object_id) REFERENCES visual_objects(object_id),
                FOREIGN KEY (seller_wallet_id) REFERENCES wallets(wallet_id)
            );

            CREATE TABLE IF NOT EXISTS visual_api_nonces (
                nonce TEXT PRIMARY KEY,
                wallet_id TEXT NOT NULL,
                action TEXT NOT NULL,
                created_at INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS used_sync_nonces (
                sync_nonce TEXT PRIMARY KEY,
                wallet_id TEXT NOT NULL,
                used_at INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS fraud_proofs (
                proof_id TEXT PRIMARY KEY,
                fraud_type TEXT NOT NULL,
                wallet_id TEXT NOT NULL,
                device_id TEXT NOT NULL,
                detected_at INTEGER NOT NULL,
                proof_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS audit_ledger (
                seq_id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_type TEXT NOT NULL,
                wallet_id TEXT NOT NULL,
                ref_id TEXT NOT NULL,
                amount_cents INTEGER NOT NULL,
                details_json TEXT NOT NULL,
                prev_audit_hash TEXT NOT NULL,
                audit_hash TEXT NOT NULL,
                created_at INTEGER NOT NULL
            );
            """
        )
        # Migração segura para bancos criados antes do armazenamento da fotografia original.
        visual_columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(visual_objects)").fetchall()}
        if "image_b64" not in visual_columns:
            self.conn.execute("ALTER TABLE visual_objects ADD COLUMN image_b64 TEXT NOT NULL DEFAULT ''")
        visual_tx_columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(visual_transactions)").fetchall()}
        if "buyer_wallet_id" not in visual_tx_columns:
            self.conn.execute("ALTER TABLE visual_transactions ADD COLUMN buyer_wallet_id TEXT")
        if "refunded_cents" not in visual_tx_columns:
            self.conn.execute("ALTER TABLE visual_transactions ADD COLUMN refunded_cents INTEGER NOT NULL DEFAULT 0")
        settled_columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(settled_transactions)").fetchall()}
        if "refunded_cents" not in settled_columns:
            self.conn.execute("ALTER TABLE settled_transactions ADD COLUMN refunded_cents INTEGER NOT NULL DEFAULT 0")

        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS wallet_transfers (
                transfer_id TEXT PRIMARY KEY,
                sender_wallet_id TEXT NOT NULL,
                receiver_wallet_id TEXT NOT NULL,
                amount_cents INTEGER NOT NULL CHECK(amount_cents > 0),
                created_at INTEGER NOT NULL,
                FOREIGN KEY(sender_wallet_id) REFERENCES wallets(wallet_id),
                FOREIGN KEY(receiver_wallet_id) REFERENCES wallets(wallet_id)
            );

            CREATE TABLE IF NOT EXISTS wallet_refunds (
                refund_id TEXT PRIMARY KEY,
                original_transaction_id TEXT NOT NULL,
                original_transaction_type TEXT NOT NULL,
                sender_wallet_id TEXT NOT NULL,
                receiver_wallet_id TEXT NOT NULL,
                amount_cents INTEGER NOT NULL CHECK(amount_cents > 0),
                created_at INTEGER NOT NULL,
                FOREIGN KEY(sender_wallet_id) REFERENCES wallets(wallet_id),
                FOREIGN KEY(receiver_wallet_id) REFERENCES wallets(wallet_id)
            );

            CREATE TABLE IF NOT EXISTS wallet_numeric_codes (
                numeric_code TEXT PRIMARY KEY CHECK(length(numeric_code) = 10),
                wallet_id TEXT NOT NULL UNIQUE,
                created_at INTEGER NOT NULL,
                FOREIGN KEY(wallet_id) REFERENCES wallets(wallet_id)
            );
            CREATE INDEX IF NOT EXISTS idx_wallet_numeric_codes_wallet
                ON wallet_numeric_codes(wallet_id);
        """)
        transfer_columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(wallet_transfers)").fetchall()}
        if "refunded_cents" not in transfer_columns:
            self.conn.execute("ALTER TABLE wallet_transfers ADD COLUMN refunded_cents INTEGER NOT NULL DEFAULT 0")
        self.conn.commit()

    def append_audit(
        self,
        *,
        event_type: str,
        wallet_id: str,
        ref_id: str,
        amount_cents: int,
        details: dict[str, Any],
        now: int | None = None,
    ) -> str:
        """Adiciona registro imutável encadeado ao Ledger Mestre de Auditoria."""
        ts = int(time.time()) if now is None else int(now)
        row = self.conn.execute(
            "SELECT audit_hash FROM audit_ledger ORDER BY seq_id DESC LIMIT 1"
        ).fetchone()
        prev_hash = row["audit_hash"] if row else MASTER_GENESIS_HASH
        details_str = canonical_json(details).decode("utf-8")
        event_material = canonical_json(
            {
                "event_type": event_type,
                "wallet_id": wallet_id,
                "ref_id": ref_id,
                "amount_cents": amount_cents,
                "details": details,
                "created_at": ts,
            }
        )
        ev_hash = sha256_hex(event_material)
        audit_hash = advance_chain_hash(prev_hash, event_type, ev_hash)
        self.conn.execute(
            """
            INSERT INTO audit_ledger
                (event_type, wallet_id, ref_id, amount_cents, details_json, prev_audit_hash, audit_hash, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event_type,
                wallet_id,
                ref_id,
                amount_cents,
                details_str,
                prev_hash,
                audit_hash,
                ts,
            ),
        )
        return audit_hash

    def verify_audit_ledger_integrity(self) -> tuple[bool, int]:
        """Recomputa toda a hash-chain de auditoria para garantir ausência de adulteração."""
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM audit_ledger ORDER BY seq_id ASC"
            ).fetchall()
            expected_prev = MASTER_GENESIS_HASH
            for row in rows:
                if row["prev_audit_hash"] != expected_prev:
                    return False, len(rows)
                details = json.loads(row["details_json"])
                ev_hash = sha256_hex(
                    canonical_json(
                        {
                            "event_type": row["event_type"],
                            "wallet_id": row["wallet_id"],
                            "ref_id": row["ref_id"],
                            "amount_cents": row["amount_cents"],
                            "details": details,
                            "created_at": row["created_at"],
                        }
                    )
                )
                recomputed = advance_chain_hash(expected_prev, row["event_type"], ev_hash)
                if recomputed != row["audit_hash"]:
                    return False, len(rows)
                expected_prev = recomputed
            return True, len(rows)

    def close(self) -> None:
        with self._lock:
            self.conn.close()
