"""Hybrid RSA-3072 OAEP/SHA-256 + AES-256-GCM engine compatible with .rsapdf."""

from __future__ import annotations

import os
import struct
from typing import Any
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAX_FILE_SIZE = 10 * 1024 * 1024  # 10 MB
MAGIC = b"RSAPDF02"
NONCE_SIZE = 12
TAG_SIZE = 16
HEADER_PREFIX_SIZE = len(MAGIC) + 2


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


def encrypt_pdf_with_details(
    pdf_data: bytes, filename: str, public_key: rsa.RSAPublicKey
) -> tuple[bytes, dict[str, Any]]:
    """Encrypt PDF bytes into RSAPDF02 format and return non-sensitive process metadata."""
    if filename and not filename.lower().endswith(".pdf"):
        raise ValueError("File harus berformat .pdf.")
    if not 0 < len(pdf_data) <= MAX_FILE_SIZE:
        raise ValueError("Ukuran PDF harus lebih dari 0 dan maksimal 10 MB.")
    if not pdf_data.startswith(b"%PDF-"):
        raise ValueError("Signature PDF tidak valid.")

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
    header = MAGIC + struct.pack(">H", len(wrapped)) + wrapped + nonce
    payload = AESGCM(aes_key).encrypt(nonce, pdf_data, header)
    result = header + payload

    details: dict[str, Any] = {
        "algorithm": f"RSA-{public_key.key_size} OAEP (SHA-256) + AES-256-GCM",
        "format": MAGIC.decode("ascii"),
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
    """Encrypt PDF bytes into the RSAPDF02 binary format."""
    result, _ = encrypt_pdf_with_details(pdf_data, filename, public_key)
    return result


def decrypt_pdf_with_details(
    blob: bytes, filename: str, private_key: rsa.RSAPrivateKey
) -> tuple[bytes, dict[str, Any]]:
    """Decrypt an RSAPDF02 blob back into verified PDF bytes with process metadata."""
    if filename and not filename.lower().endswith(".rsapdf"):
        raise ValueError("File harus berformat .rsapdf.")
    if len(blob) > MAX_FILE_SIZE + 1024:
        raise ValueError("File terenkripsi melewati batas wajar.")
    if len(blob) < HEADER_PREFIX_SIZE + NONCE_SIZE + TAG_SIZE or not blob.startswith(MAGIC):
        raise ValueError("Format .rsapdf tidak dikenal atau rusak.")

    pos = len(MAGIC)
    wrapped_len = struct.unpack(">H", blob[pos : pos + 2])[0]
    pos += 2
    if not wrapped_len or pos + wrapped_len + NONCE_SIZE + TAG_SIZE > len(blob):
        raise ValueError("Struktur file .rsapdf tidak valid.")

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
        data = AESGCM(aes_key).decrypt(nonce, ciphertext, header)
    except Exception as exc:
        raise ValueError("Dekripsi gagal: private key tidak cocok atau file telah dimodifikasi.") from exc

    if len(data) > MAX_FILE_SIZE or not data.startswith(b"%PDF-"):
        raise ValueError("Hasil dekripsi bukan PDF valid atau melebihi 10 MB.")

    details: dict[str, Any] = {
        "algorithm": f"RSA-{private_key.key_size} OAEP (SHA-256) + AES-256-GCM",
        "format": MAGIC.decode("ascii"),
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
    """Decrypt an RSAPDF02 blob back into verified PDF bytes."""
    data, _ = decrypt_pdf_with_details(blob, filename, private_key)
    return data
