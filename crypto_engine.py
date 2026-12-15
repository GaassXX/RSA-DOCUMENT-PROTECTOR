"""Hybrid RSA-3072 OAEP/SHA-256 + AES-256-GCM engine for any file (.rsaenc) and legacy .rsapdf."""

from __future__ import annotations

import json
import mimetypes
import os
import struct
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAX_FILE_SIZE = 10 * 1024 * 1024  # 10 MB
MAX_CIPHER_OVERHEAD = 8192  # Covers header, RSA keys up to 8192-bit, metadata, and GCM tag
MAX_FILENAME_LENGTH = 255

MAGIC_PDF = b"RSAPDF02"
MAGIC_FILE = b"RSADOC03"
MAGIC = MAGIC_PDF  # Alias for backward compatibility

NONCE_SIZE = 12
TAG_SIZE = 16
HEADER_PREFIX_SIZE = len(MAGIC_FILE) + 2
META_LEN_SIZE = 4


def sanitize_filename(filename: str | None, fallback: str = "file") -> str:
    """Return a safe single-segment filename without path traversal or control chars."""
    raw = (filename or "").replace("\\", "/")
    name = Path(raw).name.strip()
    # Strip ASCII control characters (including CR/LF/NUL)
    cleaned = "".join(ch for ch in name if ord(ch) >= 32 and ch != "\x7f").strip()
    if not cleaned or cleaned in {".", ".."}:
        return fallback
    if len(cleaned) > MAX_FILENAME_LENGTH:
        suffix = Path(cleaned).suffix[:32]
        stem_max = MAX_FILENAME_LENGTH - len(suffix)
        cleaned = f"{Path(cleaned).stem[:stem_max]}{suffix}"
    return cleaned


def make_encrypted_filename(original_filename: str | None) -> str:
    """Create the output .rsaenc filename without exposing the original extension."""
    safe = sanitize_filename(original_filename, fallback="document")
    stem = Path(safe).stem.strip() or "document"
    return f"{stem}.rsaenc"


def generate_keypair_bytes(password: str) -> tuple[bytes, bytes]:
    """Generate an RSA-3072 key pair as (encrypted_private_pem, public_pem)."""
    if len(password) < 8:
        raise ValueError("Password private key minimal 8 karakter.")

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.BestAvailableEncryption(password.encode("utf-8")),
    )
    public_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return private_pem, public_pem


def load_public_key_bytes(pem_data: bytes) -> rsa.RSAPublicKey:
    """Parse and validate a PEM-encoded RSA public key (>= 3072 bits)."""
    try:
        key = serialization.load_pem_public_key(pem_data)
    except Exception as exc:
        raise ValueError("File public key PEM tidak valid.") from exc

    if not isinstance(key, rsa.RSAPublicKey) or key.key_size < 3072:
        raise ValueError("Public key RSA minimal 3072 bit diperlukan.")
    return key


def load_private_key_bytes(pem_data: bytes, password: str) -> rsa.RSAPrivateKey:
    """Parse and validate a password-protected PEM RSA private key (>= 3072 bits)."""
    try:
        key = serialization.load_pem_private_key(pem_data, password=password.encode("utf-8"))
    except TypeError as exc:
        raise ValueError("Private key memerlukan password yang valid.") from exc
    except ValueError as exc:
        raise ValueError("Password salah atau file private key PEM tidak valid.") from exc
    except Exception as exc:
        raise ValueError("Gagal memuat file private key PEM.") from exc

    if not isinstance(key, rsa.RSAPrivateKey) or key.key_size < 3072:
        raise ValueError("Private key RSA minimal 3072 bit diperlukan.")
    return key


def _wrap_and_encrypt(
    magic: bytes, plaintext: bytes, public_key: rsa.RSAPublicKey
) -> tuple[bytes, bytes, bytes, bytes]:
    """Encrypt plaintext with AES-256-GCM and wrap the session key with RSA-OAEP."""
    aes_key = AESGCM.generate_key(bit_length=256)
    nonce = os.urandom(NONCE_SIZE)
    wrapped = public_key.encrypt(
        aes_key,
        padding.OAEP(
            mgf=padding.MGF1(hashes.SHA256()),
            algorithm=hashes.SHA256(),
            label=None,
        ),
    )
    header = magic + struct.pack(">H", len(wrapped)) + wrapped + nonce
    payload = AESGCM(aes_key).encrypt(nonce, plaintext, header)
    return header + payload, header, wrapped, nonce


