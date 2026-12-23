# Perbandingan Metode Blending dalam Photo Compositing

**Fa’iz Akbar Hizbullah · 5054241005**  
Visi Komputer (EA234503) · Tugas Individu CPMK 4 · Institut Teknologi Sepuluh Nopember

Proyek ini memisahkan objek dari foto asal lalu menempatkannya di latar baru. Eksperimen membandingkan **Alpha blending dengan feathering** dan **Laplacian pyramid blending**, dengan dan tanpa **Lab harmonization**, untuk melihat pengaruhnya terhadap tepi, warna, dan realisme composite.

[Notebook](notebooks/notebook.ipynb) · [Presentasi PDF](docs/Presentasi_Matting_005.pdf) · [PowerPoint](docs/Presentasi_Matting_005.pptx) · [Hipotesis](HIPOTESIS.md) · [Logbook](LOGBOOK.md) · [Deklarasi AI](AI_DECLARATION.md)

## Penugasan berdasarkan NRP

Tiga digit terakhir NRP adalah **005**, dibaca dari kanan untuk menentukan D1, D2, dan D3.

| Digit | Aturan | Tugas |
|---|---|---|
| D1 = 5 | Ganjil | **Track M: Matting & Compositing**. Ekstraksi alpha matte, Alpha blending dengan feathering sebagai baseline, dan Lab harmonization. |
| D2 = 0 | `0 mod 3 = 0` | **Laplacian pyramid blending** sebagai metode pembanding. |
| D3 = 0 | `0 mod 2 = 0` | **Closed-form matting** dengan trimap yang disiapkan untuk tiap objek. |

Tugas menggunakan foto personal dan meminta perbandingan visual dan kuantitatif, ablation minimal empat nilai parameter, penilaian minimal lima responden, dan analisis tiga kasus gagal. Hasil harus dapat dibuat ulang dengan `python run_all.py`. Demo langsung menggunakan masukan dari dosen dan perubahan satu parameter; video rekaman maksimal delapan menit dengan penjelasan satu fungsi inti baris demi baris.

## Data dan preview

| | Foto objek | Latar target |
|---|---|---|
| **Contoh pipeline: set 03** | <img src="data/raw/fg_earphone.jpg" alt="Foto asli earphone" width="170"> | <img src="data/raw/bg_meja_gelap.jpg" alt="Foto asli meja gelap tanpa objek" width="170"> |
| **Contoh ablation dan demo** | <img src="data/raw/fg_objek_putih.jpg" alt="Objek putih di atas kain gelap" width="170"> | <img src="data/raw/bg_keset.jpg" alt="Keset bermotif sebagai latar target" width="170"> |

Folder [`data/raw/`](data/raw/) berisi **18 foto objek dan latar** serta **4 frame pendamping NRP**. Awalan `fg_` menandai foto objek, `bg_` menandai foto latar, dan `nrp_` menandai frame pendamping. Penggantian nama tidak mengubah piksel atau EXIF asli. Frame pendamping tidak ditampilkan dalam preview.

### Kondisi foto yang diuji

| Kondisi | Foto asli | Detail yang terlihat |
|---|---|---|
| Tepi halus — earphone (set 03) | [Earphone](data/raw/fg_earphone.jpg) | Kabel tipis berkelok dan saling bertumpuk. Celah antarlilitan perlu tetap terlihat setelah matting. |
| Tepi halus — plastik (set 01–02) | [Plastik transparan](data/raw/fg_plastik_latar_gelap.jpg) | Tepi lembaran tipis dan sebagian latar terlihat di antara lipatan. Batasnya tidak bisa diwakili oleh mask hitam-putih saja. |
| Perbedaan pencahayaan — kabel USB (set 04) | [Foto objek](data/raw/fg_kabel_usb.jpg) · [Latar kain](data/raw/bg_kain.jpg) | Foto sumber punya sorotan terang di sisi kanan meja kayu. Pada kain target, perubahan terang–gelap lebih menyebar, tanpa sorotan setajam itu. |
| Perbedaan pencahayaan — lanyard (set 05) | [Foto objek](data/raw/fg_lanyard.jpg) · [Latar lantai](data/raw/bg_lantai_terang.jpg) | Pada foto sumber, cahaya terlihat lebih merata di kain. Lantai target memperlihatkan pantulan cahaya yang lebih terpusat dan batas bayangan yang jelas. |

