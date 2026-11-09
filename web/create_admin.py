import getpass

from argon2 import PasswordHasher
from pymysql.err import IntegrityError

from .db import connection

def main():
    username = input("Username admin: ").strip()
    if not username:
        print("Dibatalkan: username kosong.")
        return

    pw1 = getpass.getpass("Password (minimal 12 karakter, layar tidak menampilkan apa pun): ")
    print(f"  -> terbaca {len(pw1)} karakter")
    if len(pw1) < 12:
        print("Dibatalkan: password kurang dari 12 karakter.")
        return

    pw2 = getpass.getpass("Ulangi password: ")
    print(f"  -> terbaca {len(pw2)} karakter")
    if pw1 != pw2:
        print("Dibatalkan: kedua password tidak sama.")
        return

    try:
        with connection() as conn, conn.cursor() as cur:
            cur.execute(
                "INSERT INTO users (username, password_hash, role) VALUES (%s, %s, 'admin')",
                (username, PasswordHasher().hash(pw1)),
            )
        print("Admin dibuat.")
    except IntegrityError:
        print("Username sudah ada.")

if __name__ == "__main__":
    main()