const PAGE_TITLES = {
  home: "Beranda",
  keys: "Generate Key",
  encrypt: "Enkripsi PDF",
  decrypt: "Dekripsi PDF",
  history: "Riwayat Aktivitas",
  about: "Tentang",
};

const EYE_OPEN_SVG =
  '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/></svg>';
const EYE_CLOSED_SVG =
  '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19m-6.72-1.07a3 3 0 1 1-4.24-4.24"/><line x1="1" y1="1" x2="23" y2="23"/></svg>';

const alertBox = document.getElementById("alert-box");
const pageTitle = document.getElementById("page-title");
const sidebar = document.getElementById("sidebar");
const sidebarBackdrop = document.getElementById("sidebar-backdrop");

let generatedKeys = null;
let cachedHistory = [];
const expandedHistoryIds = new Set();

function showAlert(message, type = "success") {
  alertBox.textContent = message;
  alertBox.className = `alert ${type}`;
}

function clearAlert() {
  alertBox.className = "alert hidden";
  alertBox.textContent = "";
}

function closeMobileMenu() {
  sidebar.classList.remove("open");
  sidebarBackdrop.classList.remove("open");
}

function navigateTo(pageId) {
  clearAlert();
  closeMobileMenu();
  document.querySelectorAll(".page").forEach((el) => el.classList.remove("active"));
  document.querySelectorAll(".nav-btn").forEach((el) => el.classList.remove("active"));

  const targetPage = document.getElementById(`page-${pageId}`);
  const targetNav = document.querySelector(`.nav-btn[data-page="${pageId}"]`);
  if (targetPage) targetPage.classList.add("active");
  if (targetNav) targetNav.classList.add("active");
  pageTitle.textContent = PAGE_TITLES[pageId] || "RSA Document Protector";

  if (pageId === "home") {
    loadHomeStats();
  } else if (pageId === "history") {
    loadHistory();
  }
}

document.getElementById("btn-mobile-menu").addEventListener("click", () => {
  sidebar.classList.toggle("open");
  sidebarBackdrop.classList.toggle("open");
});

sidebarBackdrop.addEventListener("click", closeMobileMenu);

document.querySelectorAll(".nav-btn").forEach((btn) => {
  btn.addEventListener("click", () => navigateTo(btn.dataset.page));
});

document.querySelectorAll("[data-goto]").forEach((btn) => {
  btn.addEventListener("click", () => navigateTo(btn.dataset.goto));
});

// Password visibility toggles with SVG icons
document.querySelectorAll(".toggle-pw").forEach((btn) => {
  btn.innerHTML = EYE_OPEN_SVG;
  btn.addEventListener("click", () => {
    const input = document.getElementById(btn.dataset.target);
    if (!input) return;
    const isPassword = input.type === "password";
    input.type = isPassword ? "text" : "password";
    btn.innerHTML = isPassword ? EYE_CLOSED_SVG : EYE_OPEN_SVG;
    btn.setAttribute("aria-label", isPassword ? "Sembunyikan password" : "Tampilkan password");
  });
});

// Password strength meter
const keyPwInput = document.getElementById("key-password");
const strengthBar = document.getElementById("pw-strength-bar");
const strengthLabel = document.getElementById("pw-strength-label");

function updatePasswordStrength(pw) {
  if (!pw) {
    strengthBar.style.width = "0%";
    strengthBar.style.background = "#E2E8F0";
    strengthLabel.textContent = "Belum diisi";
    strengthLabel.style.color = "#64748B";
    return;
  }

  let score = 0;
  if (pw.length >= 8) score += 1;
  if (pw.length >= 12) score += 1;
  if (/[A-Z]/.test(pw) && /[a-z]/.test(pw)) score += 1;
  if (/\d/.test(pw)) score += 1;
  if (/[^A-Za-z0-9]/.test(pw)) score += 1;

  const levels = [
    { width: "20%", color: "#DC2626", text: "Sangat Lemah" },
    { width: "40%", color: "#EA580C", text: "Lemah" },
    { width: "60%", color: "#D97706", text: "Cukup" },
    { width: "80%", color: "#2563EB", text: "Kuat" },
    { width: "100%", color: "#059669", text: "Sangat Kuat" },
  ];
  const level = levels[Math.max(0, Math.min(score - 1, levels.length - 1))];
  strengthBar.style.width = level.width;
  strengthBar.style.background = level.color;
  strengthLabel.textContent = level.text;
  strengthLabel.style.color = level.color;
}

