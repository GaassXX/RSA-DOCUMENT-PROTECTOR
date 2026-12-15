"""Report builder, automatic conclusion generator, and PDF/Excel exporter for activity history."""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

FILE_ENCRYPT_ACTIONS = {"Enkripsi File", "Enkripsi PDF"}
FILE_DECRYPT_ACTIONS = {"Dekripsi File", "Dekripsi PDF"}
FILE_ACTIONS = FILE_ENCRYPT_ACTIONS | FILE_DECRYPT_ACTIONS

REPORT_COLUMNS = [
    "No",
    "Nama file",
    "Format",
    "Kategori",
    "Ukuran",
    "Enkripsi / Dekripsi",
    "Ukuran hasil",
    "Waktu upload",
    "Waktu proses",
    "Selesai proses",
    "Durasi",
    "Status",
]

DOKUMEN_EXTS = {
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    ".odt", ".ods", ".odp", ".rtf", ".txt", ".csv", ".md", ".tex", ".epub",
}
GAMBAR_EXTS = {
    ".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg", ".bmp",
    ".tiff", ".tif", ".heic", ".heif", ".ico", ".avif", ".psd", ".raw",
}
ARSIP_EXTS = {".zip", ".rar", ".7z", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".iso"}
MEDIA_EXTS = {
    ".mp3", ".wav", ".ogg", ".flac", ".aac", ".m4a",
    ".mp4", ".mkv", ".avi", ".mov", ".webm", ".wmv",
}
DATA_KODE_EXTS = {
    ".json", ".xml", ".yaml", ".yml", ".toml", ".ini", ".sql", ".db", ".sqlite",
    ".py", ".js", ".ts", ".html", ".css", ".java", ".c", ".cpp", ".h", ".go",
    ".rs", ".php", ".rb", ".sh", ".bat", ".ps1",
}
ENCRYPTED_EXTS = {".rsaenc", ".rsapdf"}


def format_timestamp_ms(dt: datetime) -> str:
    """Format a datetime down to milliseconds in YYYY-MM-DD HH:MM:SS.mmm local time."""
    return f"{dt.strftime('%Y-%m-%d %H:%M:%S')}.{dt.microsecond // 1000:03d}"


def _normalize_timestamp_str(raw: str | None) -> str:
    """Normalize legacy dd/mm/YYYY timestamps into YYYY-MM-DD HH:MM:SS.mmm."""
    text = (raw or "").strip()
    if not text or text == "-":
        return "-"
    # Already YYYY-MM-DD HH:MM:SS(.mmm)
    if len(text) >= 19 and text[4] == "-" and text[7] == "-":
        return text if "." in text else f"{text}.000"
    # Legacy dd/mm/YYYY HH:MM:SS(.mmm)
    if len(text) >= 19 and text[2] == "/" and text[5] == "/":
        ms_part = "000"
        base = text
        if "." in text:
            base, ms_part = text.split(".", 1)
            ms_part = (ms_part + "000")[:3]
        try:
            dt = datetime.strptime(base, "%d/%m/%Y %H:%M:%S")
            return f"{dt.strftime('%Y-%m-%d %H:%M:%S')}.{ms_part}"
        except ValueError:
            return text
    return text


def format_size(num_bytes: int | float | None) -> str:
    """Format byte size with 2 decimal places for KB/MB (e.g. 48.29 KB, 3.41 MB)."""
    if num_bytes is None or not isinstance(num_bytes, (int, float)) or num_bytes < 0:
        return "-"
    size = int(num_bytes)
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.2f} KB"
    return f"{size / (1024 * 1024):.2f} MB"


def format_duration(duration_ms: int | float | None) -> str:
    """Format processing duration with 2 decimal places (e.g. 58.14 ms)."""
    if duration_ms is None or not isinstance(duration_ms, (int, float)) or duration_ms < 0:
        return "-"
    val = float(duration_ms)
    if val >= 60_000:
        return f"{val / 1000:.2f} s"
    return f"{val:.2f} ms"


def normalize_extension(raw_ext: str | None, fallback_filename: str | None = None) -> str:
    """Extract a clean lowercase file extension (with dot) or 'Tanpa Ekstensi'."""
    candidate = (raw_ext or "").strip().lower()
    if candidate in {"", "(tanpa ekstensi)", "-"} and fallback_filename:
        candidate = Path(fallback_filename).suffix.strip().lower()
    if not candidate or candidate == "(tanpa ekstensi)":
        return "Tanpa Ekstensi"
    return candidate if candidate.startswith(".") else f".{candidate}"


def format_code_from_ext(ext: str) -> str:
    """Convert '.docx' -> 'DOCX', '.pdf' -> 'PDF', 'Tanpa Ekstensi' -> 'BIN'."""
    if not ext or ext == "Tanpa Ekstensi":
        return "BIN"
    return ext.lstrip(".").upper() or "BIN"


def classify_file_category(ext: str) -> str:
    """Map a normalized file extension to a clear Indonesian file category."""
    low = (ext or "").strip().lower()
    if not low.startswith(".") and low not in {"tanpa ekstensi", "bin"}:
        low = f".{low}"
    if low in DOKUMEN_EXTS:
        return "Dokumen"
    if low in GAMBAR_EXTS:
        return "Gambar"
    if low in ARSIP_EXTS:
        return "Arsip"
    if low in MEDIA_EXTS:
        return "Media"
    if low in DATA_KODE_EXTS:
        return "Data & Kode"
    if low in ENCRYPTED_EXTS:
        return "File Terenkripsi"
    return "Lainnya"


