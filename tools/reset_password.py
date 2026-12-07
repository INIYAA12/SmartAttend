"""Reset (or create) a login straight in the database and clear any lockout.

    python tools/reset_password.py                      -> resets admin, hod, teacher_a/b/c to the demo passwords
    python tools/reset_password.py hod NewPass123 hod   -> username, password, role (admin|hod|teacher)
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from werkzeug.security import generate_password_hash

import config
from database.db import init_db, execute, query_one

DEMO = [("admin", "admin123", "admin"), ("hod", "hod12345", "hod"),
        ("teacher_a", "teacher123", "teacher"), ("teacher_b", "teacher123", "teacher"),
        ("teacher_c", "teacher123", "teacher")]


def set_login(username, password, role):
    h = generate_password_hash(password)
    if query_one("SELECT id FROM users WHERE username = ?", (username,)):
        execute("UPDATE users SET password_hash = ?, role = ?, must_change_password = 0 WHERE username = ?", (h, role, username))
        action = "reset"
    else:
        execute("INSERT INTO users (username, password_hash, role, full_name) VALUES (?, ?, ?, ?)", (username, h, role, username))
        action = "created"
    execute("DELETE FROM login_attempts WHERE username = ?", (username,))
    print(f"  {action}: {username} / {password}  ({role})")


if __name__ == "__main__":
    init_db()
    print(f"Database: {config.MYSQL_DATABASE} on {config.MYSQL_HOST}")
    if len(sys.argv) == 4:
        set_login(sys.argv[1], sys.argv[2], sys.argv[3])
    else:
        for u, p, r in DEMO:
            set_login(u, p, r)