def _parse_and_decrypt(
    blob: bytes,
    private_key: rsa.RSAPrivateKey,
    allowed_magics: tuple[bytes, ...],
) -> tuple[bytes, bytes, bytes, int, bytes]:
    """Parse container header, unwrap AES key, and verify+decrypt GCM payload."""
    if len(blob) > MAX_FILE_SIZE + MAX_CIPHER_OVERHEAD:
        raise ValueError("File terenkripsi melewati batas wajar.")
    if len(blob) < HEADER_PREFIX_SIZE + NONCE_SIZE + TAG_SIZE:
        raise ValueError("Format file terenkripsi tidak dikenal atau rusak.")

    magic = blob[: len(MAGIC_FILE)]
    if magic not in allowed_magics:
        raise ValueError("Format file terenkripsi tidak dikenal atau rusak.")

    pos = len(magic)
    wrapped_len = struct.unpack(">H", blob[pos : pos + 2])[0]
    pos += 2
    if not wrapped_len or pos + wrapped_len + NONCE_SIZE + TAG_SIZE > len(blob):
        raise ValueError("Struktur file terenkripsi tidak valid.")

    wrapped = blob[pos : pos + wrapped_len]
    pos += wrapped_len
    nonce = blob[pos : pos + NONCE_SIZE]
    pos += NONCE_SIZE
    header, ciphertext = blob[:pos], blob[pos:]

    try:
        aes_key = private_key.decrypt(
            wrapped,
            padding.OAEP(
                mgf=padding.MGF1(hashes.SHA256()),
                algorithm=hashes.SHA256(),
                label=None,
            ),
        )
        plaintext = AESGCM(aes_key).decrypt(nonce, ciphertext, header)
    except Exception as exc:
        raise ValueError("Dekripsi gagal: private key tidak cocok atau file telah dimodifikasi.") from exc

    return plaintext, magic, header, wrapped_len, nonce


