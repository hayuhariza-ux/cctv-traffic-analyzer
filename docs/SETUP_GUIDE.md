# Panduan Setup: Repo GitHub + Supabase Sendiri

**Tujuan:** menjalankan pipeline (Stage 2) di akun GitHub `hayuhariza-ux` dengan project Supabase milik sendiri.
**Ditulis:** 2026-12-12. Tampilan dashboard GitHub dan Supabase bisa sedikit berbeda dari teks di bawah. Kalau nama menu berbeda, cari menu yang fungsinya sama.

Centang tiap langkah setelah selesai. Simpan semua nilai rahasia (password, key) di password manager, **jangan** di file repo.

---

## Langkah 0: Hubungkan GitHub ke Claude (opsional, tapi menghemat waktu)

Kalau GitHub sudah terhubung, Claude bisa push kode (langkah 1) dan memeriksa hasil run (langkah 8) langsung.

1. Buka https://claude.ai/customize/connectors/integration-github
2. Hubungkan akun GitHub `hayuhariza-ux` dan izinkan akses ke repo yang dibuat di langkah 1. Kalau diminta memilih repo, pilih repo itu saja.
3. Kembali ke chat dan bilang ke Claude bahwa sudah terhubung.

- [ ] Selesai

## Langkah 1: Buat repo GitHub (publik)

**Kenapa publik:** GitHub Actions gratis tanpa batas menit untuk repo publik. Di paket GitHub Free, repo privat hanya dapat 2.000 menit per bulan, sedangkan pipeline ini butuh sekitar 3.600 menit per bulan (24 run × 30 hari × ±5 menit).

1. Di GitHub: **New repository**.
2. Nama: `cctv-traffic-analyzer`. Visibility: **Public**. **Jangan** centang "Add a README", ".gitignore" atau "license", supaya repo benar-benar kosong.
3. Klik **Create repository**.
4. Isi repo dengan file Stage 2 (pilih salah satu):
   - **A. Lewat Claude** (kalau langkah 0 sudah): bilang "push Stage 2 ke repo". Claude akan push semua file sekaligus riwayat commit yang memisahkan kode asli dan Stage 2.
   - **B. Manual dengan git** (Git for Windows), di folder hasil ekstrak zip:
     ```bash
     git init -b main
     git add .
     git commit -m "Stage 2: reliability fixes, tests, schema, docs"
     git remote add origin https://github.com/hayuhariza-ux/cctv-traffic-analyzer.git
     git push -u origin main
     ```
     Upload lewat tombol "Upload files" di web **tidak disarankan**: folder `.github` (berisi workflow) sering tidak ikut terunggah.
5. Cek di halaman repo bahwa folder `.github/workflows/` berisi `pipeline.yml` dan `tests.yml`.

**Penting:** repo ini publik. Jangan pernah menaruh password atau key di file mana pun, di issue, atau di pesan commit. `.gitignore` sudah mengecualikan `.env`.

- [ ] Selesai

## Langkah 2: Buat project Supabase

1. Masuk ke https://supabase.com/dashboard → **New project**.
2. Nama project: misalnya `cctv-traffic`.
3. **Database password:** klik *Generate*, lalu **simpan password ini** (dipakai di langkah 5).
4. Region: **Southeast Asia (Singapore)**, paling dekat ke Jakarta.
5. Plan: Free. Klik **Create new project** dan tunggu sampai statusnya siap (beberapa menit).

Batas paket Free yang relevan: database 500 MB, file storage 1 GB, dan project di-pause kalau tidak ada aktivitas database selama seminggu. Insert tiap jam mencegah pause. Storage 1 GB dicek di langkah 9.

- [ ] Selesai

## Langkah 3: Buat tabel

1. Dashboard project → **SQL Editor** → **New query**.
2. Buka file `sql/migrations/001_create_cctv_traffic.sql` dari repo, salin **seluruh** isinya, tempel, klik **Run**.
3. Harus muncul "Success". File ini aman dijalankan ulang.