Perbedaan pencahayaan di atas dibaca dari sorotan dan bayangan pada foto asli, bukan dari pengukuran intensitas cahaya.

### Izin foto dan privasi

Foto eksperimen dipotret sendiri. Tidak ada orang lain yang dapat dikenali pada foto objek dan latar yang digunakan untuk keenam set dan demo. Beberapa foto memperlihatkan bayangan atau pantulan. Data survei hanya mencatat kode responden, pilihan, dan ID set, tanpa nama responden.

## Pipeline dan desain eksperimen

1. **Siapkan foto dan trimap.** Pada set earphone, mask mengikuti badan dan celah antarkabel dengan kontur manual. Set lainnya memakai trimap anotasi. Pada foto objek putih untuk ablation, mask dibuat dengan grayscale threshold di dalam kotak sekitar objek.
2. **Hitung alpha matte dan warna objek.** Trimap menandai latar (`0`), area *unknown* (`128`), dan objek (`255`). PyMatting menghitung alpha di area *unknown*. Alpha `0` berarti transparan, `1` berarti objek menutup latar sepenuhnya. Estimasi warna objek dan alpha dipakai untuk membuat PNG transparan.
3. **Buat empat varian.** Alpha blending mencampur warna objek dan latar menggunakan `I = αF + (1 − α)B`. Feathering menghaluskan alpha sebelum pencampuran. Laplacian pyramid mencampur warna dasar dan detail di beberapa skala. Ulangi kedua metode setelah menyelaraskan mean dan standard deviation tiap kanal Lab; Lab mengubah warna objek, bukan alpha.
4. **Bandingkan hasil pada input yang tetap.** Dalam tiap set, ukuran dan posisi objek sama untuk empat varian. Pengaturan survei menggunakan sigma `0.8` dan `3` level. Contoh objek putih untuk ablation mulai dari resolusi `384` px, radius `3` px, sigma `1.0`, dan `5` level.

Notebook memproses keenam set. Set 03 tampil langsung sebagai contoh; panel **Semua set** menampilkan foto, mask atau area objek pasti, trimap, alpha matte, dan composite tiap set tanpa memenuhi alur utama.

## Survei dan enam set

Urutan A–D diacak per set dengan seed `42`. Sebelas responden masing-masing memilih satu hasil yang terlihat paling realistis untuk keenam set. Kunci opsi ada di [`assignments.csv`](results/evaluasi_metrik/survey/assignments.csv); jawaban A–D ada di [`survey_responses.csv`](data/survey_responses.csv).

| Set | Objek — latar | Empat opsi | Pipeline | Detail |
|---|---|---|---|---|
| 01 | Plastik — meja gelap | [A–D](results/evaluasi_metrik/survey/set_01.png) | [Grid](results/evaluasi_metrik/set_grids/set_01_grid.png) | [Zoom](results/evaluasi_metrik/set_grids/set_01_zoom.png) |
| 02 | Plastik — keset | [A–D](results/evaluasi_metrik/survey/set_02.png) | [Grid](results/evaluasi_metrik/set_grids/set_02_grid.png) | [Zoom](results/evaluasi_metrik/set_grids/set_02_zoom.png) |
| 03 | Earphone — meja gelap | [A–D](results/evaluasi_metrik/survey/set_03.png) | [Grid](results/evaluasi_metrik/set_grids/set_03_grid.png) | [Zoom](results/evaluasi_metrik/set_grids/set_03_zoom.png) |
| 04 | Kabel USB — kain | [A–D](results/evaluasi_metrik/survey/set_04.png) | [Grid](results/evaluasi_metrik/set_grids/set_04_grid.png) | [Zoom](results/evaluasi_metrik/set_grids/set_04_zoom.png) |
| 05 | Lanyard — lantai terang | [A–D](results/evaluasi_metrik/survey/set_05.png) | [Grid](results/evaluasi_metrik/set_grids/set_05_grid.png) | [Zoom](results/evaluasi_metrik/set_grids/set_05_zoom.png) |
| 06 | Gelas — meja terang | [A–D](results/evaluasi_metrik/survey/set_06.png) | [Grid](results/evaluasi_metrik/set_grids/set_06_grid.png) | [Zoom](results/evaluasi_metrik/set_grids/set_06_zoom.png) |

