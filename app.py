"""FastAPI web server for RSA Document Protector."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles

import history
from crypto_engine import (
    decrypt_pdf_with_details,
    encrypt_pdf_with_details,
    generate_keypair_bytes,
    load_private_key_bytes,
    load_public_key_bytes,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"

app = FastAPI(title="RSA Document Protector Web", version="1.1.0-web")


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
        duration_ms = round((time.perf_counter() - started) * 1000, 1)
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
            }
        )
    except ValueError as exc:
        duration_ms = round((time.perf_counter() - started) * 1000, 1)
        history.add(
            "Generate Key",
            "-",
            "Gagal",
            details={"error": str(exc), "duration_ms": duration_ms},
        )
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/encrypt")
async def api_encrypt_pdf(
    public_key: UploadFile = File(...),
    pdf_file: UploadFile = File(...),
) -> Response:
    """Encrypt an uploaded PDF using an uploaded RSA public key."""
    pdf_name = pdf_file.filename or "document.pdf"
    started = time.perf_counter()
    pdf_bytes = b""
    try:
        pub_bytes = await public_key.read()
        pdf_bytes = await pdf_file.read()
        key = load_public_key_bytes(pub_bytes)
        encrypted, details = encrypt_pdf_with_details(pdf_bytes, pdf_name, key)
        duration_ms = round((time.perf_counter() - started) * 1000, 1)
        out_name = f"{Path(pdf_name).stem or 'document'}.rsapdf"
        details["output_filename"] = out_name
        details["duration_ms"] = duration_ms
        history.add("Enkripsi PDF", pdf_name, "Berhasil", details=details)
        return Response(
            content=encrypted,
            media_type="application/octet-stream",
            headers={
                "Content-Disposition": f'attachment; filename="{out_name}"',
                "X-Source-Size": str(len(pdf_bytes)),
                "X-Output-Size": str(len(encrypted)),
            },
        )
    except ValueError as exc:
        duration_ms = round((time.perf_counter() - started) * 1000, 1)
        fail_details: dict[str, Any] = {"error": str(exc), "duration_ms": duration_ms}
        if pdf_bytes:
            fail_details["input_size"] = len(pdf_bytes)
        history.add("Enkripsi PDF", pdf_name, "Gagal", details=fail_details)
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/decrypt")
async def api_decrypt_pdf(
    private_key: UploadFile = File(...),
    cipher_file: UploadFile = File(...),
    password: str = Form(...),
) -> Response:
    """Decrypt an uploaded .rsapdf file using an uploaded RSA private key."""
    cipher_name = cipher_file.filename or "document.rsapdf"
    started = time.perf_counter()
    cipher_bytes = b""
    try:
        priv_bytes = await private_key.read()
        cipher_bytes = await cipher_file.read()
        key = load_private_key_bytes(priv_bytes, password)
        decrypted, details = decrypt_pdf_with_details(cipher_bytes, cipher_name, key)
        duration_ms = round((time.perf_counter() - started) * 1000, 1)
        out_name = f"{Path(cipher_name).stem or 'decrypted'}_decrypted.pdf"
        details["output_filename"] = out_name
        details["duration_ms"] = duration_ms
        history.add("Dekripsi PDF", cipher_name, "Berhasil", details=details)
        return Response(
            content=decrypted,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="{out_name}"',
                "X-Source-Size": str(len(cipher_bytes)),
                "X-Output-Size": str(len(decrypted)),
            },
        )
    except ValueError as exc:
        duration_ms = round((time.perf_counter() - started) * 1000, 1)
        fail_details: dict[str, Any] = {"error": str(exc), "duration_ms": duration_ms}
        if cipher_bytes:
            fail_details["input_size"] = len(cipher_bytes)
        history.add("Dekripsi PDF", cipher_name, "Gagal", details=fail_details)
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/history")
def api_get_history() -> dict[str, list[dict[str, Any]]]:
    """Return recorded activity history."""
    return {"items": history.get_all()}


@app.delete("/api/history")
def api_clear_history() -> dict[str, str]:
    """Clear all recorded activity history."""
    history.clear()
    return {"status": "cleared"}


if STATIC_DIR.exists():
    app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")