File ini membuat tabel `cctv_traffic` dengan kolom yang persis sama dengan yang ditulis pipeline. Isinya juga:
- constraint `UNIQUE(image_url)` yang dibutuhkan pipeline (temuan audit F04);
- pemeriksaan konsistensi (`vehicle_count = car + bus + truck`, jumlah tidak negatif);
- zona waktu database `Asia/Jakarta`, sehingga kode lama (v0) pun menyimpan waktu dengan benar (temuan F03);
- Row Level Security aktif, sehingga tabel tidak bisa dibaca atau ditulis lewat API publik.

- [ ] Selesai

## Langkah 4: Buat bucket Storage

1. Dashboard → **Storage** → **New bucket**.
2. Nama: `cctv-images` (huruf kecil, tanpa spasi).
3. **Public bucket: ON.** Pipeline membuat URL gambar dengan pola `/object/public/...`, yang hanya bisa dibuka kalau bucket publik. Gambar CCTV ini memang berasal dari kamera publik.
4. Klik **Create**.

- [ ] Selesai

## Langkah 5: Kumpulkan 8 nilai untuk GitHub Secrets

Tulis sementara di password manager atau catatan **di luar repo**.

| Secret | Dari mana | Contoh bentuk |
|---|---|---|
| `SUPABASE_URL` | Project Settings → Data API (atau tombol **Connect**) → *Project URL* | `https://abcdefghijkl.supabase.co` |
| `SUPABASE_KEY` | Project Settings → **API Keys** → *Secret keys* → buat atau salin secret key | `sb_secret_...` |
| `BUCKET_NAME` | nama bucket dari langkah 4 | `cctv-images` |
| `DB_HOST` | tombol **Connect** (atas dashboard) → **Session pooler** → bagian *host* | `aws-0-ap-southeast-1.pooler.supabase.com` |
| `DB_PORT` | idem | `5432` |
| `DB_NAME` | idem | `postgres` |
| `DB_USER` | idem → bagian *user* | `postgres.abcdefghijkl` (ada titik + project ref) |
| `DB_PASSWORD` | password dari langkah 2 | |

Hal yang sering salah:
- **Pakai *Session pooler*, bukan *Direct connection*.** Host direct (`db.xxx.supabase.co`) hanya bisa diakses lewat IPv6, sedangkan runner GitHub Actions hanya IPv4. Kalau memakai host direct, koneksi database akan gagal.
- **`DB_USER` untuk pooler adalah `postgres.<project-ref>`**, bukan sekadar `postgres`.
- **`SUPABASE_KEY` harus *secret key*** (`sb_secret_...`) atau `service_role` lama, **bukan** *publishable*/`anon` key. Key publishable tidak bisa mengunggah ke storage.
- Secret key memberi akses penuh ke project. Simpan **hanya** di GitHub Secrets.

- [ ] Selesai

## Langkah 6: Isi GitHub Secrets

1. Repo GitHub → **Settings** → **Secrets and variables** → **Actions** → **New repository secret**.
2. Buat 8 secret dengan nama **persis** seperti kolom pertama tabel di langkah 5 (huruf besar semua), masing-masing berisi nilainya.
3. Setelah selesai, daftar *Repository secrets* berisi 8 nama tersebut.

- [ ] Selesai

## Langkah 7: Jalankan pertama kali (manual)

1. Repo → tab **Actions**. Kalau ada tombol untuk mengaktifkan workflow, klik dulu.
2. Workflow **Tests** biasanya sudah jalan otomatis setelah push dan seharusnya hijau. Workflow ini tidak butuh secret.
3. Pilih workflow **CCTV Traffic Pipeline** → **Run workflow** → branch `main` → **Run workflow**.
4. Tunggu sampai selesai (perkiraan 5–10 menit; run pertama lebih lama karena cache masih kosong).

Arti hasilnya:
- **Hijau:** pipeline bekerja. Kalau ada peringatan (*warning*) di halaman run, sebagian atau semua kamera sedang tidak menyiarkan video; baca daftarnya di sana.
- **Merah:** ada masalah di pipeline, atau semua sumber CCTV mati dan sudah lebih dari 24 jam tidak ada data baru (`MAX_DATA_GAP_HOURS`). Lihat langkah 10. Pipeline Stage 2 sengaja dibuat merah kalau data hilang, tidak seperti versi lama yang selalu hijau.

- [ ] Selesai

## Langkah 8: Periksa hasil run

