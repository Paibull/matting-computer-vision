# Hipotesis Eksperimen

Track: Matting & Compositing  
NRP: 005

## Tujuan

Membandingkan hasil alpha blending dengan feathering dan Laplacian pyramid blending pada objek hasil closed-form matting. Eksperimen juga mengamati pengaruh Lab harmonization terhadap gambar composite.

## Hipotesis

### 1. Perbandingan metode blending

Laplacian pyramid blending diperkirakan menghasilkan peralihan yang lebih halus antara objek dan latar dibandingkan alpha blending dengan feathering, terutama saat pencahayaan objek dan latar berbeda. Hipotesis ini didasarkan pada proses penggabungan gambar pada beberapa tingkat detail, sehingga perbedaan pada batas objek dapat tercampur secara bertahap.

Namun, detail tepi yang tipis juga diperkirakan dapat terlihat lebih kabur karena proses penggabungan pada beberapa tingkat detail. Kedua hipotesis akan diuji melalui perbandingan gambar, pembesaran tepi, penilaian responden, dan pengukuran metrik composite terhadap foto acuan.

### 2. Pengaruh Lab harmonization

Lab harmonization diperkirakan mengurangi perbedaan mean dan standard deviation warna antara foreground dan background, sehingga warna objek terlihat lebih cocok dengan latar. Hipotesis ini didasarkan pada penyesuaian statistik warna foreground terhadap background.

Namun, hasil belum tentu lebih realistis karena warna objek dapat berubah berlebihan, sedangkan arah cahaya atau bayangan masih dapat terlihat tidak sesuai. Hipotesis akan diuji dengan membandingkan statistik Lab dan tampilan gambar sebelum dan sesudah Lab harmonization.

### 3. Objek plastik transparan

Plastik transparan diperkirakan lebih sulit dipisahkan dan ditempel secara realistis daripada objek yang tidak transparan, seperti earphone atau kabel. Hipotesis ini didasarkan pada warna latar asal dan pantulan cahaya yang terlihat melalui plastik, sehingga sebagian warna latar asal dapat terbawa ke hasil composite.

Hipotesis akan diuji melalui perbandingan hasil dan pembesaran bagian tepi serta bagian transparan. Masalah yang muncul akan dicatat sebagai kasus gagal.

### 4. Pengaruh feathering

Feathering yang terlalu kecil diperkirakan meninggalkan batas yang terlihat kasar, sedangkan feathering yang terlalu besar diperkirakan membuat tepi objek terlalu kabur. Nilai di antara batas kecil dan besar diperkirakan menghasilkan tepi yang lebih seimbang. Hipotesis ini didasarkan pada pengaruh lebar feathering terhadap luas peralihan antara objek dan latar.

Hipotesis akan diuji dengan minimal empat nilai parameter feathering. Foto, trimap, latar, dan kondisi lain dijaga tetap sama. Hasil akan ditampilkan dalam grafik metrik dan gambar perbandingan.

## Rencana evaluasi

- Menggunakan alpha matte dan pasangan foto yang sama saat membandingkan kedua metode blending.
- Mengukur SAD dan MSE alpha matte pada unknown region menggunakan acuan yang disiapkan untuk evaluasi.
- Mengukur PSNR, SSIM, dan LPIPS hasil composite terhadap foto acuan nyata. Perbedaan posisi objek, sudut kamera, dan pencahayaan akan dicatat sebagai keterbatasan.
- Membandingkan statistik Lab sebelum dan sesudah Lab harmonization serta mengamati hasil secara visual.
- Meminta minimal lima responden memilih hasil paling realistis dengan urutan hasil diacak.
- Membandingkan hipotesis dengan hasil eksperimen, termasuk saat hasil tidak sesuai perkiraan.
