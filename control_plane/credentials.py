"""连接器凭据加密存储与访问控制（PC-5-03 / ADR 0001 Q12 / ADR 0002 B6）。

设计约束：
- 只使用 Python 标准库，不新增运行时依赖：PBKDF2-HMAC-SHA256 派生加密/MAC 密钥，
  HMAC-SHA256 CTR 生成密钥流，HMAC-SHA256 做 encrypt-then-MAC 完整性校验；
- 主密钥来自环境变量 ``CDM_UNS_MASTER_KEY``、``CDM_UNS_MASTER_KEY_FILE`` 或
  运行时目录下的 ``security/master.key``（权限 0600）；主密钥缺失/无效时失败关闭；
- 账本只保存密文信封和元数据，审计、列表、错误响应与日志都不返回明文或密文。
"""

from __future__ import annotations

import base64
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
from typing import Any

from ledger.audit import write_audit_record

MASTER_KEY_ENV = "CDM_UNS_MASTER_KEY"
MASTER_KEY_FILE_ENV = "CDM_UNS_MASTER_KEY_FILE"
_ENVELOPE_VERSION = "v1"
_KDF_ITERATIONS = 120_000


class CredentialError(Exception):
    """凭据保护失败时抛出的可控错误（不含明文）。"""

    def __init__(self, code: str, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii")


def _b64d(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def encode_master_key(raw: bytes) -> str:
    if len(raw) != 32:
        raise CredentialError("E_CREDENTIAL_MASTER_KEY_INVALID", "主密钥必须为 32 字节")
    return _b64e(raw)


def generate_master_key(path: Path | str) -> dict[str, Any]:
    """生成 32 字节随机主密钥并写入 0600 文件；已存在则返回已有密钥信息。"""
    key_path = Path(path)
    key_path.parent.mkdir(parents=True, exist_ok=True)
    if key_path.exists():
        key, fingerprint = load_master_key(key_path)
        return {"path": str(key_path), "generated": False, "fingerprint": fingerprint}
    raw = secrets.token_bytes(32)
    tmp = key_path.with_suffix(key_path.suffix + ".tmp")
    tmp.write_text(encode_master_key(raw) + "\n", encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, key_path)
    try:
        os.chmod(key_path, 0o600)
    except OSError:
        pass
    return {
        "path": str(key_path),
        "generated": True,
        "fingerprint": hashlib.sha256(raw).hexdigest()[:16],
    }


def _decode_key_text(text: str) -> bytes:
    value = text.strip()
    if not value:
        raise CredentialError("E_CREDENTIAL_MASTER_KEY_INVALID", "主密钥为空")
    if len(value) == 64:
        try:
            raw = bytes.fromhex(value)
            if len(raw) == 32:
                return raw
        except ValueError:
            pass
    try:
        raw = _b64d(value)
    except Exception as exc:  # noqa: BLE001
        raise CredentialError("E_CREDENTIAL_MASTER_KEY_INVALID", "主密钥编码格式无效") from exc
    if len(raw) != 32:
        raise CredentialError("E_CREDENTIAL_MASTER_KEY_INVALID", "主密钥必须解码为 32 字节")
    return raw


def load_master_key(path: Path | str | None = None) -> tuple[bytes, str]:
    """按环境变量优先顺序加载主密钥，返回 (密钥字节, 指纹)。"""
    env_value = os.environ.get(MASTER_KEY_ENV)
    if env_value is not None and env_value.strip():
        raw = _decode_key_text(env_value)
        return raw, hashlib.sha256(raw).hexdigest()[:16]
    env_file = os.environ.get(MASTER_KEY_FILE_ENV)
    candidate = Path(env_file) if env_file and env_file.strip() else (Path(path) if path else None)
    if candidate is None:
        raise CredentialError("E_CREDENTIAL_MASTER_KEY_MISSING", "未配置凭据主密钥文件", status_code=503)
    if not candidate.exists():
        raise CredentialError(
            "E_CREDENTIAL_MASTER_KEY_MISSING",
            f"凭据主密钥文件不存在：{candidate}",
            status_code=503,
        )
    raw = _decode_key_text(candidate.read_text(encoding="utf-8"))
    return raw, hashlib.sha256(raw).hexdigest()[:16]


def master_key_fingerprint(path: Path | str | None = None) -> str:
    _raw, fingerprint = load_master_key(path)
    return fingerprint


def _derive_keys(master_key: bytes, salt: bytes) -> tuple[bytes, bytes]:
    material = hashlib.pbkdf2_hmac("sha256", master_key, salt, _KDF_ITERATIONS, dklen=64)
    return material[:32], material[32:]


def _keystream(enc_key: bytes, salt: bytes, nonce: bytes, length: int) -> bytes:
    chunks: list[bytes] = []
    counter = 0
    while sum(len(item) for item in chunks) < length:
        chunks.append(
            hmac.new(
                enc_key,
                b"cdm-uns-cred-v1|" + salt + nonce + counter.to_bytes(4, "big"),
                hashlib.sha256,
            ).digest()
        )
        counter += 1
    return b"".join(chunks)[:length]


def encrypt_secret(master_key: bytes, secret: dict[str, Any]) -> str:
    plaintext = json.dumps(secret, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    salt = os.urandom(16)
    nonce = os.urandom(16)
    enc_key, mac_key = _derive_keys(master_key, salt)
    stream = _keystream(enc_key, salt, nonce, len(plaintext))
    ciphertext = bytes(a ^ b for a, b in zip(plaintext, stream))
    tag = hmac.new(mac_key, b"v1|" + salt + nonce + ciphertext, hashlib.sha256).digest()
    return "$".join([
        _ENVELOPE_VERSION,
        _b64e(salt),
        _b64e(nonce),
        _b64e(ciphertext),
        _b64e(tag),
    ])


def decrypt_secret(master_key: bytes, envelope: str) -> dict[str, Any]:
    parts = str(envelope).split("$")
    if len(parts) != 5 or parts[0] != _ENVELOPE_VERSION:
        raise CredentialError("E_CREDENTIAL_DECRYPT_FAILED", "凭据密文信封格式无效")
    try:
        salt = _b64d(parts[1])
        nonce = _b64d(parts[2])
        ciphertext = _b64d(parts[3])
        tag = _b64d(parts[4])
        enc_key, mac_key = _derive_keys(master_key, salt)
        expected = hmac.new(mac_key, b"v1|" + salt + nonce + ciphertext, hashlib.sha256).digest()
        if not hmac.compare_digest(tag, expected):
            raise CredentialError("E_CREDENTIAL_DECRYPT_FAILED", "凭据完整性校验失败或主密钥不匹配")
        stream = _keystream(enc_key, salt, nonce, len(ciphertext))
        plaintext = bytes(a ^ b for a, b in zip(ciphertext, stream))
        decoded = json.loads(plaintext.decode("utf-8"))
        if not isinstance(decoded, dict):
            raise CredentialError("E_CREDENTIAL_DECRYPT_FAILED", "凭据明文不是 JSON 对象")
        return decoded
    except CredentialError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise CredentialError("E_CREDENTIAL_DECRYPT_FAILED", "凭据解密失败") from exc


class CredentialVault:
    """账本内的连接器凭据保险库；对外只返回元数据。"""

    def __init__(self, ledger: Any, *, master_key_path: Path | str | None = None) -> None:
        self.ledger = ledger
        default_path = Path(ledger.db_path).resolve().parent / "security" / "master.key"
        self.master_key_path = Path(master_key_path) if master_key_path else default_path

    def _key(self) -> tuple[bytes, str]:
        return load_master_key(self.master_key_path)

    @staticmethod
    def _metadata(row: Any) -> dict[str, Any]:
        keys = set(row.keys())
        return {
            "credentialId": row["credential_id"],
            "connectorId": row["connector_id"],
            "systemKind": row["system_kind"],
            "credentialType": row["credential_type"],
            "label": row["label"],
            "status": row["status"],
            "expiresAt": row["expires_at"],
            "keyFingerprint": row["key_fingerprint"],
            "createdBy": row["created_by"],
            "createdAt": row["created_at"],
            "updatedBy": row["updated_by"],
            "updatedAt": row["updated_at"],
            "revokedBy": row["revoked_by"] if "revoked_by" in keys else None,
            "revokedAt": row["revoked_at"] if "revoked_at" in keys else None,
            "lastResolvedAt": row["last_resolved_at"] if "last_resolved_at" in keys else None,
            "hasSecret": True,
        }

    def list_credentials(self) -> list[dict[str, Any]]:
        rows = self.ledger.conn.execute(
            "SELECT * FROM connector_credentials ORDER BY credential_id ASC"
        ).fetchall()
        return [self._metadata(row) for row in rows]

    def get_metadata(self, credential_id: str) -> dict[str, Any] | None:
        row = self.ledger.conn.execute(
            "SELECT * FROM connector_credentials WHERE credential_id = ?", (credential_id,)
        ).fetchone()
        return self._metadata(row) if row else None

    def store_credential(
        self,
        *,
        credential_id: str,
        connector_id: str,
        secret: dict[str, Any],
        system_kind: str | None = None,
        credential_type: str = "api_key",
        label: str = "",
        expires_at: str | None = None,
        actor: str = "platform-admin",
        rotate: bool = False,
    ) -> dict[str, Any]:
        if not credential_id or not str(credential_id).strip():
            raise CredentialError("E_CREDENTIAL_MISSING", "必须提供 credentialId")
        if not connector_id or not str(connector_id).strip():
            raise CredentialError("E_CREDENTIAL_MISSING", "必须提供 connectorId")
        if not isinstance(secret, dict) or not secret:
            raise CredentialError("E_CREDENTIAL_MISSING", "必须提供非空凭据内容")
        if expires_at is not None:
            try:
                datetime.fromisoformat(str(expires_at).replace("Z", "+00:00"))
            except ValueError as exc:
                raise CredentialError("E_CREDENTIAL_VALIDATION", "expiresAt 必须是 RFC3339 时间") from exc
        master_key, fingerprint = self._key()
        envelope = encrypt_secret(master_key, secret)
        now = _now()
        existing = self.ledger.conn.execute(
            "SELECT * FROM connector_credentials WHERE credential_id = ?", (credential_id,)
        ).fetchone()
        if existing is not None and not rotate:
            # 同 id 重新保存视为显式轮换，审计记录为 ROTATE_CREDENTIAL
            rotate = True
        action = "ROTATE_CREDENTIAL" if existing is not None else "STORE_CREDENTIAL"
        with self.ledger.conn:
            if existing is None:
                self.ledger.conn.execute(
                    """INSERT INTO connector_credentials (
                           credential_id, connector_id, system_kind, credential_type, label,
                           ciphertext, key_fingerprint, status, expires_at,
                           created_by, created_at, updated_by, updated_at
                       ) VALUES (?, ?, ?, ?, ?, ?, ?, 'ACTIVE', ?, ?, ?, ?, ?)""",
                    (credential_id, connector_id, system_kind, credential_type, label,
                     envelope, fingerprint, expires_at, actor, now, actor, now),
                )
            else:
                self.ledger.conn.execute(
                    """UPDATE connector_credentials
                       SET connector_id = ?, system_kind = ?, credential_type = ?, label = ?,
                           ciphertext = ?, key_fingerprint = ?, status = 'ACTIVE',
                           expires_at = ?, updated_by = ?, updated_at = ?,
                           revoked_by = NULL, revoked_at = NULL
                       WHERE credential_id = ?""",
                    (connector_id, system_kind, credential_type, label, envelope, fingerprint,
                     expires_at, actor, now, credential_id),
                )
            write_audit_record(
                self.ledger.conn,
                tx_id=f"tx-{secrets.token_hex(6)}",
                action=action,
                actor=actor,
                target_kind="ConnectorCredential",
                target_id=credential_id,
                target_revision=fingerprint,
                before_state=None,
                after_state={
                    "credentialId": credential_id,
                    "connectorId": connector_id,
                    "systemKind": system_kind,
                    "status": "ACTIVE",
                    "expiresAt": expires_at,
                    "keyFingerprint": fingerprint,
                },
                recorded_at=now,
            )
        result = self.get_metadata(credential_id)
        assert result is not None
        result["rotated"] = rotate
        return result

    def resolve_credential(
        self,
        credential_id: str | None,
        *,
        connector_id: str | None = None,
        touch: bool = True,
    ) -> dict[str, Any]:
        if not credential_id or not str(credential_id).strip():
            raise CredentialError("E_CREDENTIAL_MISSING", "未提供连接器凭据引用 credentialRef")
        row = self.ledger.conn.execute(
            "SELECT * FROM connector_credentials WHERE credential_id = ?", (credential_id,)
        ).fetchone()
        if row is None:
            raise CredentialError("E_CREDENTIAL_MISSING", f"未找到连接器凭据：{credential_id}", status_code=404)
        if connector_id is not None and row["connector_id"] != connector_id:
            raise CredentialError(
                "E_CREDENTIAL_CONNECTOR_MISMATCH",
                f"凭据 {credential_id} 不属于连接器 {connector_id}",
            )
        if row["status"] != "ACTIVE":
            raise CredentialError("E_CREDENTIAL_REVOKED", f"连接器凭据已撤销：{credential_id}")
        expires_at = row["expires_at"]
        if expires_at:
            expired = datetime.fromisoformat(str(expires_at).replace("Z", "+00:00"))
            if datetime.now(timezone.utc) > expired:
                raise CredentialError("E_CREDENTIAL_EXPIRED", f"连接器凭据已过期：{credential_id}")
        master_key, _fingerprint = self._key()
        secret = decrypt_secret(master_key, row["ciphertext"])
        if touch:
            self.ledger.conn.execute(
                "UPDATE connector_credentials SET last_resolved_at = ? WHERE credential_id = ?",
                (_now(), credential_id),
            )
            self.ledger.conn.commit()
        return secret

    def revoke_credential(self, credential_id: str, *, actor: str = "platform-admin", reason: str = "") -> dict[str, Any]:
        row = self.ledger.conn.execute(
            "SELECT * FROM connector_credentials WHERE credential_id = ?", (credential_id,)
        ).fetchone()
        if row is None:
            raise CredentialError("E_CREDENTIAL_MISSING", f"未找到连接器凭据：{credential_id}", status_code=404)
        now = _now()
        with self.ledger.conn:
            self.ledger.conn.execute(
                "UPDATE connector_credentials SET status = 'REVOKED', revoked_by = ?, revoked_at = ?, "
                "updated_by = ?, updated_at = ? WHERE credential_id = ?",
                (actor, now, actor, now, credential_id),
            )
            write_audit_record(
                self.ledger.conn,
                tx_id=f"tx-{secrets.token_hex(6)}",
                action="REVOKE_CREDENTIAL",
                actor=actor,
                target_kind="ConnectorCredential",
                target_id=credential_id,
                target_revision=row["key_fingerprint"],
                before_state={"status": row["status"]},
                after_state={"credentialId": credential_id, "status": "REVOKED", "reason": reason},
                recorded_at=now,
            )
        result = self.get_metadata(credential_id)
        assert result is not None
        return result