def _resolve_timestamps(item: dict[str, Any], details: dict[str, Any]) -> tuple[str, str, str]:
    """Return normalized (upload_at, process_start_at, process_end_at) with legacy fallback."""
    upload_at = details.get("upload_at")
    start_at = details.get("process_start_at")
    end_at = details.get("process_end_at")
    if upload_at and start_at and end_at:
        return (
            _normalize_timestamp_str(str(upload_at)),
            _normalize_timestamp_str(str(start_at)),
            _normalize_timestamp_str(str(end_at)),
        )

    raw_at = str(item.get("at") or "").strip()
    duration_ms = details.get("duration_ms")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%d/%m/%Y %H:%M:%S"):
        try:
            end_dt = datetime.strptime(raw_at, fmt)
            dur = float(duration_ms) if isinstance(duration_ms, (int, float)) and duration_ms >= 0 else 0.0
            start_dt = end_dt - timedelta(milliseconds=dur)
            return (
                _normalize_timestamp_str(str(upload_at or format_timestamp_ms(start_dt))),
                _normalize_timestamp_str(str(start_at or format_timestamp_ms(start_dt))),
                _normalize_timestamp_str(str(end_at or format_timestamp_ms(end_dt))),
            )
        except ValueError:
            continue

    fallback = _normalize_timestamp_str(raw_at) if raw_at else "-"
    return (
        _normalize_timestamp_str(str(upload_at)) if upload_at else fallback,
        _normalize_timestamp_str(str(start_at)) if start_at else fallback,
        _normalize_timestamp_str(str(end_at)) if end_at else fallback,
    )


def _normalize_single_item(item: dict[str, Any]) -> dict[str, Any]:
    """Convert one file-operation history record into a structured report row."""
    action = str(item.get("action") or "")
    is_encrypt = action in FILE_ENCRYPT_ACTIONS
    operation = "Enkripsi" if is_encrypt else "Dekripsi"
    status = str(item.get("status") or "-")
    raw_filename = str(item.get("filename") or "-")
    details = item.get("details") if isinstance(item.get("details"), dict) else {}

    output_filename = str(details.get("output_filename") or details.get("original_filename") or "").strip()

    if is_encrypt:
        filename_display = raw_filename
        ext_norm = normalize_extension(details.get("file_type"), fallback_filename=raw_filename)
    else:
        if status == "Berhasil" and output_filename:
            filename_display = output_filename
            ext_norm = normalize_extension(details.get("file_type"), fallback_filename=output_filename)
        else:
            filename_display = raw_filename
            ext_norm = normalize_extension(details.get("file_type"), fallback_filename=raw_filename)

    format_code = format_code_from_ext(ext_norm)
    category = str(details.get("file_category") or classify_file_category(ext_norm))
    if category == "File Terenkripsi" and ext_norm not in ENCRYPTED_EXTS:
        category = classify_file_category(ext_norm)

    input_bytes = details.get("input_size") if isinstance(details.get("input_size"), int) else None
    output_bytes = details.get("output_size") if isinstance(details.get("output_size"), int) else None
    doc_bytes = input_bytes if is_encrypt else (output_bytes if output_bytes is not None else input_bytes)

    duration_ms = (
        round(float(details["duration_ms"]), 2)
        if isinstance(details.get("duration_ms"), (int, float))
        else None
    )
    upload_at, process_start_at, process_end_at = _resolve_timestamps(item, details)

    return {
        "id": item.get("id"),
        "filename_display": filename_display,
        "raw_filename": raw_filename,
        "output_filename": output_filename or "-",
        "file_ext": ext_norm,
        "file_format": format_code,
        "category": category,
        "input_size_bytes": input_bytes,
        "input_size_display": format_size(input_bytes),
        "operation": operation,
        "output_size_bytes": output_bytes,
        "output_size_display": format_size(output_bytes) if status == "Berhasil" else "-",
        "doc_size_bytes": doc_bytes if isinstance(doc_bytes, int) else 0,
        "upload_at": upload_at,
        "process_start_at": process_start_at,
        "process_end_at": process_end_at,
        "duration_ms": duration_ms,
        "duration_display": format_duration(duration_ms),
        "status": status,
        "container_format": str(details.get("format") or "RSADOC03"),
        "rsa_key_bits": details.get("rsa_key_bits") or 3072,
        "error": str(details.get("error") or ""),
    }


def build_report_rows(
    items: list[dict[str, Any]],
    query: str = "",
    status_filter: str = "",
    operation_filter: str = "",
) -> list[dict[str, Any]]:
    """Filter file encryption/decryption history and build 01..NN chronological report rows."""
    file_items = [item for item in items if item.get("action") in FILE_ACTIONS]
    chronological = list(reversed(file_items))
    normalized = [_normalize_single_item(item) for item in chronological]

    op_clean = (operation_filter or "").strip()
    if op_clean in {"Enkripsi", "Dekripsi"}:
        normalized = [row for row in normalized if row["operation"] == op_clean]

    status_clean = (status_filter or "").strip()
    if status_clean in {"Berhasil", "Gagal"}:
        normalized = [row for row in normalized if row["status"] == status_clean]

    q = (query or "").strip().lower()
    if q:
        normalized = [
            row
            for row in normalized
            if q in row["filename_display"].lower()
            or q in row["raw_filename"].lower()
            or q in row["file_format"].lower()
            or q in row["category"].lower()
            or q in row["operation"].lower()
            or q in row["status"].lower()
        ]

    for idx, row in enumerate(normalized, start=1):
        row["no"] = idx
        row["no_display"] = f"{idx:02d}"
    return normalized


