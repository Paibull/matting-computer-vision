# Deklarasi Penggunaan AI

**Fa’iz Akbar Hizbullah · 5054241005**  
Tugas Individu CPMK 4 · Visi Komputer (EA234503) · Track M: Matting & Compositing

Saya menggunakan asisten AI berbasis GPT dari OpenAI untuk membantu pengerjaan dan dokumentasi tugas. Foto sumber adalah foto pribadi di [`data/raw/`](data/raw/), bukan gambar yang dihasilkan AI.

## Bagian yang dibantu AI

| Bagian | Bantuan AI dan cara hasilnya diperiksa |
|---|---|
| Implementasi | Membantu menulis dan merapikan kode notebook, pipeline `run_all.py`, serta demo Streamlit. Keluaran diperiksa dengan menjalankan pipeline, melihat gambar yang dihasilkan, dan mencocokkan hasil notebook dengan CLI. |
| Mask, trimap, dan acuan alpha | Membantu menyiapkan kontur objek dan trimap. Untuk evaluasi alpha, AI membantu menelusuri bentuk dan memperkirakan opacity pada dua crop plastik dari foto RGB, tanpa menggunakan alpha prediksi sebagai acuan anotasi. |
| Penyajian hasil | Membantu menyusun grid, grafik, penjelasan metode, presentasi, dan naskah video. Angka eksperimen diambil dari keluaran pipeline; jumlah suara dihitung dari [`data/survey_responses.csv`](data/survey_responses.csv), bukan dari penilaian gambar oleh AI. |

## Contoh kesalahan AI dan koreksinya

Versi awal tabel statistik Lab yang dibuat dengan bantuan AI dirender sebagai gambar. Beberapa angka tampil dengan terlalu banyak digit dan saling menimpa, sehingga nilai sebelum dan sesudah sulit dibandingkan. Tabel itu diganti dengan tabel asli di [notebook](notebooks/notebook.ipynb), dengan tiga angka di belakang koma. CSV sumber tetap menyimpan nilai tanpa pembulatan tampilan.

## Batas penggunaan AI

Dua crop acuan alpha berukuran **200 × 200 piksel** dan berasal dari **satu foto plastik**. Nilai opacity pada acuan masih berupa perkiraan visual dan **belum diverifikasi manual**. Karena itu, SAD dan MSE menunjukkan selisih terhadap acuan perkiraan, bukan terhadap transparansi yang diukur langsung. Asal foto, koordinat, dan keterbatasan anotasi dicatat di [`data/alpha_crops/annotations.json`](data/alpha_crops/annotations.json).
