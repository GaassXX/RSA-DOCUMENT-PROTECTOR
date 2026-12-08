"""Unit and API integration tests for RSA Document Protector Web."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import app as web_app
from crypto_engine import (
    MAGIC,
    MAX_FILE_SIZE,
    decrypt_pdf_bytes,
    encrypt_pdf_bytes,
    generate_keypair_bytes,
    load_private_key_bytes,
    load_public_key_bytes,
)

SAMPLE_PDF = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"


@pytest.fixture()
def temp_history_db(tmp_path, monkeypatch):
    """Isolate SQLite history database per test."""
    db_file = tmp_path / "test_history.db"
    monkeypatch.setenv("RSA_HISTORY_DB", str(db_file))
    return db_file


def test_keypair_password_too_short():
    with pytest.raises(ValueError, match="minimal 8 karakter"):
        generate_keypair_bytes("short")


def test_encrypt_decrypt_roundtrip():
    priv_pem, pub_pem = generate_keypair_bytes("supersecret123")
    pub_key = load_public_key_bytes(pub_pem)
    priv_key = load_private_key_bytes(priv_pem, "supersecret123")

    encrypted = encrypt_pdf_bytes(SAMPLE_PDF, "doc.pdf", pub_key)
    assert encrypted.startswith(MAGIC)

    decrypted = decrypt_pdf_bytes(encrypted, "doc.rsapdf", priv_key)
    assert decrypted == SAMPLE_PDF


def test_reject_invalid_pdf_and_wrong_password():
    priv_pem, pub_pem = generate_keypair_bytes("supersecret123")
    pub_key = load_public_key_bytes(pub_pem)

    with pytest.raises(ValueError, match="Signature PDF tidak valid"):
        encrypt_pdf_bytes(b"NOT_A_PDF", "fake.pdf", pub_key)

    with pytest.raises(ValueError, match="maksimal 10 MB"):
        encrypt_pdf_bytes(b"%PDF-" + b"x" * MAX_FILE_SIZE, "big.pdf", pub_key)

    with pytest.raises(ValueError, match="Password salah"):
        load_private_key_bytes(priv_pem, "wrongpass")


def test_tampered_ciphertext_fails():
    priv_pem, pub_pem = generate_keypair_bytes("supersecret123")
    pub_key = load_public_key_bytes(pub_pem)
    priv_key = load_private_key_bytes(priv_pem, "supersecret123")

    encrypted = bytearray(encrypt_pdf_bytes(SAMPLE_PDF, "doc.pdf", pub_key))
    encrypted[-1] ^= 0xFF

    with pytest.raises(ValueError, match="Dekripsi gagal"):
        decrypt_pdf_bytes(bytes(encrypted), "doc.rsapdf", priv_key)


def test_web_api_full_flow(temp_history_db):
    client = TestClient(web_app.app)

    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}

    # Generate keys
    gen_res = client.post("/api/keys/generate", data={"password": "webpassword123"})
    assert gen_res.status_code == 200
    keys = gen_res.json()
    assert "BEGIN ENCRYPTED PRIVATE KEY" in keys["private_pem"]
    assert "BEGIN PUBLIC KEY" in keys["public_pem"]

    # Encrypt PDF
    enc_res = client.post(
        "/api/encrypt",
        files={
            "public_key": ("rsa_public.pem", keys["public_pem"].encode(), "application/x-pem-file"),
            "pdf_file": ("sample.pdf", SAMPLE_PDF, "application/pdf"),
        },
    )
    assert enc_res.status_code == 200
    assert enc_res.content.startswith(MAGIC)

    # Decrypt .rsapdf
    dec_res = client.post(
        "/api/decrypt",
        files={
            "private_key": ("rsa_private.pem", keys["private_pem"].encode(), "application/x-pem-file"),
            "cipher_file": ("sample.rsapdf", enc_res.content, "application/octet-stream"),
        },
        data={"password": "webpassword123"},
    )
    assert dec_res.status_code == 200
    assert dec_res.content == SAMPLE_PDF

    # History check & clear
    hist_res = client.get("/api/history")
    assert hist_res.status_code == 200
    items = hist_res.json()["items"]
    assert len(items) == 3

    # Latest is Dekripsi PDF, then Enkripsi PDF, then Generate Key
    dec_item, enc_item, gen_item = items[0], items[1], items[2]

    assert enc_item["action"] == "Enkripsi PDF"
    assert enc_item["details"]["input_size"] == len(SAMPLE_PDF)
    assert enc_item["details"]["output_size"] == len(enc_res.content)
    assert enc_item["details"]["size_diff"] == 422
    assert enc_item["details"]["wrapped_key_bytes"] == 384
    assert len(enc_item["details"]["nonce_hex"]) == 24
    assert len(enc_item["details"]["steps"]) == 4

    assert dec_item["action"] == "Dekripsi PDF"
    assert dec_item["details"]["input_size"] == len(enc_res.content)
    assert dec_item["details"]["output_size"] == len(SAMPLE_PDF)
    assert dec_item["details"]["size_diff"] == -422
    assert dec_item["details"]["nonce_hex"] == enc_item["details"]["nonce_hex"]
    assert "Terverifikasi" in dec_item["details"]["integrity"]

    assert gen_item["action"] == "Generate Key"
    assert gen_item["details"]["rsa_key_bits"] == 3072
    assert "webpassword123" not in str(items)

    # Failed decrypt records error detail without leaking password
    fail_res = client.post(
        "/api/decrypt",
        files={
            "private_key": ("rsa_private.pem", keys["private_pem"].encode(), "application/x-pem-file"),
            "cipher_file": ("sample.rsapdf", enc_res.content, "application/octet-stream"),
        },
        data={"password": "wrongpassword999"},
    )
    assert fail_res.status_code == 400
    latest = client.get("/api/history").json()["items"][0]
    assert latest["status"] == "Gagal"
    assert "Password salah" in latest["details"]["error"]
    assert "wrongpassword999" not in str(latest)

    del_res = client.delete("/api/history")
    assert del_res.status_code == 200
    assert client.get("/api/history").json()["items"] == []


def test_history_legacy_db_migration(tmp_path, monkeypatch):
    import sqlite3
    import history as history_mod

    db_file = tmp_path / "legacy.db"
    with sqlite3.connect(db_file) as conn:
        conn.execute(
            "CREATE TABLE activity(id INTEGER PRIMARY KEY, at TEXT, action TEXT, filename TEXT, status TEXT)"
        )
        conn.execute(
            "INSERT INTO activity(at, action, filename, status) VALUES('01/01/2026 10:00:00', 'Enkripsi PDF', 'old.pdf', 'Berhasil')"
        )

    monkeypatch.setenv("RSA_HISTORY_DB", str(db_file))
    items = history_mod.get_all()
    assert len(items) == 1
    assert items[0]["filename"] == "old.pdf"
    assert items[0]["details"] is None

    history_mod.add("Enkripsi PDF", "new.pdf", "Berhasil", details={"input_size": 100, "output_size": 522})
    updated = history_mod.get_all()
    assert len(updated) == 2
    assert updated[0]["details"]["output_size"] == 522