keyPwInput.addEventListener("input", () => updatePasswordStrength(keyPwInput.value));

const MAX_PDF_BYTES = 10 * 1024 * 1024; // 10 MB
const MAX_CIPHER_BYTES = MAX_PDF_BYTES + 1024;

// Dropzones
function formatFileSize(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function getFileSizeLimit(inputId) {
  if (inputId === "enc-pdf") return MAX_PDF_BYTES;
  if (inputId === "dec-cipher") return MAX_CIPHER_BYTES;
  return null;
}

function validateSelectedFile(input, file) {
  if (!file) return true;
  const maxBytes = getFileSizeLimit(input.id);
  if (!maxBytes) return true;

  if (file.size === 0) {
    input.value = "";
    showAlert(`File "${file.name}" kosong (0 B) dan tidak dapat diproses.`, "error");
    return false;
  }
  if (file.size > maxBytes) {
    input.value = "";
    showAlert(
      `Ukuran file "${file.name}" (${formatFileSize(file.size)}) melebihi batas maksimal 10 MB.`,
      "error"
    );
    return false;
  }
  return true;
}

function updateDropzoneMeta(input, zone) {
  const metaEl = document.getElementById(`meta-${input.id}`);
  if (!metaEl) return;
  const file = input.files && input.files[0];
  if (file && !validateSelectedFile(input, file)) {
    zone.classList.remove("has-file");
    metaEl.textContent = "Belum ada file dipilih";
    return;
  }
  if (file) {
    clearAlert();
    zone.classList.add("has-file");
    metaEl.textContent = `${file.name} (${formatFileSize(file.size)})`;
  } else {
    zone.classList.remove("has-file");
    metaEl.textContent = "Belum ada file dipilih";
  }
}

document.querySelectorAll(".dropzone").forEach((zone) => {
  const input = zone.querySelector(".dropzone-input");
  if (!input) return;

  input.addEventListener("change", () => updateDropzoneMeta(input, zone));

  ["dragenter", "dragover"].forEach((evt) => {
    zone.addEventListener(evt, (e) => {
      e.preventDefault();
      zone.classList.add("is-dragover");
    });
  });

  ["dragleave", "drop"].forEach((evt) => {
    zone.addEventListener(evt, (e) => {
      e.preventDefault();
      zone.classList.remove("is-dragover");
    });
  });

  zone.addEventListener("drop", (e) => {
    if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length > 0) {
      input.files = e.dataTransfer.files;
      updateDropzoneMeta(input, zone);
    }
  });
});

function setButtonLoading(btn, isLoading, text) {
  btn.disabled = isLoading;
  btn.classList.toggle("is-loading", isLoading);
  btn.textContent = text;
}

function triggerDownload(blob, filename) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

function parseFilename(disposition, fallback) {
  if (!disposition) return fallback;
  const match = disposition.match(/filename="([^"]+)"/i);
  return match ? match[1] : fallback;
}

// Home Stats
async function loadHomeStats() {
  try {
    const res = await fetch("/api/history");
    if (!res.ok) return;
    const data = await res.json();
    const items = data.items || [];
    document.getElementById("stat-total").textContent = items.length;
    document.getElementById("stat-encrypt").textContent = items.filter(
      (i) => i.action === "Enkripsi PDF" && i.status === "Berhasil"
    ).length;
    document.getElementById("stat-decrypt").textContent = items.filter(
      (i) => i.action === "Dekripsi PDF" && i.status === "Berhasil"
    ).length;
  } catch {
    // Abaikan jika server sedang tidak terjangkau
  }
}

