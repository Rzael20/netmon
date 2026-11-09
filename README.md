# Office Network Monitoring System

Aplikasi web untuk memantau ketersediaan perangkat jaringan kantor (ICMP/TCP), mencatat latency, packet loss, dan insiden.

## Menyiapkan
1. Pasang Python 3 dan MySQL 8.4 LTS.
2. `pip install -r requirements.txt`
3. Jalankan `db/schema.sql` di MySQL, lalu buat akun database khusus aplikasi.
4. Buat file `.env` di folder utama dengan isi:
   DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASSWORD, SECRET_KEY
5. Buat admin awal: `python -m web.create_admin`

## Menjalankan
- Engine: `python -m engine.main`
- Web: `python -m web.app` lalu buka http://127.0.0.1:5000

Konfigurasi interval dan ambang DOWN ada di tabel `settings`.