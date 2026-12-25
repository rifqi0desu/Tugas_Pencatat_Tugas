from flask import Flask, Response, request, jsonify, send_from_directory
import sqlite3
import csv
import io
import json
from datetime import datetime, date, timedelta
import threading
import webbrowser
import os
import logging

app = Flask(__name__)

# Sembunyikan log teknis bawaan Flask agar terminal mudah dibaca
logging.getLogger("werkzeug").setLevel(logging.WARNING)

def catat(pesan):
    print(f"[{datetime.now():%H:%M:%S}] {pesan}", flush=True)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_NAME = os.path.join(BASE_DIR, "tugas.db")

def get_db_connection():
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db_connection()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS tugas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            judul TEXT NOT NULL,
            selesai INTEGER DEFAULT 0
        )
    """)
    # Tambah kolom baru tanpa menghapus data lama
    kolom = [k["name"] for k in conn.execute("PRAGMA table_info(tugas)")]
    for nama in ("dibuat", "selesai_pada"):
        if nama not in kolom:
            conn.execute(f"ALTER TABLE tugas ADD COLUMN {nama} TEXT")
    conn.commit()
    conn.close()

init_db()

def cek_judul(judul, kecuali_id=0):
    """Mengembalikan (judul_bersih, pesan_error)."""
    if not isinstance(judul, str) or not judul.strip():
        return None, "Judul tugas wajib diisi"
    judul = " ".join(judul.split())
    if len(judul) > 100:
        return None, "Judul maksimal 100 karakter"
    conn = get_db_connection()
    kembar = conn.execute("SELECT 1 FROM tugas WHERE lower(judul) = lower(?) AND id != ?", (judul, kecuali_id)).fetchone()
    conn.close()
    return judul, "Tugas dengan judul itu sudah ada" if kembar else None

# Menampilkan halaman utama index.html
@app.route("/")
def halaman_utama():
    catat("Membuka halaman utama")
    return send_from_directory(BASE_DIR, "index.html")

# 1. CREATE: Menambah tugas baru
@app.route("/tugas", methods=["POST"])
def tambah_tugas():
    data = request.get_json(silent=True)
    judul, error = cek_judul(data.get("judul") if isinstance(data, dict) else None)
    if error:
        return jsonify({"pesan": error}), 400
    conn = get_db_connection()
    cursor = conn.execute("INSERT INTO tugas (judul, selesai, dibuat) VALUES (?, 0, ?)", (judul, date.today().isoformat()))
    conn.commit()
    conn.close()
    catat(f"TAMBAH tugas #{cursor.lastrowid}: {judul}")
    return jsonify({"id": cursor.lastrowid, "judul": judul, "selesai": False}), 201

# 2. READ: Mengambil daftar tugas dengan fitur pencarian dan filter status
@app.route("/tugas", methods=["GET"])
def lihat_tugas():
    kata_kunci = request.args.get("q", "").strip()
    status_filter = request.args.get("status", "").strip()

    query = "SELECT * FROM tugas WHERE 1=1"
    params = []

    if kata_kunci:
        query += " AND judul LIKE ?"
        params.append(f"%{kata_kunci}%")

    if status_filter == "selesai":
        query += " AND selesai = 1"
    elif status_filter == "belum":
        query += " AND selesai = 0"

    conn = get_db_connection()
    semua_tugas = conn.execute(query, params).fetchall()
    conn.close()

    catat(f"LIHAT daftar: {len(semua_tugas)} tugas (cari: '{kata_kunci or '-'}', status: {status_filter or 'semua'})")

    hasil = [
        {"id": row["id"], "judul": row["judul"], "selesai": bool(row["selesai"])}
        for row in semua_tugas
    ]
    return jsonify(hasil), 200

# 3. UPDATE: Memperbarui data tugas berdasarkan ID
@app.route("/tugas/<int:id_tugas>", methods=["PUT"])
def perbarui_tugas(id_tugas):
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get("selesai", False), bool):
        return jsonify({"pesan": "Data tidak valid"}), 400
    conn = get_db_connection()
    tugas = conn.execute("SELECT * FROM tugas WHERE id = ?", (id_tugas,)).fetchone()

    if tugas is None:
        conn.close()
        return jsonify({"pesan": "Tugas tidak ditemukan"}), 404

    judul_baru = data.get("judul", tugas["judul"])
    status_baru = int(data.get("selesai", tugas["selesai"]))

    if judul_baru != tugas["judul"]:
        judul_baru, error = cek_judul(judul_baru, id_tugas)
        if error:
            conn.close()
            return jsonify({"pesan": error}), 400
    selesai_pada = (tugas["selesai_pada"] or date.today().isoformat()) if status_baru else None
    conn.execute("UPDATE tugas SET judul = ?, selesai = ?, selesai_pada = ? WHERE id = ?",
                 (judul_baru, status_baru, selesai_pada, id_tugas))
    conn.commit()
    conn.close()

    if judul_baru != tugas["judul"]:
        catat(f"EDIT tugas #{id_tugas}: '{tugas['judul']}' menjadi '{judul_baru}'")
    if status_baru != tugas["selesai"]:
        catat(f"STATUS tugas #{id_tugas} ({judul_baru}): {'selesai' if status_baru else 'belum selesai'}")

    return jsonify({"id": id_tugas, "judul": judul_baru, "selesai": bool(status_baru)}), 200

# 4. DELETE: Menghapus tugas berdasarkan ID
@app.route("/tugas/<int:id_tugas>", methods=["DELETE"])
def hapus_tugas(id_tugas):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM tugas WHERE id = ?", (id_tugas,))
    conn.commit()
    terhapus = cursor.rowcount
    conn.close()

    if terhapus == 0:
        return jsonify({"pesan": "Tugas tidak ditemukan"}), 404

    catat(f"HAPUS tugas #{id_tugas}")
    return jsonify({"pesan": "Tugas berhasil dihapus"}), 200

# 5. EKSPOR: Mengunduh isi database ke CSV atau JSON
PEMISAH_CSV = ";"  # ganti ke "," jika Excel memakai format regional Inggris

def ambil_semua_tugas():
    conn = get_db_connection()
    baris = conn.execute("SELECT * FROM tugas ORDER BY id").fetchall()
    conn.close()
    return [{**dict(b), "selesai": bool(b["selesai"])} for b in baris]

# STATISTIK: angka ringkasan dan data grafik
@app.route("/statistik")
def statistik():
    semua = ambil_semua_tugas()
    total, beres = len(semua), sum(t["selesai"] for t in semua)
    harian = []
    for mundur in range(6, -1, -1):
        hari = date.today() - timedelta(days=mundur)
        harian.append({"hari": ["Sen", "Sel", "Rab", "Kam", "Jum", "Sab", "Min"][hari.weekday()],
                       "jumlah": sum(t["selesai_pada"] == hari.isoformat() for t in semua)})
    return jsonify({"total": total, "selesai": beres, "persen": round(beres * 100 / total) if total else 0, "harian": harian})

def kirim_unduhan(isi, ekstensi, mimetype):
    nama = f"tugas_{datetime.now():%Y%m%d_%H%M%S}.{ekstensi}"
    return Response(isi, mimetype=mimetype,
                    headers={"Content-Disposition": f'attachment; filename="{nama}"'})

@app.route("/ekspor/csv", methods=["GET"])
def ekspor_csv():
    catat("EKSPOR data ke file CSV")
    buffer = io.StringIO()
    penulis = csv.DictWriter(buffer, fieldnames=["id", "judul", "selesai", "dibuat", "selesai_pada"], delimiter=PEMISAH_CSV)
    penulis.writeheader()
    for tugas in ambil_semua_tugas():
        judul = tugas["judul"]
        if judul.startswith(("=", "+", "-", "@")):  # cegah dibaca sebagai rumus Excel
            judul = "'" + judul
        penulis.writerow({**tugas, "judul": judul, "selesai": "Ya" if tugas["selesai"] else "Tidak"})
    # BOM di awal agar Excel membaca UTF-8 dengan benar
    return kirim_unduhan("\ufeff" + buffer.getvalue(), "csv", "text/csv")

@app.route("/ekspor/json", methods=["GET"])
def ekspor_json():
    catat("EKSPOR data ke file JSON")
    isi = json.dumps(ambil_semua_tugas(), ensure_ascii=False, indent=2)
    return kirim_unduhan(isi, "json", "application/json")

if __name__ == "__main__":
    catat("Server berjalan di http://127.0.0.1:5000 (Ctrl+C untuk berhenti)")
    threading.Timer(1, webbrowser.open, ["http://127.0.0.1:5000"]).start()
    app.run(host="127.0.0.1", port=5000)