// Generate Key Pair
document.getElementById("form-keys").addEventListener("submit", async (e) => {
  e.preventDefault();
  clearAlert();

  const pw = document.getElementById("key-password").value;
  const pwConfirm = document.getElementById("key-password-confirm").value;
  if (pw.length < 8) {
    showAlert("Password private key minimal 8 karakter.", "error");
    return;
  }
  if (pw !== pwConfirm) {
    showAlert("Konfirmasi password tidak cocok.", "error");
    return;
  }

  const btn = document.getElementById("btn-generate-keys");
  setButtonLoading(btn, true, "Membuat RSA-3072 Key Pair...");

  try {
    const formData = new FormData();
    formData.append("password", pw);

    const res = await fetch("/api/keys/generate", { method: "POST", body: formData });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Gagal membuat key pair.");

    generatedKeys = data;
    document.getElementById("key-download-panel").classList.remove("hidden");
    showAlert("Pasangan kunci RSA-3072 berhasil dibuat! Silakan unduh kedua file kunci.", "success");
  } catch (err) {
    showAlert(err.message, "error");
  } finally {
    setButtonLoading(btn, false, "Generate Key Pair");
  }
});

document.getElementById("dl-private-btn").addEventListener("click", () => {
  if (!generatedKeys) return;
  triggerDownload(
    new Blob([generatedKeys.private_pem], { type: "application/x-pem-file" }),
    generatedKeys.private_filename
  );
});

document.getElementById("dl-public-btn").addEventListener("click", () => {
  if (!generatedKeys) return;
  triggerDownload(
    new Blob([generatedKeys.public_pem], { type: "application/x-pem-file" }),
    generatedKeys.public_filename
  );
});

// Enkripsi PDF
document.getElementById("form-encrypt").addEventListener("submit", async (e) => {
  e.preventDefault();
  clearAlert();

  const pubFile = document.getElementById("enc-pubkey").files[0];
  const pdfInput = document.getElementById("enc-pdf");
  const pdfFile = pdfInput.files[0];
  if (!pubFile || !pdfFile) {
    showAlert("Lengkapi pilihan public key dan file PDF.", "error");
    return;
  }
  if (!validateSelectedFile(pdfInput, pdfFile)) {
    return;
  }

  const btn = document.getElementById("btn-encrypt");
  setButtonLoading(btn, true, "Mengenkripsi...");

  try {
    const formData = new FormData();
    formData.append("public_key", pubFile);
    formData.append("pdf_file", pdfFile);

    const res = await fetch("/api/encrypt", { method: "POST", body: formData });
    if (!res.ok) {
      const errData = await res.json().catch(() => ({}));
      throw new Error(errData.detail || "Enkripsi gagal.");
    }

    const blob = await res.blob();
    const outName = parseFilename(res.headers.get("Content-Disposition"), "document.rsapdf");
    triggerDownload(blob, outName);
    showAlert(`Enkripsi selesai (${formatFileSize(blob.size)}). File ${outName} diunduh.`, "success");
  } catch (err) {
    showAlert(err.message, "error");
  } finally {
    setButtonLoading(btn, false, "Mulai Enkripsi");
  }
});

// Dekripsi PDF
document.getElementById("form-decrypt").addEventListener("submit", async (e) => {
  e.preventDefault();
  clearAlert();

  const privFile = document.getElementById("dec-privkey").files[0];
  const cipherInput = document.getElementById("dec-cipher");
  const cipherFile = cipherInput.files[0];
  const password = document.getElementById("dec-password").value;
  if (!privFile || !cipherFile || !password) {
    showAlert("Lengkapi private key, file .rsapdf, dan password.", "error");
    return;
  }
  if (!validateSelectedFile(cipherInput, cipherFile)) {
    return;
  }

  const btn = document.getElementById("btn-decrypt");
  setButtonLoading(btn, true, "Mendekripsi...");

  try {
    const formData = new FormData();
    formData.append("private_key", privFile);
    formData.append("cipher_file", cipherFile);
    formData.append("password", password);

    const res = await fetch("/api/decrypt", { method: "POST", body: formData });
    if (!res.ok) {
      const errData = await res.json().catch(() => ({}));
      throw new Error(errData.detail || "Dekripsi gagal.");
    }

    const blob = await res.blob();
    const outName = parseFilename(res.headers.get("Content-Disposition"), "decrypted.pdf");
    triggerDownload(blob, outName);
    showAlert(`Dekripsi selesai (${formatFileSize(blob.size)}). File ${outName} diunduh.`, "success");
  } catch (err) {
    showAlert(err.message, "error");
  } finally {
    setButtonLoading(btn, false, "Mulai Dekripsi");
  }
});

// Riwayat Aktivitas
function formatBytesExact(bytes) {
  return `${Number(bytes).toLocaleString("id-ID")} B`;
}

