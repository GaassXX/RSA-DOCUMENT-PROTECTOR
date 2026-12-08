# RSA Document Protector — Web Edition

Aplikasi web untuk enkripsi dan dekripsi dokumen PDF menggunakan **kriptografi hibrida** (**RSA-3072 OAEP/SHA-256** + **AES-256-GCM**). Dirancang dengan antarmuka web modern berbasis FastAPI dan Vanilla HTML/CSS/JS, serta kompatibel penuh dengan format file `.rsapdf` (`RSAPDF02`) dari versi desktop.

![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115%2B-009688?logo=fastapi&logoColor=white)
![Cryptography](https://img.shields.io/badge/RSA--3072-AES--256--GCM-2563EB)

---

## Fitur Utama

- **Generate RSA-3072 Key Pair**: Membuat `rsa_private.pem` (format PKCS#8 terenkripsi password minimal 8 karakter) dan `rsa_public.pem`, lengkap dengan indikator kekuatan password.
- **Enkripsi PDF (`RSAPDF02`)**: Mengenkripsi dokumen `.pdf` (maksimal **10 MB**, dengan validasi signature `%PDF-`) menggunakan kunci publik penerima menjadi file `.rsapdf` melalui area upload *drag-and-drop*.
- **Dekripsi PDF**: Memulihkan file `.rsapdf` kembali menjadi `.pdf` asli menggunakan `rsa_private.pem` dan password yang sesuai, sekaligus memverifikasi integritas data.
- **Riwayat Aktivitas & Statistik**: Mencatat hingga 100 aktivitas terbaru secara lokal di SQLite (`data/history.db`), dilengkapi filter pencarian dan ringkasan statistik di Beranda.
- **API Dokumentasi Otomatis**: Endpoint REST tersedia beserta dokumentasi interaktif Swagger UI di `/docs`.

---

## Arsitektur Sistem

Aplikasi ini dibangun dengan pola **Client–Server Monolith (REST API)** yang dipadukan dengan skema **Hybrid Encryption**:

| Lapisan | Teknologi | Peran |
| :--- | :--- | :--- |
| **Frontend** | Vanilla HTML, CSS, JavaScript (`static/`) | Antarmuka web responsif (tanpa framework), berkomunikasi dengan backend melalui REST API (`/api/*`). |
| **Backend** | Python + FastAPI + Uvicorn (`app.py`) | Melayani frontend statis, memvalidasi file/kunci, dan menyediakan endpoint REST API beserta Swagger UI (`/docs`). |
| **Crypto Engine** | `cryptography` (`crypto_engine.py`) | Enkripsi hibrida **RSA-3072 (OAEP/SHA-256)** untuk membungkus kunci dan **AES-256-GCM** untuk mengenkripsi isi PDF. |
| **Database** | SQLite (`data/history.db`, `history.py`) | Penyimpanan lokal ringan untuk mencatat riwayat aktivitas enkripsi, dekripsi, dan pembuatan kunci. |

```mermaid
flowchart LR
    UI["Frontend (HTML/CSS/JS)"] -->|REST API /api/*| API["Backend (FastAPI + Uvicorn)"]
    API --> CE["Crypto Engine (RSA-3072 + AES-256-GCM)"]
    API --> DB[("SQLite (data/history.db)")]
```

---

## Arsitektur Kriptografi

Aplikasi menggunakan skema **Hybrid Encryption** agar aman sekaligus cepat untuk file PDF berukuran hingga 10 MB:

1. **Key Generation**: Pasangan kunci **RSA-3072** (`e = 65537`). Private key dilindungi dengan `BestAvailableEncryption` (PKCS#8).
2. **Enkripsi**:
   - Membuat kunci simetris acak **AES-256** dan **Nonce 12-byte** (`os.urandom`).
   - Membungkus kunci AES menggunakan **RSA-OAEP** (`MGF1(SHA-256)` + `SHA-256`).
   - Mengenkripsi isi PDF dengan **AES-256-GCM**, di mana seluruh header (`MAGIC + wrapped_len + wrapped_key + nonce`) ikut diautentikasi sebagai **AAD** (*Additional Authenticated Data*).
3. **Dekripsi**:
   - Membaca header, membuka kunci AES dengan private key, lalu mendekripsi dan memverifikasi authentication tag GCM. Jika kunci salah atau file dimodifikasi (walaupun 1 bit), proses akan ditolak.

### Struktur Binary `.rsapdf` (`RSAPDF02`)

| Bagian | Ukuran | Keterangan |
| :--- | :--- | :--- |
| `MAGIC` | 8 byte | Penanda format: `RSAPDF02` |
| `wrapped_len` | 2 byte | Panjang kunci AES terbungkus (big-endian `uint16`) |
| `wrapped_key` | `wrapped_len` byte | Kunci AES-256 hasil enkripsi RSA-3072 OAEP |
| `nonce` | 12 byte | IV/Nonce unik untuk AES-256-GCM |
| `ciphertext + tag` | Variabel | Payload PDF terenkripsi + GCM authentication tag (16 byte) |

---

## Struktur Proyek

```text
kriptografi/
├── app.py                  # Server FastAPI & endpoint REST API
├── crypto_engine.py        # Engine kriptografi RSA-3072 OAEP + AES-256-GCM
├── history.py              # Penyimpanan riwayat aktivitas berbasis SQLite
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
- Roundtrip enkripsi & dekripsi PDF
- Penolakan file PDF tidak valid & password salah
- Deteksi modifikasi (*tampering*) pada ciphertext `.rsapdf`
- Alur lengkap endpoint API (`/api/health`, `/api/keys/generate`, `/api/encrypt`, `/api/decrypt`, `/api/history`)

---

## Daftar Endpoint API

| Method | Endpoint | Deskripsi |
| :--- | :--- | :--- |
| `GET` | `/api/health` | Mengecek status server (`{"status": "ok"}`) |
| `POST` | `/api/keys/generate` | Membuat pasangan kunci RSA-3072 (`password` form field) |
| `POST` | `/api/encrypt` | Mengenkripsi `.pdf` menggunakan `public_key` (`.pem`) |
| `POST` | `/api/decrypt` | Mendekripsi `.rsapdf` menggunakan `private_key` (`.pem`) & `password` |
| `GET` | `/api/history` | Mengambil maksimal 100 riwayat aktivitas terbaru |
| `DELETE` | `/api/history` | Menghapus seluruh riwayat aktivitas |

---

## Catatan Keamanan

- Simpan `rsa_private.pem` dan password-nya di tempat yang aman; tanpa keduanya, dokumen `.rsapdf` tidak dapat dipulihkan.
- Proyek ini dibuat sebagai prototipe edukasi kriptografi. Lakukan audit keamanan dan konfigurasi HTTPS/reverse proxy sebelum digunakan di lingkungan produksi.