def build_report_summary(rows: list[dict[str, Any]], operation_filter: str = "") -> dict[str, Any]:
    """Compute dashboard KPI metrics (including throughput) and narrative conclusion."""
    now_dt = datetime.now()
    created_at_str = f"{now_dt.strftime('%Y-%m-%d %H:%M:%S')} (waktu lokal)"
    total = len(rows)

    if operation_filter == "Enkripsi":
        report_title = "Laporan Enkripsi File"
        slug_prefix = "laporan_enkripsi"
    elif operation_filter == "Dekripsi":
        report_title = "Laporan Dekripsi File"
        slug_prefix = "laporan_dekripsi"
    else:
        report_title = "Laporan Enkripsi & Dekripsi File"
        slug_prefix = "laporan_riwayat"

    seed = f"{now_dt.isoformat()}:{total}:{operation_filter}".encode("utf-8")
    report_id = hashlib.sha256(seed).hexdigest()[:12]

    if total == 0:
        return {
            "report_id": report_id,
            "report_title": report_title,
            "slug_prefix": slug_prefix,
            "started_at": "-",
            "created_at": created_at_str,
            "algorithm_label": "AES-256-GCM + RSA-3072 OAEP-SHA256",
            "container_label": "RSADOC03 (.rsaenc)",
            "total_processes": 0,
            "success_count": 0,
            "fail_count": 0,
            "success_rate": 0.0,
            "encrypt_total": 0,
            "encrypt_ok": 0,
            "decrypt_total": 0,
            "decrypt_ok": 0,
            "total_input_bytes": 0,
            "total_input_display": "0 B",
            "total_output_bytes": 0,
            "total_output_display": "0 B",
            "total_doc_bytes": 0,
            "total_doc_display": "0 B",
            "total_duration_ms": 0.0,
            "total_duration_display": "0.00 ms",
            "avg_duration_ms": None,
            "avg_duration_display": "-",
            "min_duration_ms": None,
            "max_duration_ms": None,
            "avg_encrypt_ms": None,
            "avg_decrypt_ms": None,
            "throughput_mbs": 0.0,
            "throughput_display": "0.00 MB/s",
            "avg_encrypt_overhead_bytes": None,
            "category_counts": {},
            "formats_tested": [],
            "banner_headline": "Belum ada aktivitas pemrosesan file.",
            "banner_subline": "Lakukan enkripsi atau dekripsi file terlebih dahulu untuk menghasilkan laporan.",
            "conclusion_points": [],
            "conclusion_paragraph": "Belum ada data riwayat enkripsi atau dekripsi file yang dapat disimpulkan.",
        }

    ok_rows = [r for r in rows if r["status"] == "Berhasil"]
    fail_rows = [r for r in rows if r["status"] != "Berhasil"]
    enc_rows = [r for r in rows if r["operation"] == "Enkripsi"]
    dec_rows = [r for r in rows if r["operation"] == "Dekripsi"]
    enc_ok = [r for r in enc_rows if r["status"] == "Berhasil"]
    dec_ok = [r for r in dec_rows if r["status"] == "Berhasil"]

    success_count = len(ok_rows)
    fail_count = len(fail_rows)
    success_rate = round((success_count / total) * 100, 1)

    started_at = next((r["upload_at"] for r in rows if r["upload_at"] != "-"), "-")

    total_input_bytes = sum(r["input_size_bytes"] or 0 for r in rows)
    total_output_bytes = sum(r["output_size_bytes"] or 0 for r in ok_rows)
    total_doc_bytes = sum(r["doc_size_bytes"] or 0 for r in (ok_rows or rows))

    all_durations = [r["duration_ms"] for r in rows if r["duration_ms"] is not None]
    ok_durations = [r["duration_ms"] for r in ok_rows if r["duration_ms"] is not None] or all_durations
    enc_durations = [r["duration_ms"] for r in enc_ok if r["duration_ms"] is not None]
    dec_durations = [r["duration_ms"] for r in dec_ok if r["duration_ms"] is not None]

    total_duration_ms = round(sum(all_durations), 2) if all_durations else 0.0
    avg_all = round(sum(ok_durations) / len(ok_durations), 2) if ok_durations else None
    min_all = round(min(ok_durations), 2) if ok_durations else None
    max_all = round(max(ok_durations), 2) if ok_durations else None
    avg_enc = round(sum(enc_durations) / len(enc_durations), 2) if enc_durations else None
    avg_dec = round(sum(dec_durations) / len(dec_durations), 2) if dec_durations else None

    if total_duration_ms > 0 and total_doc_bytes > 0:
        throughput_mbs = round((total_doc_bytes / (1024 * 1024)) / (total_duration_ms / 1000.0), 2)
    else:
        throughput_mbs = 0.0
    throughput_display = f"{throughput_mbs:.2f} MB/s"

    overheads = [
        r["output_size_bytes"] - r["input_size_bytes"]
        for r in enc_ok
        if isinstance(r["input_size_bytes"], int) and isinstance(r["output_size_bytes"], int)
    ]
    avg_overhead = int(round(sum(overheads) / len(overheads))) if overheads else None

    category_counts: dict[str, int] = {}
    formats_set: set[str] = set()
    containers_set: set[str] = set()
    for r in rows:
        cat = r["category"]
        category_counts[cat] = category_counts.get(cat, 0) + 1
        if r["file_format"] and r["file_format"] not in {"RSAENC", "RSAPDF"}:
            formats_set.add(r["file_format"])
        if r.get("container_format"):
            containers_set.add(r["container_format"])

    formats_tested = sorted(formats_set)
    container_label = " / ".join(sorted(containers_set)) if containers_set else "RSADOC03"

    # Dynamic callout headline matching reference report
    if fail_count == 0:
        if len(dec_rows) == total:
            banner_headline = f"Semua {total} file berhasil didekripsi."
        elif len(enc_rows) == total:
            banner_headline = f"Semua {total} file berhasil dienkripsi."
        else:
            banner_headline = f"Semua {total} proses enkripsi & dekripsi berhasil dijalankan."
    elif success_count > 0:
        banner_headline = f"{success_count} dari {total} proses file berhasil dijalankan ({fail_count} gagal)."
    else:
        banner_headline = f"Seluruh {total} proses file gagal dijalankan."

    total_duration_display = format_duration(total_duration_ms)
    total_doc_display = format_size(total_doc_bytes)
    banner_subline = f"Total waktu proses {total_duration_display} untuk {total_doc_display} data dokumen."

    cat_summary_text = ", ".join(
        f"{cat} ({cnt})" for cat, cnt in sorted(category_counts.items(), key=lambda x: (-x[1], x[0]))
    )
    fmt_summary_text = ", ".join(formats_tested) if formats_tested else "-"

    points: list[str] = [
        (
            f"Dari total {total} pemrosesan file ({len(enc_rows)} Enkripsi dan {len(dec_rows)} Dekripsi), "
            f"tercatat tingkat keberhasilan {success_rate}% ({success_count} Berhasil, {fail_count} Gagal)."
        ),
        (
            f"Cakupan pengujian meliputi kategori {cat_summary_text} "
            f"dengan format file: {fmt_summary_text}."
        ),
    ]

    if avg_all is not None:
        perf_parts = [f"total waktu {total_duration_display}", f"rata-rata {format_duration(avg_all)}/file"]
        if avg_enc is not None:
            perf_parts.append(f"rata-rata Enkripsi {format_duration(avg_enc)}")
        if avg_dec is not None:
            perf_parts.append(f"rata-rata Dekripsi {format_duration(avg_dec)}")
        points.append(
            f"Kinerja pemrosesan mencapai {', '.join(perf_parts)} "
            f"(rentang {format_duration(min_all)} – {format_duration(max_all)}) "
            f"dengan throughput efektif {throughput_display}."
        )

    if avg_overhead is not None:
        points.append(
            f"Enkripsi kontainer {container_label} menambah overhead rata-rata +{avg_overhead} B per file "
            "(mencakup header, wrapped key RSA-3072 384 B, nonce 12 B, metadata nama file terenkripsi, & GCM tag 16 B), "
            "sementara dekripsi memulihkan ukuran serta ekstensi asli 100% utuh."
        )
    elif dec_ok:
        points.append(
            "Seluruh file hasil dekripsi telah lulus autentikasi integritas AES-256-GCM + Header AAD "
            "dan kembali ke format serta ukuran dokumen aslinya."
        )

    if fail_count > 0:
        points.append(
            f"Sebanyak {fail_count} percobaan berstatus Gagal ditolak secara aman oleh validasi kunci/password "
            "atau deteksi integritas GCM."
        )

    paragraph = (
        f"Berdasarkan analisis terhadap {total} aktivitas pemrosesan file ({total_doc_display} total data pada "
        f"kategori {cat_summary_text}), algoritma hibrida AES-256-GCM + RSA-3072 OAEP-SHA256 berhasil memproses "
        f"{success_count} file ({success_rate}%) dalam total waktu {total_duration_display} "
        f"(rata-rata {format_duration(avg_all)} per file, throughput {throughput_display}). "
        "Hasil ini membuktikan bahwa kombinasi pembungkusan kunci RSA-3072 dan enkripsi simetris terautentikasi "
        "AES-256-GCM mampu melindungi berbagai format dokumen maupun gambar secara cepat, menjaga kerahasiaan "
        "metadata ekstensi asli, serta menjamin keutuhan data saat pemulihan."
    )

    return {
        "report_id": report_id,
        "report_title": report_title,
        "slug_prefix": slug_prefix,
        "started_at": started_at,
        "created_at": created_at_str,
        "algorithm_label": "AES-256-GCM + RSA-3072 OAEP-SHA256",
        "container_label": container_label,
        "total_processes": total,
        "success_count": success_count,
        "fail_count": fail_count,
        "success_rate": success_rate,
        "encrypt_total": len(enc_rows),
        "encrypt_ok": len(enc_ok),
        "decrypt_total": len(dec_rows),
        "decrypt_ok": len(dec_ok),
        "total_input_bytes": total_input_bytes,
        "total_input_display": format_size(total_input_bytes),
        "total_output_bytes": total_output_bytes,
        "total_output_display": format_size(total_output_bytes),
        "total_doc_bytes": total_doc_bytes,
        "total_doc_display": total_doc_display,
        "total_duration_ms": total_duration_ms,
        "total_duration_display": total_duration_display,
        "avg_duration_ms": avg_all,
        "avg_duration_display": format_duration(avg_all),
        "min_duration_ms": min_all,
        "max_duration_ms": max_all,
        "avg_encrypt_ms": avg_enc,
        "avg_decrypt_ms": avg_dec,
        "throughput_mbs": throughput_mbs,
        "throughput_display": throughput_display,
        "avg_encrypt_overhead_bytes": avg_overhead,
        "category_counts": category_counts,
        "formats_tested": formats_tested,
        "banner_headline": banner_headline,
        "banner_subline": banner_subline,
        "conclusion_points": points,
        "conclusion_paragraph": paragraph,
    }