Buka [grid semua set](results/evaluasi_metrik/set_grids/all_sets_grid.png) atau [zoom semua set](results/evaluasi_metrik/set_grids/all_sets_zoom.png) untuk melihat keenam pipeline dan empat varian setiap set dalam satu PNG.

Grid pipeline menampilkan input, mask, trimap, alpha matte, objek terisolasi, latar, dan empat composite berlabel metode. Untuk set dengan trimap anotasi, panel mask hanya menunjukkan area foreground pasti (`trimap = 255`). Grid zoom memakai crop yang sama untuk keempat composite dalam satu set.

<img src="results/evaluasi_metrik/survey/set_03.png" alt="Eksperimen 03, empat composite earphone berlabel A sampai D dalam satu baris" width="860">

| Varian | Suara | Persentase |
|---|---:|---:|
| Alpha blending | 48 | 72,7% |
| Alpha + Lab | 9 | 13,6% |
| Laplacian pyramid | 8 | 12,1% |
| Laplacian + Lab | 1 | 1,5% |

Alpha blending tanpa Lab paling banyak dipilih **pada enam set ini**. Di sisi lain, Lab menurunkan selisih mean **dan** standard deviation pada **18/18 pasangan set–kanal** (enam set × tiga kanal), bukan 18 responden. Statistik warna yang lebih dekat tidak menjamin hasil lebih realistis.

## Evaluasi dan hasil

**Alpha matte.** SAD (*Sum of Absolute Differences*) dan MSE (*Mean Squared Error*) dihitung hanya pada area *unknown* di dua crop 200 × 200 px dari satu foto plastik. SAD bergantung pada jumlah piksel yang dihitung; MSE merata-ratakan error kuadrat. [Tabel alpha](results/evaluasi_alpha/alpha_scores.csv) harus dibaca sebagai pembandingan dengan acuan perkiraan: anotasi dibantu AI dari foto RGB dan belum diverifikasi manual.

**Composite.** PSNR (*Peak Signal-to-Noise Ratio*) dan SSIM (*Structural Similarity Index Measure*) lebih tinggi berarti lebih dekat ke acuan. Untuk LPIPS (*Learned Perceptual Image Patch Similarity*), yang lebih baik justru lebih rendah. Hanya **set 06** yang punya foto acuan sejajar. Gelas direkonstruksi pada meja yang sama; foto gelas juga menjadi sumber foreground dan perkiraan bayangannya. Lima set lainnya memindahkan objek ke latar baru, sehingga foto sumbernya bukan acuan yang sah untuk metrik ini.

| Varian · crop area gelas | PSNR (dB) ↑ | SSIM ↑ | LPIPS ↓ |
|---|---:|---:|---:|
| Alpha blending | **27,87** | **0,791** | **0,093** |
| Laplacian pyramid | 26,55 | 0,768 | 0,107 |
| Alpha + Lab | 22,20 | 0,754 | 0,185 |
| Laplacian + Lab | 21,73 | 0,735 | 0,196 |

[Skor area gelas dan seluruh citra](results/evaluasi_metrik/survey/glass_reconstruction_scores.csv) · [Perbandingan hipotesis dan hasil](results/evaluasi_metrik/hypothesis_vs_results.md)

