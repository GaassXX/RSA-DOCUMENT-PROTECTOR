"""Unit and API integration tests for RSA Document Protector Web."""

from __future__ import annotations

from io import BytesIO
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

import app as web_app
import report_exporter
from crypto_engine import (
    MAGIC,
    MAGIC_FILE,
    MAX_FILE_SIZE,
    decrypt_file_bytes,
    decrypt_pdf_bytes,
    encrypt_file_bytes,
    encrypt_pdf_bytes,
    generate_keypair_bytes,
    load_private_key_bytes,
    load_public_key_bytes,
)

SAMPLE_PDF = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"
SAMPLE_PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00"
SAMPLE_JPG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
SAMPLE_WEBP = b"RIFF\x1a\x00\x00\x00WEBPVP8 \x0e\x00\x00\x00\x30\x01\x00\x9d\x01\x2a\x01\x00\x01\x00"
SAMPLE_SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><circle cx="5" cy="5" r="4"/></svg>'
SAMPLE_DOCX = b"PK\x03\x04\x14\x00\x06\x00fake-docx-zip-payload-content"
SAMPLE_TXT = "Catatan rahasia kriptografi — uji UTF-8!".encode("utf-8")


@pytest.fixture()
def temp_history_db(tmp_path, monkeypatch):
    """Isolate SQLite history database per test."""
    db_file = tmp_path / "test_history.db"
    monkeypatch.setenv("RSA_HISTORY_DB", str(db_file))
    return db_file


@pytest.fixture(scope="module")
def sample_keypair():
    """Reuse one RSA-3072 key pair across unit tests to keep test suite fast."""
    priv_pem, pub_pem = generate_keypair_bytes("supersecret123")
    pub_key = load_public_key_bytes(pub_pem)
    priv_key = load_private_key_bytes(priv_pem, "supersecret123")
    return priv_pem, pub_pem, priv_key, pub_key


def test_keypair_password_too_short():
    with pytest.raises(ValueError, match="minimal 8 karakter"):
        generate_keypair_bytes("short")


def test_encrypt_decrypt_roundtrip(sample_keypair):
    _, _, priv_key, pub_key = sample_keypair

    encrypted = encrypt_pdf_bytes(SAMPLE_PDF, "doc.pdf", pub_key)
    assert encrypted.startswith(MAGIC)

    decrypted = decrypt_pdf_bytes(encrypted, "doc.rsapdf", priv_key)
    assert decrypted == SAMPLE_PDF


@pytest.mark.parametrize(
    ("raw_data", "original_name", "expected_restored"),
    [
        (SAMPLE_DOCX, "laporan.docx", "laporan.docx"),
        (SAMPLE_PNG, "diagram.png", "diagram.png"),
        (SAMPLE_JPG, "foto_kamera.jpg", "foto_kamera.jpg"),
        (SAMPLE_WEBP, "poster.webp", "poster.webp"),
        (SAMPLE_SVG, "ikon.svg", "ikon.svg"),
        (SAMPLE_TXT, "catatan.txt", "catatan.txt"),
        (b"binary-content", "README", "README"),
        (SAMPLE_DOCX, "Laporan — Keuangan 2026.xlsx", "Laporan — Keuangan 2026.xlsx"),
        (SAMPLE_TXT, "../../etc/passwd.txt", "passwd.txt"),
    ],
)
def test_encrypt_decrypt_any_file_roundtrip(sample_keypair, raw_data, original_name, expected_restored):
    _, _, priv_key, pub_key = sample_keypair

    encrypted = encrypt_file_bytes(raw_data, original_name, pub_key)
    assert encrypted.startswith(MAGIC_FILE)
    # Original filename must not appear in plaintext inside encrypted blob
    assert expected_restored.encode("utf-8") not in encrypted

    decrypted, restored_name = decrypt_file_bytes(encrypted, "output.rsaenc", priv_key)
    assert decrypted == raw_data
    assert restored_name == expected_restored


def test_decrypt_file_supports_legacy_rsapdf(sample_keypair):
    _, _, priv_key, pub_key = sample_keypair

    legacy_blob = encrypt_pdf_bytes(SAMPLE_PDF, "arsip.pdf", pub_key)
    assert legacy_blob.startswith(MAGIC)

    decrypted, restored_name = decrypt_file_bytes(legacy_blob, "arsip.rsapdf", priv_key)
    assert decrypted == SAMPLE_PDF
    assert restored_name == "arsip_decrypted.pdf"


