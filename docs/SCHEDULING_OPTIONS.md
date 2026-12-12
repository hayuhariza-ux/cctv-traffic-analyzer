# Penjadwalan: Opsi, Panduan, dan Desain Perbandingan

**Tanggal:** 2026-12-12 · **Versi pipeline:** `1.2.1-stage3b`

Latar belakang: di repo ini cron GitHub belum menjalankan satu run pun (0 dari 5 pemicu, `CHANGELOG_STAGE3B.md`). Di repo asli, hanya 44,8% slot jam yang terisi (`B2_ACTIONS_BASELINE.md`).

Mulai versi 1.2.1, **setiap run mencatat siapa pemicunya** di kolom `pipeline_runs.trigger_source`:

| Nilai | Artinya |
|---|---|
| `github-cron` | jadwal GitHub (`13,43 * * * *`) |
| `cron-job.org` (atau nama lain) | pemicu eksternal lewat API, dengan input `source` |
| `manual` | tombol "Run workflow" |
| `local` | dijalankan di luar GitHub Actions |

Run selain `manual` diperlakukan sebagai run terjadwal: kamera yang sudah tersimpan di jam yang sama dilewati. Semua pemicu bisa aktif bersamaan tanpa membuat data dobel. Karena itu beberapa penjadwal bisa **dibandingkan pada periode yang sama**.

---

## A. Pemicu eksternal dengan cron-job.org (bisa sekarang, ±10 menit)

### A1. Buat token GitHub khusus (Anda sendiri; jangan dibagikan di chat)

1. GitHub → foto profil → **Settings** → **Developer settings** → **Personal access tokens** → **Fine-grained tokens** → **Generate new token**.
2. **Token name:** `cron-job-cctv` · **Expiration:** pilih tanggal (misalnya 90 hari) dan catat di kalender untuk diperpanjang.
3. **Repository access:** **Only select repositories** → `hayuhariza-ux/cctv-traffic-analyzer`.
4. **Permissions** → **Repository permissions** → **Actions: Read and write**. Biarkan izin lain "No access".
5. **Generate token**, lalu salin token (diawali `github_pat_`). Token hanya ditampilkan sekali.

Risiko: siapa pun yang memegang token ini bisa menjalankan, membatalkan, atau menghapus run Actions di repo ini, tapi tidak bisa membaca atau mengubah kode, data, atau secrets. Kalau bocor, hapus token di halaman yang sama.

### A2. Buat cron job

1. Daftar atau masuk di https://console.cron-job.org, lalu **Create cronjob**.
2. Tab **Common**:
   - **Title:** `CCTV pipeline trigger`
   - **URL:** `https://api.github.com/repos/hayuhariza-ux/cctv-traffic-analyzer/actions/workflows/pipeline.yml/dispatches`
   - **Execution schedule:** *Custom*, setiap jam pada **menit 5**. Zona waktu: **Asia/Jakarta**.
3. Tab **Advanced**:
   - **Request method:** `POST`
   - **Headers:**

     | Key | Value |
     |---|---|
     | `Accept` | `application/vnd.github+json` |
     | `Authorization` | `Bearer github_pat_...` (token dari A1) |
     | `X-GitHub-Api-Version` | `2022-11-28` |
     | `Content-Type` | `application/json` |

   - **Request body:**
     ```json
     {"ref": "main", "inputs": {"source": "cron-job.org"}}
     ```
4. Klik **Test run**. Jawaban yang benar: **`204 No Content`**. Di GitHub → Actions harus muncul run baru "CCTV Traffic Pipeline".
   - `401`: token salah atau kedaluwarsa.
   - `403` / `404`: izin "Actions: Read and write" belum diberikan, atau repo tidak dipilih di token.
   - `422`: body salah ketik (cek `"ref": "main"`).
5. **Save**. Biarkan cron GitHub tetap aktif: keduanya akan dibandingkan (bagian C).

---

## B. Self-hosted runner (nanti; paling berguna kalau mesinnya di Indonesia)

Gunanya: (1) jadwal dari cron sistem di mesin sendiri, tidak bergantung pada GitHub; (2) kalau mesinnya di Indonesia, kamera yang diduga diblokir dari luar Indonesia (Bali Tower, JakCCTV, Bina Marga; `CAMERA_SOURCES.md`) kemungkinan bisa diambil.

Ringkasnya, untuk mesin Linux (Ubuntu) yang menyala 24 jam:
1. Repo → **Settings** → **Actions** → **Runners** → **New self-hosted runner** (Linux). Ikuti perintah yang ditampilkan GitHub. Token pendaftarannya berlaku singkat dan hanya untuk langkah itu.
2. Jalankan runner sebagai service (`sudo ./svc.sh install && sudo ./svc.sh start`).
3. Siapkan Python 3.12 dan dependensi sistem Playwright di mesin itu (`playwright install-deps chromium` butuh `sudo`).
4. Repo → **Settings** → **Secrets and variables** → **Actions** → tab **Variables** → buat `RUNNER_LABEL` = `self-hosted`. Workflow lalu berjalan di mesin itu. Hapus variabel ini untuk kembali ke runner GitHub.
5. Pemicu: cron-job.org (bagian A) dengan `"source": "selfhosted-id"`, atau cron di mesin itu yang memanggil API yang sama.

Uji dulu sebelum dipakai: dari mesin itu, buka tiga situs di `CAMERA_SOURCES.md`. VM cloud di region Jakarta memakai IP pusat data, yang kadang juga diblokir.

---

## C. Desain perbandingan (untuk paper)

**Pertanyaan:** seberapa andal tiap penjadwal untuk pengambilan sampel per jam, dan seberapa besar pengaruhnya terhadap data lalu lintas (cakupan per jam, terutama jam sibuk)?

**Perlakuan** (berjalan **bersamaan** pada periode yang sama, sehingga kondisi situs CCTV dan lalu lintasnya sama):
- `github-cron` (runner GitHub)
- `cron-job.org` (runner GitHub)
- nanti: `selfhosted-id` (runner di Indonesia)

**Metrik per penjadwal** (dari `pipeline_runs` dan API Actions):
1. **Cakupan slot:** persentase slot jam yang berisi minimal satu run dari penjadwal itu.
2. **Keterlambatan:** menit dari waktu yang dijadwalkan (:05 untuk cron-job.org; :13/:43 untuk GitHub) sampai `started_at`. Laporkan median dan p95.
3. **Run gagal/timeout:** distribusi `exit_code`.
4. **Hasil data:** baris tersimpan per slot dan per kamera (V8), dirinci per jam WIB.

Catatan desain:
- Karena run terjadwal melewati kamera yang sudah tersimpan, pemicu yang datang **kedua** di suatu jam akan berakhir "slot complete". Metrik 1–3 tetap terukur dari `pipeline_runs`, karena setiap run tetap tercatat walau tidak mengambil gambar. Untuk metrik 4, atribusi baris ke penjadwal hanya berlaku untuk pemicu pertama di slot itu.
- Pembanding historis: repo asli, 44,8% slot (60 hari, periode lain). Laporkan secara deskriptif, bukan sebagai bagian dari eksperimen terkontrol.
- Minimal 7 hari, termasuk hari kerja dan akhir pekan.

Query: V10 di `sql/verify_setup.sql`.
