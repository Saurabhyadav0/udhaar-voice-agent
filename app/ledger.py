"""The udhaar (credit) book: customers and entries in SQLite.

Amounts are whole rupees. 'credit' = customer took goods on udhaar (they owe
more). 'payment' = customer paid back (they owe less).
"""
import sqlite3
import time
import urllib.parse
from pathlib import Path

from .names import best_matches

MAX_AMOUNT = 50_000  # a kirana udhaar entry above this is almost surely a mishearing


class LedgerError(ValueError):
    pass


class Ledger:
    def __init__(self, path: str | Path = "data/ledger.db"):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS customers (
              id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, phone TEXT,
              created_at REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS entries (
              id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(id),
              kind TEXT NOT NULL CHECK (kind IN ('credit','payment')),
              amount INTEGER NOT NULL CHECK (amount > 0), items TEXT,
              created_at REAL NOT NULL, undone INTEGER NOT NULL DEFAULT 0);
            """
        )

    # ---- customers -------------------------------------------------------
    def names(self) -> list[str]:
        return [r["name"] for r in self.db.execute("SELECT name FROM customers ORDER BY name")]

    def find(self, spoken: str) -> dict:
        """Resolve a spoken name. Returns exact / ambiguous / not_found."""
        matches = best_matches(spoken, self.names())
        if not matches:
            return {"status": "not_found", "spoken": spoken}
        top, score = matches[0]
        runner_up = matches[1][1] if len(matches) > 1 else 0
        if score >= 0.85 and score - runner_up >= 0.1:
            return {"status": "found", "name": top, "score": score}
        return {"status": "ambiguous", "spoken": spoken, "candidates": [m[0] for m in matches]}

    def add_customer(self, name: str, phone: str | None = None) -> dict:
        name = " ".join(name.split()).title() if name.isascii() else " ".join(name.split())
        if not name:
            raise LedgerError("empty name")
        phone = _clean_phone(phone) if phone else None
        existing = self.find(name)
        if existing["status"] == "found":
            raise LedgerError(f"customer already exists: {existing['name']}")
        self.db.execute("INSERT INTO customers(name, phone, created_at) VALUES (?,?,?)",
                        (name, phone, time.time()))
        self.db.commit()
        return {"name": name, "phone": phone}

    def set_phone(self, name: str, phone: str) -> dict:
        cid = self._cid(name)
        phone = _clean_phone(phone)
        self.db.execute("UPDATE customers SET phone=? WHERE id=?", (phone, cid))
        self.db.commit()
        return {"name": name, "phone": phone}

    # ---- entries ---------------------------------------------------------
    def add_entry(self, name: str, kind: str, amount: int, items: str | None = None) -> dict:
        if kind not in ("credit", "payment"):
            raise LedgerError("kind must be credit or payment")
        if not isinstance(amount, int) or amount <= 0:
            raise LedgerError("amount must be a positive whole number of rupees")
        if amount > MAX_AMOUNT:
            raise LedgerError(f"amount {amount} is above the {MAX_AMOUNT} sanity limit")
        cid = self._cid(name)
        cur = self.db.execute(
            "INSERT INTO entries(customer_id, kind, amount, items, created_at) VALUES (?,?,?,?,?)",
            (cid, kind, amount, items, time.time()))
        self.db.commit()
        return {"entry_id": cur.lastrowid, "name": name, "kind": kind, "amount": amount,
                "items": items, "balance": self.balance(name)}

    def undo_last(self) -> dict:
        row = self.db.execute(
            "SELECT e.id, c.name, e.kind, e.amount FROM entries e JOIN customers c ON c.id=e.customer_id "
            "WHERE e.undone=0 ORDER BY e.id DESC LIMIT 1").fetchone()
        if not row:
            raise LedgerError("nothing to undo")
        self.db.execute("UPDATE entries SET undone=1 WHERE id=?", (row["id"],))
        self.db.commit()
        return {"undone_entry": dict(row), "balance": self.balance(row["name"])}

    def balance(self, name: str) -> int:
        cid = self._cid(name)
        r = self.db.execute(
            "SELECT COALESCE(SUM(CASE kind WHEN 'credit' THEN amount ELSE -amount END),0) b "
            "FROM entries WHERE customer_id=? AND undone=0", (cid,)).fetchone()
        return int(r["b"])

    def history(self, name: str, limit: int = 5) -> list[dict]:
        cid = self._cid(name)
        rows = self.db.execute(
            "SELECT kind, amount, items, created_at FROM entries WHERE customer_id=? AND undone=0 "
            "ORDER BY id DESC LIMIT ?", (cid, limit))
        return [{**dict(r), "date": time.strftime("%d %b", time.localtime(r["created_at"]))} for r in rows]

    def dues(self) -> list[dict]:
        rows = self.db.execute(
            "SELECT c.name, c.phone, COALESCE(SUM(CASE e.kind WHEN 'credit' THEN e.amount "
            "ELSE -e.amount END),0) bal, MAX(e.created_at) last FROM customers c "
            "LEFT JOIN entries e ON e.customer_id=c.id AND e.undone=0 GROUP BY c.id ORDER BY bal DESC")
        return [{"name": r["name"], "phone": r["phone"], "balance": int(r["bal"]),
                 "last_entry": time.strftime("%d %b", time.localtime(r["last"])) if r["last"] else None}
                for r in rows]

    def reminder(self, name: str) -> dict:
        r = self.db.execute("SELECT phone FROM customers WHERE name=?", (name,)).fetchone()
        bal = self.balance(name)
        if bal <= 0:
            raise LedgerError(f"{name} owes nothing (balance {bal})")
        msg = (f"नमस्ते {name} जी, आपके खाते में ₹{bal} बाकी हैं। "
               f"सुविधा अनुसार चुका दीजिए। धन्यवाद।")
        phone = r["phone"] if r else None
        link = (f"https://wa.me/91{phone}?text={urllib.parse.quote(msg)}" if phone
                else f"https://wa.me/?text={urllib.parse.quote(msg)}")
        return {"name": name, "balance": bal, "message": msg, "whatsapp_link": link,
                "has_phone": bool(phone)}

    def _cid(self, name: str) -> int:
        r = self.db.execute("SELECT id FROM customers WHERE name=?", (name,)).fetchone()
        if not r:
            raise LedgerError(f"no customer named exactly '{name}'; call find_customer first")
        return r["id"]


def _clean_phone(phone: str) -> str:
    digits = "".join(ch for ch in str(phone) if ch.isdigit())
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    if len(digits) != 10:
        raise LedgerError(f"phone must be 10 digits, got {len(digits)}")
    return digits
