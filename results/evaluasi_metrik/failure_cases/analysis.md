# Analisis Tiga Kasus Gagal

Tiga contoh ini memakai composite yang sudah dinilai dalam survei, bukan hasil render ulang. Setiap panel membandingkan dua perlakuan pada pasangan foto dan posisi objek yang sama. Kotak menandai wilayah yang diperbesar dengan skala sama. Usulan perbaikan belum diuji.

## 1. Contrast earphone turun setelah Lab harmonization

![Perbandingan composite dan zoom lilitan earphone, opsi A dan C](01_earphone_kontras.png)

- **Pengamatan:** Opsi A (*alpha blending* dengan *feathering*, tanpa *Lab harmonization*) mempertahankan lilitan kabel hitam. Pada opsi C (metode *blending* yang sama, dengan *Lab harmonization*), kabel terlihat pucat dan lebih sulit dibedakan dari meja. Survei: **A 8/11**, C 0/11.
- **Penyebab:** *Lab harmonization* mencocokkan *mean* dan *standard deviation* [1]. *Mean lightness* (`L*`) pada *foreground* naik dari **27,31 menjadi 46,03**, mendekati *background* (**46,12**). Selisih statistik mengecil, tetapi *contrast* pada lilitan kabel menurun.
- **Usulan perbaikan:** Kurangi kekuatan *Lab harmonization* dengan mencampur warna yang telah disesuaikan dan warna *foreground* asli. Periksa apakah lilitan tetap terbaca pada *background* yang sama.

## 2. Color cast muncul pada lipatan plastik

![Perbandingan composite dan zoom lipatan plastik, opsi C dan B](02_plastik_semburat.png)

- **Pengamatan:** Opsi C (*alpha blending* dengan *feathering*, tanpa *Lab harmonization*) mempertahankan pantulan plastik yang relatif netral. Opsi B (metode *blending* yang sama, dengan *Lab harmonization*) memperlihatkan *color cast* merah tua dan biru kehijauan pada lipatan plastik. Survei: **C 8/11**, B 1/11.
- **Penyebab:** *Global color transfer* menyesuaikan variasi warna plastik terhadap statistik keset [1]. *Standard deviation* pada *foreground* naik dari **1,58 ke 10,49** pada `a*` dan dari **1,89 ke 6,92** pada `b*`. Penyesuaian ini memperkuat variasi warna di lipatan, bukan sekadar membiarkan motif *background* terlihat melalui plastik.
- **Usulan perbaikan:** Batasi perubahan kanal `a*` dan `b*`, khususnya pada area *semi-transparent*. Uji apakah lipatan tetap netral tanpa menghilangkan tekstur *background* yang terlihat melalui plastik.

## 3. Halo effect terlihat pada tepi kabel USB

![Perbandingan composite dan zoom lengkungan serta konektor USB, opsi C dan D](03_usb_halo.png)

- **Pengamatan:** Opsi C (*alpha blending* dengan *feathering*) menampilkan kontur yang lebih tegas. Opsi D (*Laplacian pyramid blending*) menampilkan *halo effect* berupa pita gelap samar di luar kontur kabel, terutama pada lengkungan sebelum konektor. Keduanya tanpa *Lab harmonization*. Survei: **C 11/11**, D 0/11.
- **Penyebab yang masuk akal:** Pada *multiresolution blending* [2], resolusi *mask* dikurangi melalui *downsampling* pada setiap *pyramid level* setelah diburamkan. Blending pada skala yang lebih kasar dapat melebar melampaui tepi kabel yang tipis. Perbandingan ini belum mengisolasi pengaruh jumlah *pyramid level*.
- **Usulan perbaikan:** Bandingkan satu, dua, dan tiga *pyramid level* dengan *alpha matte*, posisi, dan *background* tetap. Gunakan *zoom* yang sama untuk memeriksa lebar *halo* dan detail konektor.

## Sumber artefak

- [Kunci metode A–D](../survey/assignments.csv), [statistik Lab per kanal](../survey/lab_scores.csv), dan [konfigurasi eksperimen](../config.json).
- Koordinat crop pada composite 640 × 640, urutan `(x0, y0, x1, y1)` dengan batas akhir eksklusif: Set 3 `(188, 265, 448, 525)`; Set 2 `(160, 125, 500, 465)`; Set 4 `(245, 128, 509, 392)`.
- Suara ditranskripsi dari 11 respons survei; tidak digunakan untuk menetapkan penyebab teknis.

## Referensi teori

1. Reinhard, E., Adhikhmin, M., Gooch, B., & Shirley, P. (2001). [Color transfer between images](https://doi.org/10.1109/38.946629). *IEEE Computer Graphics and Applications*.
2. Burt, P. J., & Adelson, E. H. (1983). [A multiresolution spline with application to image mosaics](https://doi.org/10.1145/245.247). *ACM Transactions on Graphics*.