1. Di halaman run, bagian bawah → **Artifacts** → unduh `run-<nomor>`. Isinya:
   - `run_summary.json`: status per kamera, alasan gagal, waktu tiap tahap, versi model;
   - `pipeline.log`: log lengkap;
   - `cctv_captures/`: screenshot dan gambar anotasi.
2. Buka beberapa screenshot. **Apakah benar-benar menampilkan jalan?** Atau layar hitam/loading? Ini data penting untuk Stage 3 (temuan F13).
3. Supabase → **Table Editor** → `cctv_traffic`: baris baru seharusnya muncul.
4. Supabase → **Storage** → `cctv-images`: gambar mentah (`.png` atau `.jpg`) dan `_annotated.jpg` seharusnya muncul.
5. Supabase → **SQL Editor** → jalankan `sql/verify_setup.sql` (query V1–V7).

Kalau GitHub sudah terhubung ke Claude, cukup bilang "cek run pertama" dan Claude akan membaca `run_summary.json`-nya.

- [ ] Selesai

## Langkah 9: Cek kapasitas setelah ±24 jam

Jalankan query **V6** di `sql/verify_setup.sql`. Kolom `avg_file_size` menunjukkan ukuran rata-rata gambar.

Perkiraan per bulan = `avg_file_size` × 2 file × 8 kamera × jumlah run per hari × 30.

Kalau hasilnya jauh di atas 1 GB, kuota Free habis sebelum sebulan. Pilihannya (dibahas di stage berikutnya): simpan gambar mentah sebagai JPEG, simpan anotasi hanya untuk sampel, hapus gambar lama setelah diarsipkan, atau upgrade paket.

- [ ] Selesai

## Langkah 10: Troubleshooting

| Gejala (di `pipeline.log` atau tampilan run) | Penyebab paling mungkin | Perbaikan |
|---|---|---|
| Gagal di step **Install dependencies**, terkait `download.pytorch.org` | index torch CPU bermasalah | hapus baris `pip install torch torchvision --index-url ...` di `pipeline.yml`, lalu jalankan ulang |
| `Required environment variable X is not set` | secret X belum diisi atau namanya salah ketik | langkah 6 |
| `Database connection failed` … `Network is unreachable` / IPv6 | `DB_HOST` memakai host direct | pakai host **Session pooler** (langkah 5) |
| `password authentication failed` | `DB_USER` bukan `postgres.<ref>`, atau password salah | langkah 5; reset password di Project Settings → Database kalau lupa |
| `relation "cctv_traffic" does not exist` | migration belum dijalankan | langkah 3 |
| `Upload failed (400/403)` | key salah jenis (publishable), atau nama bucket salah | langkah 4–5 |
| `Upload failed (404)` … bucket | `BUCKET_NAME` tidak sama dengan nama bucket | samakan persis |
| Semua kamera `Failed after 3 attempt(s)` | situs CCTV sedang down atau memblokir | cek screenshot di artifact; ulangi di jam lain |
| `Model class map mismatch` | file weights bukan COCO | jangan ubah `YOLO_MODEL` |

## Setelah semuanya jalan

- Jadwal per jam sudah aktif dari `pipeline.yml`. **Tapi** di repo asli, GitHub hanya menjalankan 44,8% dari slot jam (lihat `docs/B2_ACTIONS_BASELINE.md`), dan workflow terjadwal di repo publik mati otomatis setelah 60 hari tanpa commit. Memperbaiki penjadwalan adalah langkah berikutnya.
- Kumpulkan `run_summary.json` dari ±48 run pertama. Itu baseline "sebelum" untuk Stage 3.

## Paralel: minta data lama ke Malik

Data Juni–Agustus 2026 ada di Supabase milik Malik. Tidak wajib, tapi berguna untuk baseline B1 dan analisis historis. Contoh pesan:

> Halo Mas Malik, saya sedang mengembangkan lanjutan dari repo cctv-traffic-analyzer untuk riset. Boleh saya minta ekspor CSV tabel `cctv_traffic` (Juni–Agustus 2026)? Atau hasil query dari file SQL yang saya lampirkan saja (read-only). Data akan saya pakai untuk analisis dan akan saya sebutkan sumbernya. Terima kasih.

Lampirkan `sql/baseline_audit_queries.sql`.