def encrypt_file_with_details(
    file_data: bytes, filename: str, public_key: rsa.RSAPublicKey
) -> tuple[bytes, dict[str, Any]]:
    """Encrypt any file into RSADOC03 format with encrypted original filename metadata."""
    if not 0 < len(file_data) <= MAX_FILE_SIZE:
        raise ValueError("Ukuran file harus lebih dari 0 dan maksimal 10 MB.")

    safe_name = sanitize_filename(filename, fallback="document")
    mime_type = mimetypes.guess_type(safe_name)[0] or "application/octet-stream"
    file_ext = Path(safe_name).suffix.lower() or "(tanpa ekstensi)"

    meta_bytes = json.dumps(
        {"filename": safe_name, "mime_type": mime_type},
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    inner_plaintext = struct.pack(">I", len(meta_bytes)) + meta_bytes + file_data

    result, header, wrapped, nonce = _wrap_and_encrypt(MAGIC_FILE, inner_plaintext, public_key)

    details: dict[str, Any] = {
        "algorithm": f"RSA-{public_key.key_size} OAEP (SHA-256) + AES-256-GCM",
        "format": MAGIC_FILE.decode("ascii"),
        "rsa_key_bits": public_key.key_size,
        "original_filename": safe_name,
        "file_type": file_ext,
        "mime_type": mime_type,
        "metadata_bytes": META_LEN_SIZE + len(meta_bytes),
        "input_size": len(file_data),
        "output_size": len(result),
        "size_diff": len(result) - len(file_data),
        "header_size": len(header),
        "wrapped_key_bytes": len(wrapped),
        "nonce_bytes": NONCE_SIZE,
        "nonce_hex": nonce.hex(),
        "tag_bytes": TAG_SIZE,
        "steps": [
            f"Validasi ukuran file ({safe_name}) dan Public Key RSA",
            "Sematkan metadata nama & tipe file asli di dalam payload terenkripsi",
            f"Generate kunci sesi AES-256 & wrap dengan RSA-{public_key.key_size} OAEP ({len(wrapped)} byte)",
            f"Enkripsi payload & autentikasi header (AAD {len(header)} B + GCM Tag {TAG_SIZE} B)",
        ],
    }
    return result, details


def encrypt_file_bytes(file_data: bytes, filename: str, public_key: rsa.RSAPublicKey) -> bytes:
    """Encrypt any file bytes into the RSADOC03 binary format."""
    result, _ = encrypt_file_with_details(file_data, filename, public_key)
    return result


def decrypt_file_with_details(
    blob: bytes, filename: str, private_key: rsa.RSAPrivateKey
) -> tuple[bytes, str, dict[str, Any]]:
    """Decrypt either RSADOC03 (.rsaenc) or legacy RSAPDF02 (.rsapdf) and restore filename."""
    if filename and not filename.lower().endswith((".rsaenc", ".rsapdf")):
        raise ValueError("File terenkripsi harus berformat .rsaenc atau .rsapdf.")

    plaintext, magic, header, wrapped_len, nonce = _parse_and_decrypt(
        blob, private_key, allowed_magics=(MAGIC_FILE, MAGIC_PDF)
    )

    if magic == MAGIC_FILE:
        if len(plaintext) < META_LEN_SIZE:
            raise ValueError("Metadata file terenkripsi tidak valid atau rusak.")
        meta_len = struct.unpack(">I", plaintext[:META_LEN_SIZE])[0]
        if meta_len == 0 or META_LEN_SIZE + meta_len >= len(plaintext):
            raise ValueError("Struktur metadata file terenkripsi tidak valid.")
        try:
            meta_obj = json.loads(plaintext[META_LEN_SIZE : META_LEN_SIZE + meta_len].decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("Metadata file terenkripsi tidak dapat dibaca.") from exc
        if not isinstance(meta_obj, dict):
            raise ValueError("Format metadata file terenkripsi tidak valid.")

        data = plaintext[META_LEN_SIZE + meta_len :]
        if not 0 < len(data) <= MAX_FILE_SIZE:
            raise ValueError("Ukuran file hasil dekripsi tidak valid atau melebihi 10 MB.")

        fallback_stem = Path(sanitize_filename(filename, fallback="decrypted")).stem or "decrypted"
        restored_name = sanitize_filename(meta_obj.get("filename"), fallback=f"{fallback_stem}.bin")
        mime_type = mimetypes.guess_type(restored_name)[0] or "application/octet-stream"
        file_ext = Path(restored_name).suffix.lower() or "(tanpa ekstensi)"
        metadata_bytes = META_LEN_SIZE + meta_len
        steps = [
            "Parsing header RSADOC03 & buka Private Key (PKCS#8)",
            f"Unwrap kunci sesi AES-256 dengan RSA-{private_key.key_size} OAEP ({wrapped_len} byte)",
            "Dekripsi payload & verifikasi GCM Tag + Header AAD",
            f"Pulihkan nama & ekstensi file asli ({restored_name})",
        ]
    else:
        # Legacy RSAPDF02 format
        data = plaintext
        if not 0 < len(data) <= MAX_FILE_SIZE or not data.startswith(b"%PDF-"):
            raise ValueError("Hasil dekripsi bukan PDF valid atau melebihi 10 MB.")
        stem = Path(sanitize_filename(filename, fallback="decrypted")).stem or "decrypted"
        restored_name = f"{stem}_decrypted.pdf"
        mime_type = "application/pdf"
        file_ext = ".pdf"
        metadata_bytes = 0
        steps = [
            "Parsing header RSAPDF02 (format kompatibilitas) & buka Private Key (PKCS#8)",
            f"Unwrap kunci sesi AES-256 dengan RSA-{private_key.key_size} OAEP ({wrapped_len} byte)",
            "Dekripsi payload & verifikasi GCM Tag + Header AAD",
            "Validasi signature %PDF- hasil dekripsi",
        ]

    details: dict[str, Any] = {
        "algorithm": f"RSA-{private_key.key_size} OAEP (SHA-256) + AES-256-GCM",
        "format": magic.decode("ascii"),
        "rsa_key_bits": private_key.key_size,
        "original_filename": restored_name,
        "file_type": file_ext,
        "mime_type": mime_type,
        "metadata_bytes": metadata_bytes,
        "input_size": len(blob),
        "output_size": len(data),
        "size_diff": len(data) - len(blob),
        "header_size": len(header),
        "wrapped_key_bytes": wrapped_len,
        "nonce_bytes": NONCE_SIZE,
        "nonce_hex": nonce.hex(),
        "tag_bytes": TAG_SIZE,
        "integrity": f"Terverifikasi (Header AAD {len(header)} B & GCM Tag {TAG_SIZE} B valid)",
        "steps": steps,
    }
    return data, restored_name, details


def decrypt_file_bytes(
    blob: bytes, filename: str, private_key: rsa.RSAPrivateKey
) -> tuple[bytes, str]:
    """Decrypt an RSADOC03 or RSAPDF02 blob and return (file_bytes, restored_filename)."""
    data, restored_name, _ = decrypt_file_with_details(blob, filename, private_key)
    return data, restored_name


# ---------------------------------------------------------------------------
# Legacy RSAPDF02 helpers (kept for full backward compatibility)
# ---------------------------------------------------------------------------


def encrypt_pdf_with_details(
    pdf_data: bytes, filename: str, public_key: rsa.RSAPublicKey
) -> tuple[bytes, dict[str, Any]]:
    """Encrypt PDF bytes into legacy RSAPDF02 format and return process metadata."""
    if filename and not filename.lower().endswith(".pdf"):
        raise ValueError("File harus berformat .pdf.")
    if not 0 < len(pdf_data) <= MAX_FILE_SIZE:
        raise ValueError("Ukuran PDF harus lebih dari 0 dan maksimal 10 MB.")
    if not pdf_data.startswith(b"%PDF-"):
        raise ValueError("Signature PDF tidak valid.")

    result, header, wrapped, nonce = _wrap_and_encrypt(MAGIC_PDF, pdf_data, public_key)

    details: dict[str, Any] = {
        "algorithm": f"RSA-{public_key.key_size} OAEP (SHA-256) + AES-256-GCM",
        "format": MAGIC_PDF.decode("ascii"),
        "rsa_key_bits": public_key.key_size,
        "input_size": len(pdf_data),
        "output_size": len(result),
        "size_diff": len(result) - len(pdf_data),
        "header_size": len(header),
        "wrapped_key_bytes": len(wrapped),
        "nonce_bytes": NONCE_SIZE,
        "nonce_hex": nonce.hex(),
        "tag_bytes": TAG_SIZE,
        "steps": [
            "Validasi signature %PDF- dan Public Key RSA",
            "Generate kunci sesi AES-256 acak & Nonce 12-byte",
            f"Wrap kunci AES dengan RSA-{public_key.key_size} OAEP ({len(wrapped)} byte)",
            f"Enkripsi payload & autentikasi header (AAD {len(header)} B + GCM Tag {TAG_SIZE} B)",
        ],
    }
    return result, details


def encrypt_pdf_bytes(pdf_data: bytes, filename: str, public_key: rsa.RSAPublicKey) -> bytes:
    """Encrypt PDF bytes into the legacy RSAPDF02 binary format."""
    result, _ = encrypt_pdf_with_details(pdf_data, filename, public_key)
    return result


def decrypt_pdf_with_details(
    blob: bytes, filename: str, private_key: rsa.RSAPrivateKey
) -> tuple[bytes, dict[str, Any]]:
    """Decrypt a legacy RSAPDF02 blob back into verified PDF bytes with process metadata."""
    if filename and not filename.lower().endswith(".rsapdf"):
        raise ValueError("File harus berformat .rsapdf.")

    data, _, header, wrapped_len, nonce = _parse_and_decrypt(
        blob, private_key, allowed_magics=(MAGIC_PDF,)
    )

    if len(data) > MAX_FILE_SIZE or not data.startswith(b"%PDF-"):
        raise ValueError("Hasil dekripsi bukan PDF valid atau melebihi 10 MB.")

    details: dict[str, Any] = {
        "algorithm": f"RSA-{private_key.key_size} OAEP (SHA-256) + AES-256-GCM",
        "format": MAGIC_PDF.decode("ascii"),
        "rsa_key_bits": private_key.key_size,
        "input_size": len(blob),
        "output_size": len(data),
        "size_diff": len(data) - len(blob),
        "header_size": len(header),
        "wrapped_key_bytes": wrapped_len,
        "nonce_bytes": NONCE_SIZE,
        "nonce_hex": nonce.hex(),
        "tag_bytes": TAG_SIZE,
        "integrity": f"Terverifikasi (Header AAD {len(header)} B & GCM Tag {TAG_SIZE} B valid)",
        "steps": [
            "Parsing header RSAPDF02 & buka Private Key (PKCS#8)",
            f"Unwrap kunci sesi AES-256 dengan RSA-{private_key.key_size} OAEP ({wrapped_len} byte)",
            "Dekripsi payload & verifikasi GCM Tag + Header AAD",
            "Validasi signature %PDF- hasil dekripsi",
        ],
    }
    return data, details


def decrypt_pdf_bytes(blob: bytes, filename: str, private_key: rsa.RSAPrivateKey) -> bytes:
    """Decrypt a legacy RSAPDF02 blob back into verified PDF bytes."""
    data, _ = decrypt_pdf_with_details(blob, filename, private_key)
    return data