### Ablation

- **Feathering sigma `0`, `1`, `2`, `4`.** Foto, latar, dan alpha awal tetap. Dari sigma 0 ke 4, gradien tepi rata-rata turun **57,3%**. Transisi makin landai, tetapi gradien tidak mengukur realisme. [Grafik feathering](results/evaluasi_metrik/ablation.png)
- **Laplacian pyramid level `1`, `2`, `3`, `5`.** Objek putih di keset dibandingkan secara visual. Pada foto acuan gelas, [grafik PSNR, SSIM, dan LPIPS](results/evaluasi_metrik/pyramid_ablation.png) masing-masing memakai **satu garis untuk area gelas**. Skor seluruh citra tetap ada di tabel notebook dan [CSV](results/evaluasi_metrik/pyramid_ablation_scores.csv). Level 1 paling dekat ke acuan **untuk kasus gelas ini**.

| Level · crop area gelas | PSNR (dB) ↑ | SSIM ↑ | LPIPS ↓ |
|---:|---:|---:|---:|
| 1 | **27,71** | **0,787** | **0,100** |
| 2 | 27,27 | 0,777 | 0,106 |
| 3 | 26,55 | 0,768 | 0,107 |
| 5 | 24,08 | 0,758 | 0,111 |

### Tiga kasus gagal

| Kasus | Yang terlihat | Perbaikan yang bisa diuji |
|---|---|---|
| [Earphone](results/evaluasi_metrik/failure_cases/01_earphone_kontras.png) | Setelah Lab, kabel mendekati warna meja sehingga kontras berkurang. | Batasi perubahan warna agar sebagian kontras asli tetap terlihat. |
| [Plastik](results/evaluasi_metrik/failure_cases/02_plastik_semburat.png) | Area lipatan lebih merah setelah Lab. | Batasi penyesuaian warna di area transparan. |
| [Kabel USB](results/evaluasi_metrik/failure_cases/03_usb_halo.png) | Ada pita gelap di dekat konektor pada hasil Laplacian. | Bandingkan level lebih rendah dengan foto dan alpha yang tetap sama. |

## Menjalankan proyek

Jalankan perintah dari folder repositori yang berisi `run_all.py`. Eksperimen ini dijalankan dengan **Python 3.14** dan PyTorch versi CPU. Saat pertama kali menghitung LPIPS, TorchVision mungkin perlu mengunduh bobot SqueezeNet. Bobot tidak disimpan di repo.

**Windows (PowerShell)**

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

**Linux/macOS** — gunakan interpreter Python 3.14 yang sudah terpasang.