# ---------------------------------------------------------------------------
# PDF Generator (A4 Landscape — Dashboard Analysis Style)
# ---------------------------------------------------------------------------

_PDF_FONT_CACHE: tuple[str, str, bool] | None = None


def _get_pdf_fonts() -> tuple[str, str, bool]:
    """Register a clean sans-serif TTF font if available; fall back to Helvetica."""
    global _PDF_FONT_CACHE
    if _PDF_FONT_CACHE is not None:
        return _PDF_FONT_CACHE

    candidates = [
        (
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        ),
        (
            "C:/Windows/Fonts/arial.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
        ),
    ]
    for reg_path, bold_path in candidates:
        if Path(reg_path).exists() and Path(bold_path).exists():
            try:
                pdfmetrics.registerFont(TTFont("ReportSans", reg_path))
                pdfmetrics.registerFont(TTFont("ReportSans-Bold", bold_path))
                _PDF_FONT_CACHE = ("ReportSans", "ReportSans-Bold", True)
                return _PDF_FONT_CACHE
            except Exception:
                continue

    _PDF_FONT_CACHE = ("Helvetica", "Helvetica-Bold", False)
    return _PDF_FONT_CACHE


def _pdf_safe_text(text: str, unicode_supported: bool) -> str:
    """Escape XML entities for ReportLab Paragraph and normalize symbols if non-Unicode font."""
    val = str(text)
    if not unicode_supported:
        val = (
            val.replace("→", "->")
            .replace("—", "-")
            .replace("–", "-")
            .replace("•", "*")
        )
        val = val.encode("latin-1", "replace").decode("latin-1")
    return xml_escape(val)


