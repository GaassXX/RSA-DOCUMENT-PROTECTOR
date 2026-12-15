"""FastAPI web server for RSA Document Protector."""

from __future__ import annotations

import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

import history
import report_exporter
from crypto_engine import (
    MAX_CIPHER_OVERHEAD,
    MAX_FILE_SIZE,
    decrypt_file_with_details,
    encrypt_file_with_details,
    generate_keypair_bytes,
    load_private_key_bytes,
    load_public_key_bytes,
    make_encrypted_filename,
    sanitize_filename,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_KEY_SIZE = 64 * 1024  # 64 KB
READ_CHUNK_SIZE = 256 * 1024  # 256 KB

app = FastAPI(title="RSA Document Protector Web", version="1.2.0-web")


@app.middleware("http")
async def add_static_no_cache_headers(request: Request, call_next: Any) -> Response:
    """Ensure browser always revalidates static HTML/CSS/JS assets on refresh."""
    response = await call_next(request)
    if not request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-cache, must-revalidate"
    return response


async def _read_upload_limited(upload: UploadFile, max_bytes: int, error_message: str) -> bytes:
    """Read an uploaded file in chunks and reject early if it exceeds max_bytes."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await upload.read(READ_CHUNK_SIZE)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise ValueError(error_message)
        chunks.append(chunk)
    return b"".join(chunks)


def _build_content_disposition(filename: str) -> str:
    """Build a safe RFC 5987 Content-Disposition header supporting Unicode filenames."""
    safe = sanitize_filename(filename, fallback="file")
    ascii_fallback = safe.encode("ascii", "ignore").decode("ascii")
    ascii_fallback = re.sub(r'["\\;\r\n]', "_", ascii_fallback).strip() or "download"
    encoded_utf8 = quote(safe, safe="")
    return f"attachment; filename=\"{ascii_fallback}\"; filename*=UTF-8''{encoded_utf8}"


@app.get("/api/health")
def health_check() -> dict[str, str]:
    """Simple health check endpoint."""
    return {"status": "ok"}


@app.post("/api/keys/generate")
def api_generate_keys(password: str = Form(...)) -> JSONResponse:
    """Generate an RSA-3072 key pair and return PEM contents as JSON."""
    started = time.perf_counter()
    try:
        private_pem, public_pem = generate_keypair_bytes(password)
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        history.add(
            "Generate Key",
            "rsa_private.pem / rsa_public.pem",
            "Berhasil",
            details={
                "algorithm": "RSA-3072 (e = 65537)",
                "rsa_key_bits": 3072,
                "private_key_format": "PKCS#8 (BestAvailableEncryption)",
                "public_key_format": "SubjectPublicKeyInfo (PEM)",
                "output_size": len(private_pem) + len(public_pem),
                "duration_ms": duration_ms,
                "steps": [
                    "Validasi panjang password minimal 8 karakter",
                    "Generate pasangan kunci RSA-3072 (e = 65537)",
                    "Enkripsi private key ke format PKCS#8 PEM",
                    "Ekspor public key ke format SubjectPublicKeyInfo PEM",
                ],
            },
        )
        return JSONResponse(
            {
                "private_pem": private_pem.decode("utf-8"),
                "public_pem": public_pem.decode("utf-8"),
                "private_filename": "rsa_private.pem",
                "public_filename": "rsa_public.pem",
                "duration_ms": duration_ms,
            }
        )
    except ValueError as exc:
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        history.add(
            "Generate Key",
            "-",
            "Gagal",
            details={"error": str(exc), "duration_ms": duration_ms},
        )
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/encrypt")
async def api_encrypt_file(
    public_key: UploadFile = File(...),
    file: UploadFile | None = File(default=None),
    pdf_file: UploadFile | None = File(default=None),
) -> Response:
    """Encrypt any uploaded file using an uploaded RSA public key into .rsaenc (RSADOC03)."""
    target_upload = file or pdf_file
    if target_upload is None:
        raise HTTPException(status_code=400, detail="File yang akan dienkripsi wajib dipilih.")

    file_name = sanitize_filename(target_upload.filename, fallback="document")
    upload_at = report_exporter.format_timestamp_ms(datetime.now())
    started = time.perf_counter()
    process_start_at = upload_at
    raw_bytes = b""
    try:
        pub_bytes = await _read_upload_limited(
            public_key, MAX_KEY_SIZE, "Ukuran file public key melebihi batas wajar."
        )
        raw_bytes = await _read_upload_limited(
            target_upload, MAX_FILE_SIZE, "Ukuran file harus lebih dari 0 dan maksimal 10 MB."
        )
        process_start_at = report_exporter.format_timestamp_ms(datetime.now())

        def _do_encrypt() -> tuple[bytes, dict[str, Any]]:
            key = load_public_key_bytes(pub_bytes)
            return encrypt_file_with_details(raw_bytes, file_name, key)

        encrypted, details = await run_in_threadpool(_do_encrypt)
        process_end_at = report_exporter.format_timestamp_ms(datetime.now())
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        out_name = make_encrypted_filename(file_name)
        norm_ext = report_exporter.normalize_extension(details.get("file_type"), fallback_filename=file_name)
        details["output_filename"] = out_name
        details["file_category"] = report_exporter.classify_file_category(norm_ext)
        details["upload_at"] = upload_at
        details["process_start_at"] = process_start_at
        details["process_end_at"] = process_end_at
        details["duration_ms"] = duration_ms
        await run_in_threadpool(history.add, "Enkripsi File", file_name, "Berhasil", details)
        return Response(
            content=encrypted,
            media_type="application/octet-stream",
            headers={
                "Content-Disposition": _build_content_disposition(out_name),
                "X-Source-Size": str(len(raw_bytes)),
                "X-Output-Size": str(len(encrypted)),
                "X-Duration-Ms": str(duration_ms),
                "X-Format": str(details["format"]),
                "X-Algorithm": str(details["algorithm"]),
            },
        )
    except ValueError as exc:
        process_end_at = report_exporter.format_timestamp_ms(datetime.now())
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        norm_ext = report_exporter.normalize_extension(None, fallback_filename=file_name)
        fail_details: dict[str, Any] = {
            "error": str(exc),
            "file_type": norm_ext,
            "file_category": report_exporter.classify_file_category(norm_ext),
            "upload_at": upload_at,
            "process_start_at": process_start_at,
            "process_end_at": process_end_at,
            "duration_ms": duration_ms,
        }
        if raw_bytes:
            fail_details["input_size"] = len(raw_bytes)
        await run_in_threadpool(history.add, "Enkripsi File", file_name, "Gagal", fail_details)
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/decrypt")
async def api_decrypt_file(
    private_key: UploadFile = File(...),
    cipher_file: UploadFile = File(...),
    password: str = Form(...),
) -> Response:
    """Decrypt an uploaded .rsaenc (RSADOC03) or legacy .rsapdf (RSAPDF02) file."""
    cipher_name = sanitize_filename(cipher_file.filename, fallback="document.rsaenc")
    upload_at = report_exporter.format_timestamp_ms(datetime.now())
    started = time.perf_counter()
    process_start_at = upload_at
    cipher_bytes = b""
    try:
        priv_bytes = await _read_upload_limited(
            private_key, MAX_KEY_SIZE, "Ukuran file private key melebihi batas wajar."
        )
        cipher_bytes = await _read_upload_limited(
            cipher_file,
            MAX_FILE_SIZE + MAX_CIPHER_OVERHEAD,
            "File terenkripsi melewati batas wajar.",
        )
        process_start_at = report_exporter.format_timestamp_ms(datetime.now())

        def _do_decrypt() -> tuple[bytes, str, dict[str, Any]]:
            key = load_private_key_bytes(priv_bytes, password)
            return decrypt_file_with_details(cipher_bytes, cipher_name, key)

        decrypted, restored_name, details = await run_in_threadpool(_do_decrypt)
        process_end_at = report_exporter.format_timestamp_ms(datetime.now())
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        norm_ext = report_exporter.normalize_extension(details.get("file_type"), fallback_filename=restored_name)
        details["output_filename"] = restored_name
        details["file_category"] = report_exporter.classify_file_category(norm_ext)
        details["upload_at"] = upload_at
        details["process_start_at"] = process_start_at
        details["process_end_at"] = process_end_at
        details["duration_ms"] = duration_ms
        await run_in_threadpool(history.add, "Dekripsi File", cipher_name, "Berhasil", details)
        return Response(
            content=decrypted,
            media_type=details.get("mime_type") or "application/octet-stream",
            headers={
                "Content-Disposition": _build_content_disposition(restored_name),
                "X-Source-Size": str(len(cipher_bytes)),
                "X-Output-Size": str(len(decrypted)),
                "X-Duration-Ms": str(duration_ms),
                "X-Format": str(details["format"]),
                "X-Algorithm": str(details["algorithm"]),
            },
        )
    except ValueError as exc:
        process_end_at = report_exporter.format_timestamp_ms(datetime.now())
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        norm_ext = report_exporter.normalize_extension(None, fallback_filename=cipher_name)
        fail_details: dict[str, Any] = {
            "error": str(exc),
            "file_type": norm_ext,
            "file_category": report_exporter.classify_file_category(norm_ext),
            "upload_at": upload_at,
            "process_start_at": process_start_at,
            "process_end_at": process_end_at,
            "duration_ms": duration_ms,
        }
        if cipher_bytes:
            fail_details["input_size"] = len(cipher_bytes)
        await run_in_threadpool(history.add, "Dekripsi File", cipher_name, "Gagal", fail_details)
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _build_filtered_report(
    q: str = "",
    status: str = "",
    operation: str = "",
) -> tuple[list[dict[str, Any]], dict[str, Any], str]:
    """Build filtered report rows and summary or raise 400 when no matching file records exist."""
    all_items = history.get_all(limit=None)
    rows = report_exporter.build_report_rows(
        all_items,
        query=q,
        status_filter=status,
        operation_filter=operation,
    )
    if not rows:
        raise HTTPException(
            status_code=400,
            detail="Belum ada data riwayat enkripsi atau dekripsi yang cocok untuk dibuat laporan.",
        )
    summary = report_exporter.build_report_summary(rows, operation_filter=operation)
    notes: list[str] = []
    if operation in {"Enkripsi", "Dekripsi"}:
        notes.append(f"Operasi={operation}")
    if status in {"Berhasil", "Gagal"}:
        notes.append(f"Status={status}")
    if q.strip():
        notes.append(f'Pencarian="{q.strip()}"')
    return rows, summary, ", ".join(notes)


@app.get("/api/history")
def api_get_history(q: str = "", status: str = "", operation: str = "") -> dict[str, Any]:
    """Return recorded activity history, aggregate statistics, and report conclusion summary."""
    items = history.get_all()
    all_items = history.get_all(limit=None)
    report_rows = report_exporter.build_report_rows(
        all_items,
        query=q,
        status_filter=status,
        operation_filter=operation,
    )
    report_summary = report_exporter.build_report_summary(report_rows, operation_filter=operation)
    return {
        "items": items,
        "stats": history.get_stats(),
        "report_summary": report_summary,
    }


@app.get("/api/history/export/pdf")
def api_export_history_pdf(q: str = "", status: str = "", operation: str = "") -> Response:
    """Export file encryption/decryption history report with conclusion as A4 Landscape PDF."""
    rows, summary, filter_note = _build_filtered_report(q=q, status=status, operation=operation)
    pdf_bytes = report_exporter.generate_pdf_report(rows, summary, filter_note=filter_note)
    out_name = f"{summary['slug_prefix']}_{summary['report_id']}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": _build_content_disposition(out_name)},
    )


@app.get("/api/history/export/excel")
def api_export_history_excel(q: str = "", status: str = "", operation: str = "") -> Response:
    """Export file encryption/decryption history report with conclusion as .xlsx Excel."""
    rows, summary, filter_note = _build_filtered_report(q=q, status=status, operation=operation)
    xlsx_bytes = report_exporter.generate_excel_report(rows, summary, filter_note=filter_note)
    out_name = f"{summary['slug_prefix']}_{summary['report_id']}.xlsx"
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": _build_content_disposition(out_name)},
    )


@app.delete("/api/history")
def api_clear_history() -> dict[str, str]:
    """Clear all recorded activity history."""
    history.clear()
    return {"status": "cleared"}


if STATIC_DIR.exists():
    app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")