```bash
python3.14 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

### Reproduksi semua eksperimen

```bash
python run_all.py
```

Perintah tanpa argumen menjalankan contoh objek putih, enam set, evaluasi alpha dan gelas, ablation, serta rekap survei. Terminal menampilkan path absolut untuk `result-grid`, `zoom`, `metric`, dan keluaran lainnya. Tidak perlu mencari run terbaru secara manual. Keluaran ini disimpan lokal di `results/runs/<id-run>/` dan tidak perlu dimasukkan ke Git.

| Keluaran | Isi |
|---|---|
| `comparison.png`, `edge_zoom.png` | Empat varian foto contoh dan crop tepi |
| `alpha.png`, `foreground.png`, `earphone/` | Alpha matte, PNG transparan, dan hasil earphone |
| `ablation_scores.csv`, `ablation.png` | Ablation sigma feathering |
| `pyramid_ablation_scores.csv`, `pyramid_ablation.png` | Skor level 1, 2, 3, 5 untuk kedua wilayah; grafik satu garis per metrik untuk area gelas |
| `survey/set_01.png`–`survey/set_06.png` | Grid PNG berjudul eksperimen dengan A–D dalam satu baris |
| `set_grids/all_sets_grid.png`, `set_grids/all_sets_zoom.png` | Grid lengkap dan zoom enam set; tautannya tampil di terminal |
| `set_grids/set_*_grid.png`, `set_grids/set_*_zoom.png` | Grid dan zoom per set, dengan label metode |
| `survey/images/`, `survey/survey_images.zip` | Empat opsi terpisah per set untuk survei |
| `survey/glass_reconstruction_scores.csv`, `survey/lab_before_after.csv`, `survey/votes.csv` | Metrik gelas, statistik Lab, dan jumlah suara |
| `alpha_scores.csv`, `failure_cases/`, `config.json` | Evaluasi alpha, crop kasus gagal, dan parameter versi run |

### Demo dengan masukan sendiri

Pilih **satu**: `--mask` untuk binary mask yang dimensinya sama dengan foto objek, atau `--trimap` untuk PNG 0/128/255. Ganti path contoh berikut sesuai masukan demo.

```bash
python run_all.py --image data/raw/fg_objek_putih.jpg --background data/raw/bg_keset.jpg --mask data/masks/notebook_objek.png --pyramid-levels 1
```

```bash
python run_all.py --image data/raw/fg_kabel_usb.jpg --background data/raw/bg_kain.jpg --trimap data/survey_trimaps/fg_kabel_usb.png --feather-sigma 0.8 --pyramid-levels 3
```

| Opsi | Pengaruh |
|---|---|
| `--feather-sigma` | Menghaluskan tepi untuk Alpha blending; `0` menonaktifkan feathering. |
| `--pyramid-levels` | Mengubah jumlah level Laplacian, bukan hasil Alpha blending. |
| `--radius` | Mengatur pita *unknown* saat trimap dibuat dari binary mask. |
| `--working-max-side` | Membatasi sisi terpanjang gambar kerja untuk jalur binary mask tanpa mengubah rasio. |
| `--output-dir` | Menentukan folder keluaran baru; path ini belum boleh ada. |

Pada jalur `--trimap`, resolusi mengikuti trimap dan `--radius` serta `--working-max-side` tidak digunakan. Demo satu pasangan tidak menjalankan enam set atau survei. Saat membandingkan parameter, ubah satu pengaturan dengan masukan lain tetap sama.

### Notebook dan Streamlit

```bash
python -m notebook notebooks/notebook.ipynb
python -m streamlit run app/streamlit_app.py
```

Pilih kernel `.venv` dan gunakan **Run All** di notebook. Di Streamlit, unggah foto objek dan latar, pilih sumber mask, lalu klik **Run pipeline**. Untuk demo video, tampilkan masukan, satu perubahan level, dan keluaran; tidak perlu membuka terminal.

## Struktur folder

```text
matting/
├── app/                     Demo Streamlit dan editor mask
├── data/
│   ├── raw/                 Foto asli: fg_, bg_, dan frame nrp_
│   ├── masks/               Binary mask untuk contoh dan demo
│   ├── trimaps/             Trimap pendukung contoh awal
│   ├── survey_trimaps/      Trimap sesuai nama foto foreground
│   ├── alpha_crops/         Acuan perkiraan alpha dan koordinat crop
│   └── survey_responses.csv Pilihan anonim A–D
├── docs/                    Presentasi tugas (.pptx dan .pdf)
├── notebooks/               Notebook eksperimen dan output tiap tahap
├── results/
│   ├── earphone/            Artefak matting earphone
│   ├── evaluasi_alpha/      Cuplikan hasil SAD dan MSE
│   ├── evaluasi_metrik/     Cuplikan hasil, grid survei, dan kasus gagal
│   └── runs/                Keluaran baru dari notebook atau run_all.py
├── HIPOTESIS.md             Hipotesis sebelum eksperimen
├── LOGBOOK.md               Catatan percobaan dan keputusan
├── matting_pipeline.py      Implementasi yang digunakan CLI
├── requirements.txt         Dependensi Python
└── run_all.py               Reproduksi eksperimen atau demo satu pasangan
```