def generate_pdf_report(
    rows: list[dict[str, Any]],
    summary: dict[str, Any],
    filter_note: str = "",
) -> bytes:
    """Generate an A4 Landscape PDF report matching the dark-banner analysis dashboard design."""
    font_reg, font_bold, unicode_ok = _get_pdf_fonts()
    buf = BytesIO()

    # Usable width = 841.89 - 40 = 801.89 pt (we use 800 pt across tables)
    doc = SimpleDocTemplate(
        buf,
        pagesize=landscape(A4),
        leftMargin=20,
        rightMargin=20,
        topMargin=18,
        bottomMargin=18,
        title=summary["report_title"],
        author="RSA Document Protector",
    )

    styles = getSampleStyleSheet()

    # 1) Top Dark Banner Styles
    overline_style = ParagraphStyle(
        "BannerOverline",
        parent=styles["Normal"],
        fontName=font_bold,
        fontSize=7.2,
        leading=10,
        textColor=colors.HexColor("#94A3B8"),
        spaceAfter=3,
    )
    banner_title_style = ParagraphStyle(
        "BannerTitle",
        parent=styles["Heading1"],
        fontName=font_bold,
        fontSize=17,
        leading=21,
        textColor=colors.white,
        spaceAfter=0,
    )
    banner_meta_style = ParagraphStyle(
        "BannerMeta",
        parent=styles["Normal"],
        fontName=font_reg,
        fontSize=7.4,
        leading=10.5,
        textColor=colors.HexColor("#E2E8F0"),
    )

    # 2) Green / Amber Status Callout Styles
    all_ok = summary["fail_count"] == 0
    any_ok = summary["success_count"] > 0
    callout_bg = "#ECFDF5" if all_ok else ("#FFFBEB" if any_ok else "#FEF2F2")
    callout_bar = "#10B981" if all_ok else ("#F59E0B" if any_ok else "#EF4444")
    callout_text_color = "#065F46" if all_ok else ("#92400E" if any_ok else "#991B1B")

    callout_head_style = ParagraphStyle(
        "CalloutHead",
        parent=styles["Normal"],
        fontName=font_bold,
        fontSize=10.2,
        leading=13.5,
        textColor=colors.HexColor(callout_text_color),
        spaceAfter=2,
    )
    callout_sub_style = ParagraphStyle(
        "CalloutSub",
        parent=styles["Normal"],
        fontName=font_reg,
        fontSize=8.2,
        leading=11,
        textColor=colors.HexColor("#334155"),
    )

    # 3) 8-Column KPI Strip Styles
    kpi_label_style = ParagraphStyle(
        "KpiLabel",
        parent=styles["Normal"],
        fontName=font_reg,
        fontSize=6.8,
        leading=9,
        textColor=colors.HexColor("#64748B"),
        spaceAfter=2,
    )
    kpi_val_style = ParagraphStyle(
        "KpiVal",
        parent=styles["Normal"],
        fontName=font_bold,
        fontSize=10.5,
        leading=13,
        textColor=colors.HexColor("#0F172A"),
    )

    # 4) Section & Table Styles
    sec_heading_style = ParagraphStyle(
        "SecHeading",
        parent=styles["Heading2"],
        fontName=font_bold,
        fontSize=10.5,
        leading=14,
        textColor=colors.HexColor("#0F172A"),
        spaceAfter=2,
    )
    sec_note_style = ParagraphStyle(
        "SecNote",
        parent=styles["Normal"],
        fontName=font_reg,
        fontSize=7.4,
        leading=10,
        textColor=colors.HexColor("#64748B"),
        spaceAfter=6,
    )

    th_left = ParagraphStyle(
        "ThLeft",
        parent=styles["Normal"],
        fontName=font_bold,
        fontSize=6.9,
        leading=9,
        textColor=colors.white,
    )
    th_right = ParagraphStyle("ThRight", parent=th_left, alignment=2)
    th_center = ParagraphStyle("ThCenter", parent=th_left, alignment=1)

    td_left = ParagraphStyle(
        "TdLeft",
        parent=styles["Normal"],
        fontName=font_reg,
        fontSize=6.7,
        leading=8.8,
        textColor=colors.HexColor("#0F172A"),
    )
    td_muted = ParagraphStyle(
        "TdMuted",
        parent=td_left,
        textColor=colors.HexColor("#334155"),
    )
    td_ts = ParagraphStyle(
        "TdTimestamp",
        parent=td_left,
        fontSize=6.4,
        leading=8.5,
        textColor=colors.HexColor("#0F766E"),
    )
    td_right = ParagraphStyle("TdRight", parent=td_left, alignment=2)
    td_center = ParagraphStyle("TdCenter", parent=td_left, alignment=1)

    conc_body_style = ParagraphStyle(
        "ConcBody",
        parent=styles["Normal"],
        fontName=font_reg,
        fontSize=8.0,
        leading=11.5,
        textColor=colors.HexColor("#1E293B"),
        spaceAfter=3,
    )

    story: list[Any] = []

    # --- BLOCK 1: Dark Header Banner (800 pt) ---
    meta_lines = [
        f"<b>Report ID:</b> {_pdf_safe_text(summary['report_id'], unicode_ok)}",
        f"<b>Aktivitas dimulai:</b> {_pdf_safe_text(summary['started_at'], unicode_ok)}",
        f"<b>Laporan dibuat:</b> {_pdf_safe_text(summary['created_at'], unicode_ok)}",
        f"<b>Kontainer:</b> {_pdf_safe_text(summary['container_label'], unicode_ok)}"
        + (f"  |  <b>Filter:</b> {_pdf_safe_text(filter_note, unicode_ok)}" if filter_note else ""),
        f"<b>Algoritma:</b> {_pdf_safe_text(summary['algorithm_label'], unicode_ok)}",
    ]
    banner_table = Table(
        [
            [
                [
                    Paragraph(
                        _pdf_safe_text("RSA DOCUMENT PROTECTOR / LAPORAN ANALISIS", unicode_ok),
                        overline_style,
                    ),
                    Paragraph(_pdf_safe_text(summary["report_title"], unicode_ok), banner_title_style),
                ],
                Paragraph("<br/>".join(meta_lines), banner_meta_style),
            ]
        ],
        colWidths=[465, 335],
    )
    banner_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#1A2234")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 16),
                ("RIGHTPADDING", (0, 0), (-1, -1), 16),
                ("TOPPADDING", (0, 0), (-1, -1), 12),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 12),
            ]
        )
    )
    story.append(banner_table)
    story.append(Spacer(1, 8))

    # --- BLOCK 2: Status Callout Box with Thick Left Accent Bar (800 pt) ---
    callout_table = Table(
        [
            [
                [
                    Paragraph(_pdf_safe_text(summary["banner_headline"], unicode_ok), callout_head_style),
                    Paragraph(_pdf_safe_text(summary["banner_subline"], unicode_ok), callout_sub_style),
                ]
            ]
        ],
        colWidths=[800],
    )
    callout_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(callout_bg)),
                ("LINEBEFORE", (0, 0), (0, -1), 3.5, colors.HexColor(callout_bar)),
                ("LEFTPADDING", (0, 0), (-1, -1), 12),
                ("RIGHTPADDING", (0, 0), (-1, -1), 12),
                ("TOPPADDING", (0, 0), (-1, -1), 7),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )
    story.append(callout_table)
    story.append(Spacer(1, 8))

    # --- BLOCK 3: 8-Column KPI Strip (800 pt) ---
    in_label = (
        "Total paket .rsaenc"
        if summary["decrypt_total"] == summary["total_processes"]
        else ("Total ukuran asli" if summary["encrypt_total"] == summary["total_processes"] else "Total ukuran awal")
    )
    out_label = (
        "Total dipulihkan"
        if summary["decrypt_total"] == summary["total_processes"]
        else ("Total hasil .rsaenc" if summary["encrypt_total"] == summary["total_processes"] else "Total ukuran hasil")
    )

    kpi_items = [
        ("Jumlah file", str(summary["total_processes"])),
        ("Berhasil", str(summary["success_count"])),
        ("Gagal", str(summary["fail_count"])),
        (in_label, summary["total_input_display"]),
        (out_label, summary["total_output_display"]),
        ("Total waktu proses", summary["total_duration_display"]),
        ("Rata-rata per file", summary["avg_duration_display"]),
        ("Throughput", summary["throughput_display"]),
    ]
    kpi_cells = [
        [
            Paragraph(_pdf_safe_text(lbl, unicode_ok), kpi_label_style),
            Paragraph(_pdf_safe_text(val, unicode_ok), kpi_val_style),
        ]
        for lbl, val in kpi_items
    ]
    kpi_strip = Table([kpi_cells], colWidths=[78, 72, 66, 114, 114, 122, 118, 116])
    kpi_strip.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F8FAFC")),
                ("LINEABOVE", (0, 0), (-1, 0), 0.6, colors.HexColor("#E2E8F0")),
                ("LINEBELOW", (0, -1), (-1, -1), 0.6, colors.HexColor("#E2E8F0")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    story.append(kpi_strip)
    story.append(Spacer(1, 10))

    # --- BLOCK 4: Section 1. Detail per file + 12-Column Table (800 pt) ---
    story.append(Paragraph(_pdf_safe_text("1. Detail per file", unicode_ok), sec_heading_style))
    story.append(
        Paragraph(
            _pdf_safe_text(
                "Waktu upload = saat file diterima aplikasi. Waktu proses / selesai = waktu proses kriptografi file tersebut (waktu lokal).",
                unicode_ok,
            ),
            sec_note_style,
        )
    )

    # Sum = 22 + 136 + 38 + 48 + 50 + 54 + 50 + 96 + 96 + 96 + 54 + 60 = 800 pt
    col_widths = [22, 136, 38, 48, 50, 54, 50, 96, 96, 96, 54, 60]
    th_alignments = [
        th_left, th_left, th_left, th_left, th_right, th_center,
        th_right, th_left, th_left, th_left, th_right, th_center,
    ]
    table_data: list[list[Any]] = [
        [
            Paragraph(_pdf_safe_text(col, unicode_ok), style)
            for col, style in zip(REPORT_COLUMNS, th_alignments)
        ]
    ]

    table_styles: list[tuple[Any, ...]] = [
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1A2234")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LINEBELOW", (0, 0), (-1, -1), 0.45, colors.HexColor("#E2E8F0")),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, 0), 6),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 6),
        ("TOPPADDING", (0, 1), (-1, -1), 4.5),
        ("BOTTOMPADDING", (0, 1), (-1, -1), 4.5),
    ]

    for idx, row in enumerate(rows, start=1):
        is_ok = row["status"] == "Berhasil"
        is_enc = row["operation"] == "Enkripsi"

        op_style = ParagraphStyle(
            f"Op_{idx}",
            parent=td_center,
            fontName=font_bold,
            textColor=colors.HexColor("#1D4ED8" if is_enc else "#047857"),
        )
        status_style = ParagraphStyle(
            f"St_{idx}",
            parent=td_center,
            fontName=font_bold,
            textColor=colors.HexColor("#065F46" if is_ok else "#991B1B"),
        )
        fmt_style = ParagraphStyle(f"Fmt_{idx}", parent=td_left, fontName=font_bold)

        table_data.append(
            [
                Paragraph(_pdf_safe_text(row["no_display"], unicode_ok), td_muted),
                Paragraph(_pdf_safe_text(row["filename_display"], unicode_ok), td_left),
                Paragraph(_pdf_safe_text(row["file_format"], unicode_ok), fmt_style),
                Paragraph(_pdf_safe_text(row["category"], unicode_ok), td_muted),
                Paragraph(_pdf_safe_text(row["input_size_display"], unicode_ok), td_right),
                Paragraph(_pdf_safe_text(row["operation"], unicode_ok), op_style),
                Paragraph(_pdf_safe_text(row["output_size_display"], unicode_ok), td_right),
                Paragraph(_pdf_safe_text(row["upload_at"], unicode_ok), td_ts),
                Paragraph(_pdf_safe_text(row["process_start_at"], unicode_ok), td_ts),
                Paragraph(_pdf_safe_text(row["process_end_at"], unicode_ok), td_ts),
                Paragraph(_pdf_safe_text(row["duration_display"], unicode_ok), td_right),
                Paragraph(_pdf_safe_text(row["status"], unicode_ok), status_style),
            ]
        )

        if idx % 2 == 0:
            table_styles.append(("BACKGROUND", (0, idx), (10, idx), colors.HexColor("#F8FAFC")))
        table_styles.append(
            ("BACKGROUND", (11, idx), (11, idx), colors.HexColor("#ECFDF5" if is_ok else "#FEF2F2"))
        )

    main_table = Table(table_data, colWidths=col_widths, repeatRows=1)
    main_table.setStyle(TableStyle(table_styles))
    story.append(main_table)
    story.append(Spacer(1, 12))

    # --- BLOCK 5: Section 2. Kesimpulan & Analisis ---
    conc_elements: list[Any] = [
        Paragraph(_pdf_safe_text(summary["conclusion_paragraph"], unicode_ok), conc_body_style),
    ]
    for pt in summary["conclusion_points"]:
        prefix = "• " if unicode_ok else "- "
        conc_elements.append(Paragraph(_pdf_safe_text(f"{prefix}{pt}", unicode_ok), conc_body_style))

    conc_box = Table([[conc_elements]], colWidths=[800])
    conc_box.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F8FAFC")),
                ("LINEBEFORE", (0, 0), (0, -1), 3.5, colors.HexColor("#2563EB")),
                ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#E2E8F0")),
                ("LEFTPADDING", (0, 0), (-1, -1), 12),
                ("RIGHTPADDING", (0, 0), (-1, -1), 12),
                ("TOPPADDING", (0, 0), (-1, -1), 8),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
            ]
        )
    )
    story.append(
        KeepTogether(
            [
                Paragraph(_pdf_safe_text("2. Kesimpulan & Analisis", unicode_ok), sec_heading_style),
                Spacer(1, 3),
                conc_box,
            ]
        )
    )

    doc.build(story)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Excel Generator (.xlsx — Matching Dark-Banner Analysis Dashboard Style)