function formatSizeWithBytes(bytes) {
  if (bytes < 1024) return formatBytesExact(bytes);
  return `${formatFileSize(bytes)} (${formatBytesExact(bytes)})`;
}

function formatSizeDiff(diff) {
  const sign = diff >= 0 ? "+" : "-";
  const abs = Math.abs(diff);
  if (abs < 1024) return `${sign}${formatBytesExact(abs)}`;
  return `${sign}${formatFileSize(abs)} (${sign}${formatBytesExact(abs)})`;
}

function buildDetailItem(label, valueHtml) {
  return `
    <div class="detail-item">
      <span class="detail-label">${escapeHtml(label)}</span>
      <span class="detail-value">${valueHtml}</span>
    </div>
  `;
}

function renderHistoryDetailContent(item) {
  const details = item.details;
  if (!details || typeof details !== "object") {
    return '<div class="detail-box"><p class="detail-empty">Detail proses tidak tersedia untuk log lama.</p></div>';
  }

  const sections = [];

  if (details.error) {
    sections.push(`<div class="detail-error"><strong>Alasan Gagal:</strong> ${escapeHtml(details.error)}</div>`);
  }

  const hasSizeFlow = typeof details.input_size === "number" && typeof details.output_size === "number";
  if (hasSizeFlow) {
    const diff = typeof details.size_diff === "number" ? details.size_diff : details.output_size - details.input_size;
    const diffClass = diff >= 0 ? "is-plus" : "is-minus";
    const diffNote = diff >= 0 ? "Overhead header & tag" : "Header & tag dilepas";
    sections.push(`
      <div class="size-flow">
        <div class="size-flow-item">
          <span class="size-flow-label">Ukuran Awal</span>
          <span class="size-flow-value">${escapeHtml(formatSizeWithBytes(details.input_size))}</span>
        </div>
        <span class="size-flow-arrow" aria-hidden="true">→</span>
        <div class="size-flow-item">
          <span class="size-flow-label">Ukuran Baru</span>
          <span class="size-flow-value">${escapeHtml(formatSizeWithBytes(details.output_size))}</span>
        </div>
        <span class="size-diff-badge ${diffClass}" title="${escapeHtml(diffNote)}">
          ${escapeHtml(formatSizeDiff(diff))}
        </span>
      </div>
    `);
  }

  const metaItems = [];
  if (details.output_filename) {
    metaItems.push(buildDetailItem("File Output", `<code>${escapeHtml(details.output_filename)}</code>`));
  }
  if (!hasSizeFlow && typeof details.input_size === "number") {
    metaItems.push(buildDetailItem("Ukuran Input", escapeHtml(formatSizeWithBytes(details.input_size))));
  }
  if (!hasSizeFlow && typeof details.output_size === "number") {
    metaItems.push(buildDetailItem("Total Ukuran Output", escapeHtml(formatSizeWithBytes(details.output_size))));
  }
  if (typeof details.duration_ms === "number") {
    metaItems.push(buildDetailItem("Durasi Proses", `${escapeHtml(details.duration_ms)} ms`));
  }
  if (details.algorithm) {
    metaItems.push(buildDetailItem("Algoritma", escapeHtml(details.algorithm)));
  }
  if (details.format) {
    metaItems.push(buildDetailItem("Format / Magic", `<code>${escapeHtml(details.format)}</code>`));
  }
  if (typeof details.wrapped_key_bytes === "number") {
    metaItems.push(
      buildDetailItem(
        "Struktur Header & Tag",
        `Header ${escapeHtml(details.header_size)} B (Wrapped Key ${escapeHtml(details.wrapped_key_bytes)} B + Nonce ${escapeHtml(details.nonce_bytes)} B) + GCM Tag ${escapeHtml(details.tag_bytes)} B`
      )
    );
  }
  if (details.nonce_hex) {
    metaItems.push(buildDetailItem("Nonce / IV (Hex)", `<code>${escapeHtml(details.nonce_hex)}</code>`));
  }
  if (details.integrity) {
    metaItems.push(buildDetailItem("Verifikasi Integritas", escapeHtml(details.integrity)));
  }
  if (details.private_key_format) {
    metaItems.push(buildDetailItem("Format Private Key", escapeHtml(details.private_key_format)));
  }
  if (details.public_key_format) {
    metaItems.push(buildDetailItem("Format Public Key", escapeHtml(details.public_key_format)));
  }

  if (metaItems.length) {
    sections.push(`<div class="detail-grid">${metaItems.join("")}</div>`);
  }

  if (Array.isArray(details.steps) && details.steps.length) {
    const stepsHtml = details.steps.map((step) => `<li>${escapeHtml(step)}</li>`).join("");
    sections.push(`
      <div class="detail-steps-wrap">
        <div class="detail-steps-title">Tahapan Proses</div>
        <ol class="detail-steps">${stepsHtml}</ol>
      </div>
    `);
  }

  return `<div class="detail-box">${sections.join("")}</div>`;
}

