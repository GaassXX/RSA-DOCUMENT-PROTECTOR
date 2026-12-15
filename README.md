# RSA Document Protector — Web Edition

Aplikasi web untuk enkripsi dan dekripsi **semua jenis & format file** — dokumen (`.pdf`, `.docx`, `.xlsx`, `.pptx`, `.txt`, `.csv`), gambar (`.jpg`/`.jpeg`, `.png`, `.webp`, `.gif`, `.svg`, `.bmp`, `.tiff`, `.heic`), arsip (`.zip`, `.rar`, `.7z`), hingga kode/audio/data biner lainnya — menggunakan **kriptografi hibrida** (**RSA-3072 OAEP/SHA-256** + **AES-256-GCM**). Dirancang dengan antarmuka web modern berbasis FastAPI dan Vanilla HTML/CSS/JS, menggunakan format `.rsaenc` (`RSADOC03`) yang menyimpan nama & ekstensi asli secara terenkripsi serta tetap kompatibel penuh untuk mendekripsi format `.rsapdf` (`RSAPDF02`) lama.

![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115%2B-009688?logo=fastapi&logoColor=white)
![Cryptography](https://img.shields.io/badge/RSA--3072-AES--256--GCM-2563EB)

---

## Fitur Utama

- **Generate RSA-3072 Key Pair**: Membuat `rsa_private.pem` (format PKCS#8 terenkripsi password minimal 8 karakter) dan `rsa_public.pem`, lengkap dengan indikator kekuatan password.
- **Enkripsi Semua Jenis File (`RSADOC03`)**: Mengenkripsi file apa pun pada level biner (maksimal **10 MB**) — mulai dari dokumen kantor, semua format gambar (`.jpg`, `.jpeg`, `.png`, `.webp`, `.gif`, `.svg`, `.bmp`, `.tiff`, `.heic`, `.ico`), arsip, media, hingga file tanpa ekstensi — menjadi file `.rsaenc` melalui area upload *drag-and-drop*. Nama dan ekstensi file asli ikut dienkripsi di dalam payload.
- **Dekripsi Otomatis (`.rsaenc` & `.rsapdf`)**: Memulihkan file `.rsaenc` (`RSADOC03`) kembali ke nama & ekstensi aslinya secara otomatis, sekaligus tetap kompatibel mendekripsi file `.rsapdf` (`RSAPDF02`) lama dengan verifikasi integritas GCM + AAD.
- **Waktu Pemrosesan & Ringkasan Hasil Langsung**: Menampilkan waktu pemrosesan (`ms` / `detik`) dan perubahan ukuran file secara langsung pada halaman Enkripsi File, Dekripsi File, Generate Key, maupun detail Riwayat Aktivitas.
- **Riwayat Aktivitas, Kesimpulan & Laporan PDF/Excel**: Mencatat riwayat aktivitas secara lokal di SQLite (`data/history.db`), menyajikan kesimpulan performa otomatis, serta mendukung unduhan laporan **PDF (A4 Landscape)** dan **Excel (`.xlsx`)** berisi 12 kolom (`No`, `Nama File`, `Format`, `Kategori`, `Ukuran`, `Enkripsi / Dekripsi`, `Ukuran Hasil`, `Waktu Upload`, `Waktu Proses`, `Selesai Proses`, `Durasi`, `Status`) beserta kesimpulan.
- **API Dokumentasi Otomatis**: Endpoint REST tersedia beserta dokumentasi interaktif Swagger UI di `/docs`.

---

## Arsitektur Sistem

Aplikasi ini dibangun dengan pola **Client–Server Monolith (REST API)** yang dipadukan dengan skema **Hybrid Encryption**:

| Lapisan | Teknologi | Peran |
| :--- | :--- | :--- |
| **Frontend** | Vanilla HTML, CSS, JavaScript (`static/`) | Antarmuka web responsif (tanpa framework), berkomunikasi dengan backend melalui REST API (`/api/*`). |
| **Backend** | Python + FastAPI + Uvicorn (`app.py`) | Melayani frontend statis, memvalidasi file/kunci, dan menyediakan endpoint REST API beserta Swagger UI (`/docs`). |
| **Crypto Engine** | `cryptography` (`crypto_engine.py`) | Enkripsi hibrida **RSA-3072 (OAEP/SHA-256)** untuk membungkus kunci dan **AES-256-GCM** untuk mengenkripsi isi & metadata file. |
| **Database** | SQLite (`data/history.db`, `history.py`) | Penyimpanan lokal ringan untuk mencatat riwayat aktivitas enkripsi, dekripsi, dan pembuatan kunci. |

```mermaid
flowchart LR
    UI["Frontend (HTML/CSS/JS)"] -->|REST API /api/*| API["Backend (FastAPI + Uvicorn)"]
    API --> CE["Crypto Engine (RSA-3072 + AES-256-GCM)"]
    API --> DB[("SQLite (data/history.db)")]
```

---

## Arsitektur Kriptografi

Aplikasi menggunakan skema **Hybrid Encryption** agar aman sekaligus cepat untuk file berukuran hingga 10 MB:

1. **Key Generation**: Pasangan kunci **RSA-3072** (`e = 65537`). Private key dilindungi dengan `BestAvailableEncryption` (PKCS#8).
2. **Enkripsi (`RSADOC03` / `.rsaenc`)**:
   - Menyematkan metadata JSON nama & MIME type file asli di awal plaintext (terenkripsi bersama isi file sehingga ekstensi asli tidak bocor).
   - Membuat kunci simetris acak **AES-256** dan **Nonce 12-byte** (`os.urandom`).
   - Membungkus kunci AES menggunakan **RSA-OAEP** (`MGF1(SHA-256)` + `SHA-256`).
   - Mengenkripsi payload (`meta_len + meta_json + file_bytes`) dengan **AES-256-GCM**, di mana seluruh header (`MAGIC + wrapped_len + wrapped_key + nonce`) ikut diautentikasi sebagai **AAD** (*Additional Authenticated Data*).
3. **Dekripsi (`.rsaenc` & `.rsapdf`)**:
   - Mendeteksi otomatis magic header `RSADOC03` atau `RSAPDF02`.
   - Membuka kunci AES dengan private key, mendekripsi serta memverifikasi authentication tag GCM + AAD, lalu memulihkan nama & ekstensi file asli. Jika kunci salah atau file dimodifikasi (walaupun 1 bit), proses akan ditolak.

### Struktur Binary `.rsaenc` (`RSADOC03`)

| Bagian | Ukuran | Keterangan |
| :--- | :--- | :--- |
| `MAGIC` | 8 byte | Penanda format: `RSADOC03` (format lama: `RSAPDF02`) |
| `wrapped_len` | 2 byte | Panjang kunci AES terbungkus (big-endian `uint16`) |
| `wrapped_key` | `wrapped_len` byte | Kunci AES-256 hasil enkripsi RSA-3072 OAEP |
| `nonce` | 12 byte | IV/Nonce unik untuk AES-256-GCM |
| `ciphertext + tag` | Variabel | Enkripsi dari `[4B meta_len + meta_json + file_bytes]` + GCM tag (16 byte) |

---

## Struktur Proyek

```text
kriptografi/
├── app.py                  # Server FastAPI & endpoint REST API
├── crypto_engine.py        # Engine kriptografi RSA-3072 OAEP + AES-256-GCM (RSADOC03 & RSAPDF02)
├── history.py              # Penyimpanan riwayat aktivitas & statistik berbasis SQLite
├── report_exporter.py      # Generator kesimpulan otomatis serta ekspor laporan PDF & Excel (12 kolom)
├── pytest.ini              # Konfigurasi pythonpath untuk pytest
├── requirements.txt        # Daftar dependensi Python
├── static/                 # Frontend (HTML, CSS, JS murni)
│   ├── index.html
│   ├── styles.css
│   └── app.js
└── tests/
    └── test_crypto.py      # Unit test & integrasi API
```

---

## Instalasi & Menjalankan Aplikasi

### 1. Clone Repository & Buat Virtual Environment

```bash
git clone <url-repository-anda>
cd kriptografi
python3 -m venv .venv
source .venv/bin/activate        # Di Windows PowerShell: .venv\Scripts\Activate.ps1
```

### 2. Install Dependensi

```bash
pip install -r requirements.txt
```

### 3. Jalankan Server Web

```bash
uvicorn app:app --host 127.0.0.1 --port 8000
```

Buka browser dan kunjungi:
- **Aplikasi Web**: `http://127.0.0.1:8000`
- **Swagger API Docs**: `http://127.0.0.1:8000/docs`

> **Catatan untuk WSL2**: Jika `127.0.0.1` tidak dapat diakses dari browser Windows, jalankan dengan `--host 0.0.0.0` lalu buka `http://localhost:8000`.

---

## Menjalankan Pengujian

Proyek ini dilengkapi unit test dan integration test menggunakan `pytest`:

```bash
pytest -v
```

Pengujian mencakup:
- Validasi panjang password minimal 8 karakter
- Roundtrip enkripsi & dekripsi berbagai format file (`.docx`, `.png`, `.txt`, file tanpa ekstensi, nama file Unicode)
- Sanitasi nama file terhadap *path traversal*
- Kompatibilitas mundur enkripsi/dekripsi `.rsapdf` (`RSAPDF02`)
- Penolakan file tidak valid, ukuran berlebih, & password salah
- Deteksi modifikasi (*tampering*) pada ciphertext `.rsaenc` & `.rsapdf`
- Alur lengkap endpoint API (`/api/health`, `/api/keys/generate`, `/api/encrypt`, `/api/decrypt`, `/api/history`)

---

## Daftar Endpoint API

| Method | Endpoint | Deskripsi |
| :--- | :--- | :--- |
| `GET` | `/api/health` | Mengecek status server (`{"status": "ok"}`) |
| `POST` | `/api/keys/generate` | Membuat pasangan kunci RSA-3072 (`password` form field) |
| `POST` | `/api/encrypt` | Mengenkripsi file apa pun (`file` atau `pdf_file`) menggunakan `public_key` (`.pem`) ke `.rsaenc` |
| `POST` | `/api/decrypt` | Mendekripsi `.rsaenc` atau `.rsapdf` menggunakan `private_key` (`.pem`) & `password` |
| `GET` | `/api/history` | Mengambil maksimal 100 riwayat aktivitas terbaru, statistik total, & ringkasan kesimpulan |
| `GET` | `/api/history/export/pdf` | Mengunduh laporan hasil riwayat (12 kolom + kesimpulan) dalam format PDF (`.pdf`) |
| `GET` | `/api/history/export/excel` | Mengunduh laporan hasil riwayat (12 kolom + kesimpulan) dalam format Excel (`.xlsx`) |
| `DELETE` | `/api/history` | Menghapus seluruh riwayat aktivitas |

---

## Catatan Keamanan

- Simpan `rsa_private.pem` dan password-nya di tempat yang aman; tanpa keduanya, dokumen `.rsaenc` / `.rsapdf` tidak dapat dipulihkan.
- Proyek ini dibuat sebagai prototipe edukasi kriptografi. Lakukan audit keamanan dan konfigurasi HTTPS/reverse proxy sebelum digunakan di lingkungan produksi.
