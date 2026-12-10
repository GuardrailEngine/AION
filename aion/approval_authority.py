"""Owner-controlled Ed25519 approval protocol for the v0.1.0 test-of-production.

The verifier loads only the pinned public key by default. The signer is an
explicit offline operation using a permission-checked private key outside the
repository. Possession of this owner key is not third-party identity proof.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import secrets
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from aion.execution.channel import ConfirmationEvent, hash_payload

_JTI_PATTERN = re.compile(r"\A[A-Za-z0-9_-]{16,128}\Z")
_PINNED_PUBLIC_KEY_SHA256 = "41cfa0792882af4176730794cbc42feced8fb98fda583ae7583a0eb29ebf0ff3"


class ApprovalAuthorityError(ValueError):
    """A fail-closed key, signature, or approval-protocol failure."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class SignedApprovalReceipt:
    """Ed25519-signed approval bound to one channel event and payload."""

    request_id: str
    confirmation_event_id: str
    action: str
    tool: str
    session_id: str
    payload_hash: str
    target_ref: str
    expected_generation: int
    expected_version: int
    target_hash: str
    jti: str
    issued_at: int
    expires_at: int
    signature: str

    def signed_claims(self) -> dict[str, Any]:
        """Return the complete canonical claim set covered by the signature."""
        return {
            "aion.confirmation_event_id": self.confirmation_event_id,
            "action": self.action,
            "expected_generation": self.expected_generation,
            "expected_version": self.expected_version,
            "expires_at": self.expires_at,
            "issued_at": self.issued_at,
            "jti": self.jti,
            "payload_hash": self.payload_hash,
            "request_id": self.request_id,
            "session_id": self.session_id,
            "target_hash": self.target_hash,
            "target_ref": self.target_ref,
            "tool": self.tool,
        }


def _canonical_bytes(claims: dict[str, Any]) -> bytes:
    try:
        return json.dumps(
            claims,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError) as exc:
        raise ApprovalAuthorityError("approval_protocol_invalid") from exc


def _raw_public_key(key: Ed25519PublicKey) -> bytes:
    return key.public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )


class ApprovalAuthority:
    """Verify signed approvals; never issue or consume them.

    With no path argument the verifier requires ``aion/pinned_public_key.pem``.
    There is no fallback to the local test provider, an environment key, or a
    permissive verifier when the pinned key is absent or malformed.
    """

    __slots__ = ("_public_key", "_sealed", "public_key_path")

    def __setattr__(self, name: str, value: Any) -> None:
        if getattr(self, "_sealed", False):
            raise AttributeError("ApprovalAuthority instances are immutable")
        object.__setattr__(self, name, value)

    def __init__(self, public_key_path: str | os.PathLike[str] | None = None) -> None:
        path = (
            Path(public_key_path).expanduser()
            if public_key_path is not None
            else Path(__file__).with_name("pinned_public_key.pem")
        )
        try:
            key_data = path.read_bytes()
            key = serialization.load_pem_public_key(key_data)
        except (OSError, ValueError, TypeError) as exc:
            raise ApprovalAuthorityError("approval_authority_unavailable") from exc
        if not isinstance(key, Ed25519PublicKey):
            raise ApprovalAuthorityError("approval_authority_key_type_invalid")
        self.public_key_path = path.resolve(strict=False)
        self._public_key = key
        self._sealed = True

    def is_repository_pinned(self) -> bool:
        """Return whether this exact verifier uses the repository's pinned key.

        Explicit custom key paths remain available for isolated verifier tests,
        but the execution boundary must accept only this repository key and its
        code-pinned PEM digest.
        """
        if type(self) is not ApprovalAuthority:
            return False
        pinned_path = Path(__file__).resolve().with_name("pinned_public_key.pem")
        if pinned_path.is_symlink() or self.public_key_path != pinned_path:
            return False
        try:
            pinned_bytes = pinned_path.read_bytes()
            if hashlib.sha256(pinned_bytes).hexdigest() != _PINNED_PUBLIC_KEY_SHA256:
                return False
            pinned_key = serialization.load_pem_public_key(pinned_bytes)
        except (OSError, ValueError, TypeError):
            return False
        return (
            isinstance(self._public_key, Ed25519PublicKey)
            and isinstance(pinned_key, Ed25519PublicKey)
            and _raw_public_key(self._public_key) == _raw_public_key(pinned_key)
        )

    def verify(
        self,
        receipt: SignedApprovalReceipt,
        event: ConfirmationEvent,
        payload: Any,
        *,
        now_epoch: int,
        allow_expired: bool = False,
    ) -> None:
        """Verify key, protocol, event binding, and time using caller-supplied time.

        ``now_epoch`` must come from the caller's trusted clock source; the
        target implementation supplies SQLite's clock while holding its write
        transaction. This method itself does not consult the host clock.
        """
        if type(receipt) is not SignedApprovalReceipt:
            raise ApprovalAuthorityError("approval_receipt_invalid")
        if not isinstance(event, ConfirmationEvent):
            raise ApprovalAuthorityError("unissued_confirmation")
        if (
            not isinstance(now_epoch, int)
            or isinstance(now_epoch, bool)
            or now_epoch < 0
            or type(allow_expired) is not bool
        ):
            raise ApprovalAuthorityError("approval_protocol_invalid")

        claims = receipt.signed_claims()
        signature_text = receipt.signature
        if not isinstance(signature_text, str) or not signature_text:
            raise ApprovalAuthorityError("approval_signature_invalid")
        try:
            signature = base64.b64decode(signature_text, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ApprovalAuthorityError("approval_signature_invalid") from exc
        if len(signature) != 64:
            raise ApprovalAuthorityError("approval_signature_invalid")

        try:
            self._public_key.verify(signature, _canonical_bytes(claims))
        except (InvalidSignature, ApprovalAuthorityError) as exc:
            raise ApprovalAuthorityError("approval_signature_invalid") from exc

        try:
            payload_digest = hash_payload(payload)
            event_version = int(event.target_version or "")
            issued_at_event = event.issued_at
            expires_at_event = event.expires_at
            if (
                issued_at_event.tzinfo is None
                or issued_at_event.utcoffset() is None
                or expires_at_event.tzinfo is None
                or expires_at_event.utcoffset() is None
            ):
                raise ValueError("naive_event_time")
            event_issued_at = int(issued_at_event.timestamp())
            event_expires_at = int(expires_at_event.timestamp())
        except (AttributeError, TypeError, ValueError, OverflowError) as exc:
            raise ApprovalAuthorityError("approval_protocol_invalid") from exc

        generation = event.expected_generation
        if (
            not isinstance(generation, int)
            or isinstance(generation, bool)
            or generation <= 0
            or event_version <= 0
            or str(event_version) != event.target_version
            or not all(
                isinstance(value, str) and value.strip()
                for value in (
                    event.request_id,
                    event.action,
                    event.tool,
                    event.session_id,
                    event.payload_hash,
                    event.target_ref,
                    event.target_version,
                    event.target_hash,
                )
            )
        ):
            raise ApprovalAuthorityError("target_binding_incomplete")

        receipt_fields_valid = (
            isinstance(receipt.request_id, str)
            and isinstance(receipt.confirmation_event_id, str)
            and isinstance(receipt.action, str)
            and isinstance(receipt.tool, str)
            and isinstance(receipt.session_id, str)
            and isinstance(receipt.payload_hash, str)
            and isinstance(receipt.target_ref, str)
            and isinstance(receipt.target_hash, str)
            and isinstance(receipt.expected_generation, int)
            and not isinstance(receipt.expected_generation, bool)
            and isinstance(receipt.expected_version, int)
            and not isinstance(receipt.expected_version, bool)
            and isinstance(receipt.issued_at, int)
            and not isinstance(receipt.issued_at, bool)
            and isinstance(receipt.expires_at, int)
            and not isinstance(receipt.expires_at, bool)
            and isinstance(receipt.jti, str)
            and _JTI_PATTERN.fullmatch(receipt.jti) is not None
        )
        if not receipt_fields_valid:
            raise ApprovalAuthorityError("approval_protocol_invalid")

        matches = (
            receipt.request_id == event.request_id
            and receipt.confirmation_event_id == event.request_id
            and receipt.action == event.action
            and receipt.tool == event.tool
            and receipt.session_id == event.session_id
            and receipt.payload_hash == payload_digest == event.payload_hash
            and receipt.target_ref == event.target_ref
            and receipt.expected_generation == generation
            and receipt.expected_version == event_version
            and receipt.target_hash == event.target_hash
            and receipt.issued_at >= event_issued_at
            and receipt.issued_at < receipt.expires_at
            and receipt.expires_at <= event_expires_at
        )
        if not matches:
            raise ApprovalAuthorityError("approval_claim_mismatch")
        if receipt.issued_at > now_epoch:
            raise ApprovalAuthorityError("approval_not_yet_valid")
        if not allow_expired and now_epoch >= receipt.expires_at:
            raise ApprovalAuthorityError("approval_expired")


class OwnerApprovalSigner:
    """Explicit owner-controlled signing utility; not an identity service.

    The key must be stored outside this source tree with no group/world
    permissions, and must derive exactly the verifier's trusted public key.
    """

    def __init__(
        self,
        private_key_path: str | os.PathLike[str],
        authority: ApprovalAuthority | None = None,
    ) -> None:
        if authority is not None and type(authority) is not ApprovalAuthority:
            raise ApprovalAuthorityError("external_approval_unavailable")
        try:
            path = Path(private_key_path).expanduser().resolve(strict=True)
        except (OSError, TypeError, ValueError) as exc:
            raise ApprovalAuthorityError("approval_signing_key_unavailable") from exc
        repository_root = Path(__file__).resolve().parents[1]
        if path.is_relative_to(repository_root):
            raise ApprovalAuthorityError("signing_key_must_be_outside_repository")
        try:
            file_stat = path.stat()
            if os.name != "nt" and stat.S_IMODE(file_stat.st_mode) & 0o077:
                raise ApprovalAuthorityError("signing_key_permissions_invalid")
            key = serialization.load_pem_private_key(path.read_bytes(), password=None)
        except ApprovalAuthorityError:
            raise
        except (OSError, ValueError, TypeError) as exc:
            raise ApprovalAuthorityError("approval_signing_key_unavailable") from exc
        if not isinstance(key, Ed25519PrivateKey):
            raise ApprovalAuthorityError("approval_signing_key_type_invalid")
        trusted_authority = authority if authority is not None else ApprovalAuthority()
        if _raw_public_key(key.public_key()) != _raw_public_key(
            trusted_authority._public_key
        ):
            raise ApprovalAuthorityError("approval_signing_key_mismatch")
        self._private_key = key
        self.authority = trusted_authority

    def sign(
        self,
        event: ConfirmationEvent,
        payload: Any,
        *,
        issued_at: int,
        expires_at: int | None = None,
        jti: str | None = None,
    ) -> SignedApprovalReceipt:
        """Sign one complete event using explicit timestamps and a fresh jti.

        The caller supplies ``issued_at`` rather than relying on a hidden local
        clock. The receipt expiry defaults to the channel event's expiry and
        can never exceed it.
        """
        if not isinstance(event, ConfirmationEvent):
            raise ApprovalAuthorityError("unissued_confirmation")
        try:
            digest = hash_payload(payload)
            expected_version = int(event.target_version or "")
            event_expiry = int(event.expires_at.timestamp())
        except (AttributeError, TypeError, ValueError, OverflowError) as exc:
            raise ApprovalAuthorityError("approval_protocol_invalid") from exc
        if not isinstance(issued_at, int) or isinstance(issued_at, bool):
            raise ApprovalAuthorityError("approval_protocol_invalid")
        expiry = event_expiry if expires_at is None else expires_at
        token_id = secrets.token_urlsafe(24) if jti is None else jti
        try:
            unsigned = SignedApprovalReceipt(
                request_id=event.request_id,
                confirmation_event_id=event.request_id,
                action=event.action,
                tool=event.tool,
                session_id=event.session_id,
                payload_hash=digest,
                target_ref=event.target_ref or "",
                expected_generation=event.expected_generation or 0,
                expected_version=expected_version,
                target_hash=event.target_hash or "",
                jti=token_id,
                issued_at=issued_at,
                expires_at=expiry,
                signature="",
            )
            signature = self._private_key.sign(_canonical_bytes(unsigned.signed_claims()))
        except (TypeError, ValueError, OverflowError) as exc:
            raise ApprovalAuthorityError("approval_protocol_invalid") from exc
        receipt = SignedApprovalReceipt(
            **{
                **unsigned.__dict__,
                "signature": base64.b64encode(signature).decode("ascii"),
            }
        )
        self.authority.verify(
            receipt,
            event,
            payload,
            now_epoch=issued_at,
            allow_expired=False,
        )
        return receipt