def test_reject_invalid_files_and_wrong_password(sample_keypair):
    priv_pem, _, _, pub_key = sample_keypair

    with pytest.raises(ValueError, match="Signature PDF tidak valid"):
        encrypt_pdf_bytes(b"NOT_A_PDF", "fake.pdf", pub_key)

    with pytest.raises(ValueError, match="maksimal 10 MB"):
        encrypt_pdf_bytes(b"%PDF-" + b"x" * MAX_FILE_SIZE, "big.pdf", pub_key)

    with pytest.raises(ValueError, match="lebih dari 0"):
        encrypt_file_bytes(b"", "empty.txt", pub_key)

    with pytest.raises(ValueError, match="maksimal 10 MB"):
        encrypt_file_bytes(b"x" * (MAX_FILE_SIZE + 1), "big.bin", pub_key)

    with pytest.raises(ValueError, match="Password salah"):
        load_private_key_bytes(priv_pem, "wrongpass")


def test_tampered_ciphertext_fails(sample_keypair):
    _, _, priv_key, pub_key = sample_keypair

    encrypted_pdf = bytearray(encrypt_pdf_bytes(SAMPLE_PDF, "doc.pdf", pub_key))
    encrypted_pdf[-1] ^= 0xFF
    with pytest.raises(ValueError, match="Dekripsi gagal"):
        decrypt_pdf_bytes(bytes(encrypted_pdf), "doc.rsapdf", priv_key)

    encrypted_any = bytearray(encrypt_file_bytes(SAMPLE_PNG, "foto.png", pub_key))
    encrypted_any[-1] ^= 0xFF
    with pytest.raises(ValueError, match="Dekripsi gagal"):
        decrypt_file_bytes(bytes(encrypted_any), "foto.rsaenc", priv_key)