function renderHistory(items) {
  const tbody = document.getElementById("history-tbody");
  if (!items.length) {
    tbody.innerHTML = '<tr><td colspan="5" class="empty-row">Tidak ada riwayat aktivitas yang cocok.</td></tr>';
    return;
  }

  tbody.innerHTML = "";
  items.forEach((item) => {
    const tr = document.createElement("tr");
    const isOk = item.status === "Berhasil";
    const isExpanded = expandedHistoryIds.has(item.id);
    tr.innerHTML = `
      <td>${escapeHtml(item.at)}</td>
      <td>${escapeHtml(item.action)}</td>
      <td><code>${escapeHtml(item.filename)}</code></td>
      <td><span class="status-pill ${isOk ? "status-ok" : "status-fail"}">${escapeHtml(item.status)}</span></td>
      <td>
        <button type="button" class="btn-detail-toggle ${isExpanded ? "is-open" : ""}" data-history-id="${escapeHtml(item.id)}" aria-expanded="${isExpanded}">
          ${isExpanded ? "Tutup" : "Detail"}
        </button>
      </td>
    `;
    tbody.appendChild(tr);

    if (isExpanded) {
      const detailTr = document.createElement("tr");
      detailTr.className = "history-detail-row";
      detailTr.innerHTML = `<td colspan="5" class="history-detail-cell">${renderHistoryDetailContent(item)}</td>`;
      tbody.appendChild(detailTr);
    }
  });
}

document.getElementById("history-tbody").addEventListener("click", (e) => {
  const btn = e.target.closest(".btn-detail-toggle");
  if (!btn) return;
  const id = Number(btn.dataset.historyId);
  if (expandedHistoryIds.has(id)) {
    expandedHistoryIds.delete(id);
  } else {
    expandedHistoryIds.add(id);
  }
  applyHistoryFilter();
});

async function loadHistory() {
  const tbody = document.getElementById("history-tbody");
  tbody.innerHTML = '<tr><td colspan="5" class="empty-row">Memuat riwayat...</td></tr>';

  try {
    const res = await fetch("/api/history");
    const data = await res.json();
    cachedHistory = data.items || [];

    if (!cachedHistory.length) {
      tbody.innerHTML = '<tr><td colspan="5" class="empty-row">Belum ada riwayat aktivitas.</td></tr>';
      return;
    }

    applyHistoryFilter();
  } catch {
    tbody.innerHTML = '<tr><td colspan="5" class="empty-row">Gagal memuat riwayat.</td></tr>';
  }
}

function applyHistoryFilter() {
  const query = document.getElementById("history-filter").value.trim().toLowerCase();
  if (!query) {
    renderHistory(cachedHistory);
    return;
  }
  const filtered = cachedHistory.filter(
    (item) =>
      String(item.action).toLowerCase().includes(query) ||
      String(item.filename).toLowerCase().includes(query) ||
      String(item.status).toLowerCase().includes(query)
  );
  renderHistory(filtered);
}

document.getElementById("history-filter").addEventListener("input", applyHistoryFilter);

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

document.getElementById("btn-refresh-history").addEventListener("click", loadHistory);

document.getElementById("btn-clear-history").addEventListener("click", async () => {
  if (!confirm("Hapus semua riwayat aktivitas?")) return;
  try {
    await fetch("/api/history", { method: "DELETE" });
    expandedHistoryIds.clear();
    showAlert("Riwayat aktivitas berhasil dihapus.", "success");
    loadHistory();
  } catch {
    showAlert("Gagal menghapus riwayat.", "error");
  }
});

// Muat statistik awal di Beranda
loadHomeStats();
