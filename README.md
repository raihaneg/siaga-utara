# Siaga Utara
Dashboard dan bot Telegram untuk memantau tinggi muka air di wilayah Jakarta Utara, memakai data dari BPBD dan BMKG.

> **Catatan:** proyek ini adalah alat bantu pemantauan, bukan sistem peringatan resmi. Ketepatan informasi bergantung pada sumber data. Untuk keputusan keselamatan, ikuti selalu informasi dan arahan resmi dari BPBD, BMKG, dan pemerintah daerah.

## Latar belakang
Kabar tentang tinggi muka air sering datang terlambat atau harus dicari di banyak tempat. Siaga Utara menyatukannya dalam satu dashboard dan mengirim kabar langsung ke Telegram ketika kondisi pos berubah.

## Fitur
* **Dashboard web** yang menampilkan pos pantau Jakarta Utara beserta statusnya.
* **Data dari BPBD dan BMKG** sebagai sumber informasi.
* **Pembaruan otomatis setiap jam** pada menit 00.
* **Peringatan otomatis** ketika terjadi perubahan ketinggian air pada sebuah pos.
* **Perintah bot Telegram:**
  * `/status` menampilkan status pos di wilayah Jakarta Utara.
  * `/luar` menampilkan status pos di luar Jakarta Utara.
* **Asisten AI** yang hanya mengetahui data status pos, sehingga jawabannya dibatasi pada status.

## Batasan saat ini
* Bot hanya merespons perintah `/status` dan `/luar`. Pengguna belum bisa mengobrol bebas dengan bot karena keterbatasan agen AI yang dipakai.
* Belum ada prediksi kenaikan air. Bot hanya melaporkan kondisi terkini dan perubahannya.

## Cara kerja
Data pos dibaca dari sumber BPBD dan BMKG, dibandingkan dengan kondisi sebelumnya, lalu hasilnya dikirim ke Telegram. Pembaruan berjalan setiap jam, dan peringatan dikirim ketika ketinggian air pada pos berubah. Notifikasi tetap berjalan sendiri tanpa dashboard dibuka.
Token bot dan kata sandi disimpan di server dalam file `.env`. Keduanya tidak pernah ada di halaman web.

## Isi repositori
| File | Fungsi |
|---|---|
| `index.html` | Tampilan dashboard |
| `api.py` | Server kecil untuk halaman dan layanan pendukung |
| `notify.py` | Pemantau status, pengirim pesan, dan penanganan perintah Telegram |
| `sources.py` | Pembaca sumber data |
| `test_*.py` | Tes otomatis |
| `*.service` | Contoh konfigurasi layanan systemd |
| `.env.example` | Daftar pengaturan yang perlu diisi (tanpa nilai asli) |

## Cara menjalankan
1. Siapkan server Linux dengan Python 3.
2. Salin `.env.example` menjadi `.env`, lalu isi pengaturannya. Jangan pernah mengunggah file `.env`.
3. Jalankan `notify.py` dan `api.py` sebagai layanan systemd (lihat contoh pada file `.service`).
4. Buka dashboard lewat jalur aman, misalnya SSH tunnel, selama belum memakai HTTPS.

Menjalankan tes:

    python3 -m unittest discover -v

## Keamanan
* Token dan kata sandi hanya dibaca dari `.env` di server.
* Bot hanya menanggapi perintah yang sudah ditentukan.
* AI hanya membaca data status, tanpa akses ke terminal atau berkas server.

## Rencana pengembangan
Tahap berikutnya adalah menjadikan bot lebih cerdas dan bisa diajak berinteraksi, dengan pembagian tugas ke beberapa agen AI:

* **Agen penganalisis:** menghitung kemungkinan kenaikan air pada jam tertentu, dan mengenali daerah mana yang sedang hujan deras sehingga berpengaruh pada kenaikan air di sebuah pos.
* **Agen interaksi:** membuat pengguna bisa bertanya langsung kepada bot, misalnya "pos mana yang berpotensi naik malam ini?".
* **Agen penjaga:** memeriksa kewajaran data dan mencegah pesan ganda atau keliru.

Prediksi bersifat perkiraan dan akan selalu disertai keterangan bahwa itu bukan peringatan resmi.

## Nama dan NIM
[Raihan Ekaputra Giffarinda, 20250804010]