def test_web_api_full_flow(temp_history_db):
    client = TestClient(web_app.app)

    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}

    index_res = client.get("/")
    assert index_res.status_code == 200
    assert "no-cache" in index_res.headers.get("cache-control", "")
    assert "encrypt-result-panel" in index_res.text
    assert "decrypt-result-panel" in index_res.text
    assert "formats-card" in index_res.text

    # Generate keys
    gen_res = client.post("/api/keys/generate", data={"password": "webpassword123"})
    assert gen_res.status_code == 200
    keys = gen_res.json()
    assert "BEGIN ENCRYPTED PRIVATE KEY" in keys["private_pem"]
    assert "BEGIN PUBLIC KEY" in keys["public_pem"]
    assert isinstance(keys["duration_ms"], (int, float)) and keys["duration_ms"] >= 0

    # 1) Encrypt a non-PDF file (.docx) with Unicode filename
    unicode_docx_name = "Laporan — 2026.docx"
    enc_res = client.post(
        "/api/encrypt",
        files={
            "public_key": ("rsa_public.pem", keys["public_pem"].encode(), "application/x-pem-file"),
            "file": (
                unicode_docx_name,
                SAMPLE_DOCX,
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ),
        },
    )
    assert enc_res.status_code == 200
    assert enc_res.content.startswith(MAGIC_FILE)
    assert f"filename*=UTF-8''{quote('Laporan — 2026.rsaenc', safe='')}" in enc_res.headers["content-disposition"]
    assert float(enc_res.headers["x-duration-ms"]) >= 0
    assert enc_res.headers["x-format"] == "RSADOC03"
    assert "AES-256-GCM" in enc_res.headers["x-algorithm"]

    # 2) Decrypt .rsaenc and verify original filename + exact bytes restored
    dec_res = client.post(
        "/api/decrypt",
        files={
            "private_key": ("rsa_private.pem", keys["private_pem"].encode(), "application/x-pem-file"),
            "cipher_file": ("Laporan — 2026.rsaenc", enc_res.content, "application/octet-stream"),
        },
        data={"password": "webpassword123"},
    )
    assert dec_res.status_code == 200
    assert dec_res.content == SAMPLE_DOCX
    assert f"filename*=UTF-8''{quote(unicode_docx_name, safe='')}" in dec_res.headers["content-disposition"]
    assert float(dec_res.headers["x-duration-ms"]) >= 0
    assert dec_res.headers["x-format"] == "RSADOC03"

    # 3) Decrypt a legacy RSAPDF02 (.rsapdf) file via /api/decrypt
    pub_key = load_public_key_bytes(keys["public_pem"].encode())
    legacy_rsapdf = encrypt_pdf_bytes(SAMPLE_PDF, "lama.pdf", pub_key)
    legacy_dec_res = client.post(
        "/api/decrypt",
        files={
            "private_key": ("rsa_private.pem", keys["private_pem"].encode(), "application/x-pem-file"),
            "cipher_file": ("lama.rsapdf", legacy_rsapdf, "application/octet-stream"),
        },
        data={"password": "webpassword123"},
    )
    assert legacy_dec_res.status_code == 200
    assert legacy_dec_res.content == SAMPLE_PDF
    assert legacy_dec_res.headers["content-type"].startswith("application/pdf")
    assert 'filename="lama_decrypted.pdf"' in legacy_dec_res.headers["content-disposition"]
    assert float(legacy_dec_res.headers["x-duration-ms"]) >= 0
    assert legacy_dec_res.headers["x-format"] == "RSAPDF02"

    # 4) Backward-compatible legacy field name `pdf_file` on /api/encrypt
    enc_pdf_res = client.post(
        "/api/encrypt",
        files={
            "public_key": ("rsa_public.pem", keys["public_pem"].encode(), "application/x-pem-file"),
            "pdf_file": ("sample.pdf", SAMPLE_PDF, "application/pdf"),
        },
    )
    assert enc_pdf_res.status_code == 200
    assert enc_pdf_res.content.startswith(MAGIC_FILE)

    # 5) History & stats check
    hist_res = client.get("/api/history")
    assert hist_res.status_code == 200
    payload = hist_res.json()
    items = payload["items"]
    stats = payload["stats"]
    assert len(items) == 5
    assert stats == {"total": 5, "encrypt_ok": 2, "decrypt_ok": 2}

    # Check recorded details for .docx encrypt & decrypt
    enc_docx_item = next(i for i in items if i["action"] == "Enkripsi File" and i["filename"] == unicode_docx_name)
    dec_docx_item = next(i for i in items if i["action"] == "Dekripsi File" and i["filename"] == "Laporan — 2026.rsaenc")
    legacy_dec_item = next(i for i in items if i["action"] == "Dekripsi File" and i["filename"] == "lama.rsapdf")

    assert enc_docx_item["details"]["format"] == "RSADOC03"
    assert enc_docx_item["details"]["file_type"] == ".docx"
    assert enc_docx_item["details"]["file_category"] == "Dokumen"
    assert enc_docx_item["details"]["upload_at"]
    assert enc_docx_item["details"]["process_start_at"]
    assert enc_docx_item["details"]["process_end_at"]
    assert enc_docx_item["details"]["wrapped_key_bytes"] == 384
    assert len(enc_docx_item["details"]["nonce_hex"]) == 24
    assert enc_docx_item["details"]["metadata_bytes"] > 0
    assert enc_docx_item["details"]["duration_ms"] == float(enc_res.headers["x-duration-ms"])

    assert dec_docx_item["details"]["format"] == "RSADOC03"
    assert dec_docx_item["details"]["file_category"] == "Dokumen"
    assert dec_docx_item["details"]["upload_at"]
    assert dec_docx_item["details"]["process_start_at"]
    assert dec_docx_item["details"]["process_end_at"]
    assert dec_docx_item["details"]["output_filename"] == unicode_docx_name
    assert dec_docx_item["details"]["nonce_hex"] == enc_docx_item["details"]["nonce_hex"]
    assert "Terverifikasi" in dec_docx_item["details"]["integrity"]
    assert dec_docx_item["details"]["duration_ms"] == float(dec_res.headers["x-duration-ms"])

    report_summary = payload["report_summary"]
    assert report_summary["total_processes"] == 4
    assert report_summary["success_count"] == 4
    assert report_summary["success_rate"] == 100.0
    assert "RSA-3072" in report_summary["conclusion_paragraph"]
    assert len(report_summary["conclusion_points"]) >= 3

    assert legacy_dec_item["details"]["format"] == "RSAPDF02"
    assert legacy_dec_item["details"]["output_filename"] == "lama_decrypted.pdf"
    assert "webpassword123" not in str(items)

    # 6) Failed decrypt records error detail without leaking password
    fail_res = client.post(
        "/api/decrypt",
        files={
            "private_key": ("rsa_private.pem", keys["private_pem"].encode(), "application/x-pem-file"),
            "cipher_file": ("Laporan — 2026.rsaenc", enc_res.content, "application/octet-stream"),
        },
        data={"password": "wrongpassword999"},
    )
    assert fail_res.status_code == 400
    latest = client.get("/api/history").json()["items"][0]
    assert latest["status"] == "Gagal"
    assert "Password salah" in latest["details"]["error"]
    assert "wrongpassword999" not in str(latest)

    # 7) Export PDF & Excel reports (all 12 columns + automatic conclusion)
    pdf_res = client.get("/api/history/export/pdf")
    assert pdf_res.status_code == 200
    assert pdf_res.headers["content-type"].startswith("application/pdf")
    assert pdf_res.content.startswith(b"%PDF-")
    assert len(pdf_res.content) > 1000
    assert "laporan_riwayat_" in pdf_res.headers["content-disposition"]

    dec_pdf_res = client.get("/api/history/export/pdf?operation=Dekripsi&status=Berhasil")
    assert dec_pdf_res.status_code == 200
    assert "laporan_dekripsi_" in dec_pdf_res.headers["content-disposition"]

    excel_res = client.get("/api/history/export/excel")
    assert excel_res.status_code == 200
    assert (
        excel_res.headers["content-type"]
        == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    wb = load_workbook(BytesIO(excel_res.content))
    ws = wb["Laporan Riwayat"]
    headers = [ws.cell(row=12, column=col).value for col in range(1, 13)]
    assert headers == report_exporter.REPORT_COLUMNS

    # 5 file operations recorded (2 encrypts + 2 decrypts + 1 failed decrypt); Generate Key excluded
    assert ws.cell(row=13, column=1).value == "01"
    assert ws.cell(row=13, column=2).value == unicode_docx_name
    assert ws.cell(row=13, column=3).value == "DOCX"
    assert ws.cell(row=13, column=4).value == "Dokumen"
    assert ws.cell(row=13, column=6).value == "Enkripsi"
    assert ws.cell(row=13, column=12).value == "Berhasil"
    assert ws.cell(row=17, column=12).value == "Gagal"

    all_sheet_text = "\n".join(
        str(ws.cell(row=r, column=1).value or "") for r in range(1, ws.max_row + 1)
    )
    assert "1. Detail per file" in all_sheet_text
    assert "2. Kesimpulan & Analisis" in all_sheet_text
    assert "RSA-3072" in all_sheet_text

    # Filtered export (?status=Gagal) returns only the 1 failed process
    fail_only_excel = client.get("/api/history/export/excel?status=Gagal")
    assert fail_only_excel.status_code == 200
    wb_fail = load_workbook(BytesIO(fail_only_excel.content))
    ws_fail = wb_fail["Laporan Riwayat"]
    assert ws_fail.cell(row=13, column=1).value == "01"
    assert ws_fail.cell(row=13, column=12).value == "Gagal"

    del_res = client.delete("/api/history")
    assert del_res.status_code == 200
    assert client.get("/api/history").json()["items"] == []

    # Empty history export returns 400 with clear message
    empty_pdf = client.get("/api/history/export/pdf")
    assert empty_pdf.status_code == 400
    assert "Belum ada data riwayat" in empty_pdf.json()["detail"]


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
    assert history_mod.get_stats() == {"total": 1, "encrypt_ok": 1, "decrypt_ok": 0}

    history_mod.add("Enkripsi File", "new.docx", "Berhasil", details={"input_size": 100, "output_size": 560})
    updated = history_mod.get_all()
    assert len(updated) == 2
    assert updated[0]["details"]["output_size"] == 560
    assert history_mod.get_stats() == {"total": 2, "encrypt_ok": 2, "decrypt_ok": 0}

    # Legacy records without upload_at/process_start_at still build and export PDF & Excel cleanly
    rows = report_exporter.build_report_rows(updated)
    assert len(rows) == 2
    assert rows[0]["filename_display"] == "old.pdf"
    assert rows[0]["file_format"] == "PDF"
    assert rows[0]["category"] == "Dokumen"
    assert rows[0]["upload_at"] == "2026-01-01 10:00:00.000"
    summary = report_exporter.build_report_summary(rows)
    assert report_exporter.generate_pdf_report(rows, summary).startswith(b"%PDF-")
    assert len(report_exporter.generate_excel_report(rows, summary)) > 1000