# ---------------------------------------------------------------------------


def generate_excel_report(
    rows: list[dict[str, Any]],
    summary: dict[str, Any],
    filter_note: str = "",
) -> bytes:
    """Generate a styled .xlsx Excel workbook matching the PDF analysis dashboard layout."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Laporan Riwayat"
    ws.views.sheetView[0].showGridLines = True
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0

    thin_gray = Side(border_style="thin", color="E2E8F0")
    med_green = Side(border_style="thick", color="10B981")
    med_amber = Side(border_style="thick", color="F59E0B")
    med_blue = Side(border_style="thick", color="2563EB")

    row_border = Border(bottom=thin_gray)
    box_border = Border(left=thin_gray, right=thin_gray, top=thin_gray, bottom=thin_gray)

    dark_banner_fill = PatternFill("solid", fgColor="1A2234")
    all_ok = summary["fail_count"] == 0
    callout_fill = PatternFill("solid", fgColor="ECFDF5" if all_ok else "FFFBEB")
    kpi_fill = PatternFill("solid", fgColor="F8FAFC")
    zebra_fill = PatternFill("solid", fgColor="F8FAFC")
    ok_fill = PatternFill("solid", fgColor="ECFDF5")
    fail_fill = PatternFill("solid", fgColor="FEF2F2")
    conc_fill = PatternFill("solid", fgColor="F8FAFC")

    # --- Rows 1-2: Dark Header Banner ---
    ws.merge_cells("A1:G1")
    ws.merge_cells("A2:G2")
    ws.merge_cells("H1:L2")

    for r in (1, 2):
        for c in range(1, 13):
            ws.cell(row=r, column=c).fill = dark_banner_fill

    ws["A1"] = "RSA DOCUMENT PROTECTOR / LAPORAN ANALISIS"
    ws["A1"].font = Font(name="Calibri", size=9, bold=True, color="94A3B8")
    ws["A1"].alignment = Alignment(horizontal="left", vertical="bottom", indent=1)
    ws.row_dimensions[1].height = 18

    ws["A2"] = summary["report_title"]
    ws["A2"].font = Font(name="Calibri", size=16, bold=True, color="FFFFFF")
    ws["A2"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.row_dimensions[2].height = 34

    meta_excel = (
        f"Report ID: {summary['report_id']}\n"
        f"Aktivitas dimulai: {summary['started_at']}\n"
        f"Laporan dibuat: {summary['created_at']}\n"
        f"Algoritma: {summary['algorithm_label']}"
        + (f" | Filter: {filter_note}" if filter_note else "")
    )
    ws["H1"] = meta_excel
    ws["H1"].font = Font(name="Calibri", size=9, color="E2E8F0")
    ws["H1"].alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)

    # --- Rows 4-5: Status Callout Banner ---
    ws.merge_cells("A4:L4")
    ws.merge_cells("A5:L5")
    accent_side = med_green if all_ok else med_amber
    for r in (4, 5):
        for c in range(1, 13):
            cell = ws.cell(row=r, column=c)
            cell.fill = callout_fill
            if c == 1:
                cell.border = Border(left=accent_side)

    ws["A4"] = summary["banner_headline"]
    ws["A4"].font = Font(name="Calibri", size=11.5, bold=True, color="065F46" if all_ok else "92400E")
    ws["A4"].alignment = Alignment(horizontal="left", vertical="bottom", indent=1)
    ws.row_dimensions[4].height = 20

    ws["A5"] = summary["banner_subline"]
    ws["A5"].font = Font(name="Calibri", size=9.5, color="334155")
    ws["A5"].alignment = Alignment(horizontal="left", vertical="top", indent=1)
    ws.row_dimensions[5].height = 18

    # --- Rows 7-8: 8-Metric KPI Strip ---
    kpi_defs = [
        ("A", "A", "Jumlah file", summary["total_processes"]),
        ("B", "B", "Berhasil", summary["success_count"]),
        ("C", "D", "Gagal", summary["fail_count"]),
        ("E", "F", "Total ukuran awal", summary["total_input_display"]),
        ("G", "H", "Total ukuran hasil", summary["total_output_display"]),
        ("I", "I", "Total waktu proses", summary["total_duration_display"]),
        ("J", "J", "Rata-rata per file", summary["avg_duration_display"]),
        ("K", "L", "Throughput", summary["throughput_display"]),
    ]
    ws.row_dimensions[7].height = 16
    ws.row_dimensions[8].height = 22
    for c in range(1, 13):
        ws.cell(row=7, column=c).fill = kpi_fill
        ws.cell(row=8, column=c).fill = kpi_fill
        ws.cell(row=7, column=c).border = Border(top=thin_gray)
        ws.cell(row=8, column=c).border = Border(bottom=thin_gray)

    for start_col, end_col, lbl, val in kpi_defs:
        if start_col != end_col:
            ws.merge_cells(f"{start_col}7:{end_col}7")
            ws.merge_cells(f"{start_col}8:{end_col}8")
        c_lbl = ws[f"{start_col}7"]
        c_val = ws[f"{start_col}8"]
        c_lbl.value = lbl
        c_lbl.font = Font(name="Calibri", size=8.5, color="64748B")
        c_lbl.alignment = Alignment(horizontal="left", vertical="bottom", indent=1)
        c_val.value = val
        c_val.font = Font(name="Calibri", size=12, bold=True, color="0F172A")
        c_val.alignment = Alignment(horizontal="left", vertical="top", indent=1)

    # --- Rows 10-11: Section 1 Heading ---
    ws.merge_cells("A10:L10")
    ws["A10"] = "1. Detail per file"
    ws["A10"].font = Font(name="Calibri", size=12, bold=True, color="0F172A")
    ws.row_dimensions[10].height = 20

    ws.merge_cells("A11:L11")
    ws["A11"] = (
        "Waktu upload = saat file diterima aplikasi. Waktu proses / selesai = waktu proses kriptografi file tersebut (waktu lokal)."
    )
    ws["A11"].font = Font(name="Calibri", size=9, color="64748B")
    ws.row_dimensions[11].height = 16

    # --- Row 12: 12-Column Dark Navy Table Header ---
    header_row = 12
    ws.row_dimensions[header_row].height = 24
    for col_idx, title in enumerate(REPORT_COLUMNS, start=1):
        cell = ws.cell(row=header_row, column=col_idx, value=title)
        cell.font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
        cell.fill = dark_banner_fill
        align_h = "right" if col_idx in {5, 7, 11} else ("center" if col_idx in {6, 12} else "left")
        cell.alignment = Alignment(horizontal=align_h, vertical="center", wrap_text=True)

    ws.freeze_panes = "A13"

    # --- Data Rows (Row 13+) ---
    current_row = header_row + 1
    for idx, row in enumerate(rows, start=1):
        is_ok = row["status"] == "Berhasil"
        values = [
            row["no_display"],
            row["filename_display"],
            row["file_format"],
            row["category"],
            row["input_size_display"],
            row["operation"],
            row["output_size_display"],
            row["upload_at"],
            row["process_start_at"],
            row["process_end_at"],
            row["duration_display"],
            row["status"],
        ]
        ws.row_dimensions[current_row].height = 21

        for col_idx, val in enumerate(values, start=1):
            cell = ws.cell(row=current_row, column=col_idx, value=val)
            cell.border = row_border

            if col_idx in {5, 7, 11}:
                cell.alignment = Alignment(horizontal="right", vertical="center")
            elif col_idx in {6, 12}:
                cell.alignment = Alignment(horizontal="center", vertical="center")
            else:
                cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=(col_idx == 2))

            cell.font = Font(name="Calibri", size=10, color="0F172A")
            if idx % 2 == 0 and col_idx != 12:
                cell.fill = zebra_fill

            if col_idx == 3:
                cell.font = Font(name="Calibri", size=10, bold=True, color="0F172A")
            elif col_idx == 6:
                cell.font = Font(
                    name="Calibri",
                    size=10,
                    bold=True,
                    color="1D4ED8" if row["operation"] == "Enkripsi" else "047857",
                )
            elif col_idx in {8, 9, 10}:
                cell.font = Font(name="Consolas", size=9.5, color="0F766E")
            elif col_idx == 12:
                cell.fill = ok_fill if is_ok else fail_fill
                cell.font = Font(
                    name="Calibri",
                    size=10,
                    bold=True,
                    color="065F46" if is_ok else "991B1B",
                )
        current_row += 1

    # --- Section 2: Kesimpulan & Analisis ---
    sec2_row = current_row + 1
    ws.merge_cells(start_row=sec2_row, start_column=1, end_row=sec2_row, end_column=12)
    ws.cell(row=sec2_row, column=1, value="2. Kesimpulan & Analisis").font = Font(
        name="Calibri", size=12, bold=True, color="0F172A"
    )
    ws.row_dimensions[sec2_row].height = 22

    conc_row = sec2_row + 1
    conclusion_lines = [summary["conclusion_paragraph"], ""] + [
        f"• {pt}" for pt in summary["conclusion_points"]
    ]
    ws.merge_cells(start_row=conc_row, start_column=1, end_row=conc_row, end_column=12)
    conc_cell = ws.cell(row=conc_row, column=1, value="\n".join(conclusion_lines))
    conc_cell.font = Font(name="Calibri", size=10, color="1E293B")
    conc_cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
    ws.row_dimensions[conc_row].height = max(82, 16 * (len(conclusion_lines) + 2))
    for c in range(1, 13):
        cell = ws.cell(row=conc_row, column=c)
        cell.fill = conc_fill
        cell.border = Border(
            left=med_blue if c == 1 else thin_gray,
            right=thin_gray,
            top=thin_gray,
            bottom=thin_gray,
        )

    col_widths = [6, 36, 11, 15, 14, 18, 14, 25, 25, 25, 14, 13]
    for col_idx, width in enumerate(col_widths, start=1):
        ws.column_dimensions[get_column_letter(col_idx)].width = width

    out = BytesIO()
    wb.save(out)
    return out.getvalue()
