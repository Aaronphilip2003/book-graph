import os
import sys
import argparse
import re
from datetime import date
from typing import List, Optional, Tuple, Dict

import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from dotenv import load_dotenv


# ------------- Config & Helpers -------------

def normalize(s: Optional[str]) -> Optional[str]:
    if s is None:
        return None
    if isinstance(s, float) and pd.isna(s):
        return None
    s = str(s).strip()
    if s == "" or s.lower() in {"nan", "none", "null"}:
        return None
    # collapse internal whitespace
    s = re.sub(r"\s+", " ", s)
    return s

MULTI_SEP_PATTERN = re.compile(r"\s*[,/;]\s*")

def parse_multi(s: Optional[str]) -> List[str]:
    s = normalize(s)
    if not s:
        return []
    parts = MULTI_SEP_PATTERN.split(s)
    # drop empties, de-dup case-insensitively but keep original casing of first occurrence
    seen_lower = set()
    out = []
    for p in parts:
        pl = p.lower()
        if p and pl not in seen_lower:
            seen_lower.add(pl)
            out.append(p)
    return out

def to_bool_read(s: Optional[str]) -> bool:
    s = normalize(s)
    if not s:
        return False
    return s.strip().lower() in {"y", "yes", "true", "1"}


# map simple lookup tables -> (id_column, name_column)
LOOKUP = {
    "genres": ("genre_id", "name"),
    "domains": ("domain_id", "name"),
    "subjects": ("subject_id", "name"),
    "authors": ("author_id", "name"),
    "characters": ("character_id", "name"),
    "borrowers": ("borrower_id", "name"),
}

def derive_sync_url() -> str:
    """
    Uses DATABASE_URL if present; converts asyncpg -> psycopg2 for sync SQLAlchemy engine.
    Falls back to a sensible default for the docker-compose network.
    """
    url = os.getenv("DATABASE_URL", "postgresql+asyncpg://postgres:postgres@db:5432/bookgraph")
    # if already a sync driver, keep it
    if "+asyncpg" in url:
        url = url.replace("+asyncpg", "+psycopg2")
    # if someone uses psycopg3, also fine: postgresql+psycopg://...
    return url


# ------------- DB ops (UPSERT helpers) -------------

def upsert_lookup(engine: Engine, table: str, value: Optional[str]) -> Optional[int]:
    """Insert-or-reuse a single lookup value; returns its id (or None if value is None)."""
    if value is None:
        return None
    id_col, name_col = LOOKUP[table]
    sql = text(f"""
        INSERT INTO {table} ({name_col})
        VALUES (:name)
        ON CONFLICT ({name_col})
        DO UPDATE SET {name_col} = EXCLUDED.{name_col}
        RETURNING {id_col}
    """)
    with engine.begin() as conn:
        rid = conn.execute(sql, {"name": value}).scalar()
    return int(rid)

def upsert_multi_lookup(engine: Engine, table: str, values: List[str]) -> List[int]:
    ids = []
    for v in values:
        rid = upsert_lookup(engine, table, v)
        if rid is not None:
            ids.append(rid)
    return ids

def find_existing_book(engine: Engine, title: str, first_author_id: Optional[int]) -> Optional[int]:
    """
    Try to find an existing book by (title, first_author).
    If we don't have an author, fallback to title-only match.
    """
    with engine.begin() as conn:
        if first_author_id is not None:
            q = text("""
                SELECT b.book_id
                FROM books b
                JOIN book_authors ba ON ba.book_id = b.book_id
                WHERE b.title ILIKE :title AND ba.author_id = :aid
                LIMIT 1
            """)
            bid = conn.execute(q, {"title": title, "aid": first_author_id}).scalar()
            if bid:
                return int(bid)
        # fallback: title only
        q2 = text("""
            SELECT b.book_id
            FROM books b
            WHERE b.title ILIKE :title
            LIMIT 1
        """)
        bid2 = conn.execute(q2, {"title": title}).scalar()
        return int(bid2) if bid2 else None

def insert_book(engine: Engine, title: str,
                genre_id: Optional[int],
                domain_id: Optional[int],
                subject_id: Optional[int],
                read_status: bool) -> int:
    sql = text("""
        INSERT INTO books (title, genre_id, domain_id, subject_id, read_status)
        VALUES (:title, :gid, :did, :sid, :read_status)
        RETURNING book_id
    """)
    with engine.begin() as conn:
        bid = conn.execute(sql, {
            "title": title,
            "gid": genre_id,
            "did": domain_id,
            "sid": subject_id,
            "read_status": read_status
        }).scalar()
    return int(bid)

def ensure_book_links(engine: Engine, book_id: int, author_ids: List[int], character_ids: List[int]) -> Tuple[int, int]:
    """
    Insert into book_authors / book_characters with ON CONFLICT DO NOTHING.
    Returns (#added_authors_links, #added_character_links).
    """
    added_a = 0
    added_c = 0
    with engine.begin() as conn:
        for aid in author_ids:
            sql = text("""
                INSERT INTO book_authors (book_id, author_id)
                VALUES (:bid, :aid)
                ON CONFLICT DO NOTHING
            """)
            res = conn.execute(sql, {"bid": book_id, "aid": aid})
            # SQLAlchemy 2.0 doesn't give rowcount reliably across DBs; we can ignore.
            added_a += 1
        for cid in character_ids:
            sql = text("""
                INSERT INTO book_characters (book_id, character_id)
                VALUES (:bid, :cid)
                ON CONFLICT DO NOTHING
            """)
            conn.execute(sql, {"bid": book_id, "cid": cid})
            added_c += 1
    return added_a, added_c

def upsert_borrow(engine: Engine, book_id: int, borrower_name: Optional[str]) -> Optional[int]:
    """
    If borrower is present, ensure borrower exists and create an open borrow record
    only if one isn't already open for this book.
    """
    borrower_name = normalize(borrower_name)
    if not borrower_name:
        return None

    borrower_id = upsert_lookup(engine, "borrowers", borrower_name)

    with engine.begin() as conn:
        # Is there already an open borrow for this book?
        open_q = text("""
            SELECT borrow_id FROM borrow_history
            WHERE book_id = :bid AND status = 'borrowed' AND return_date IS NULL
            LIMIT 1
        """)
        existing = conn.execute(open_q, {"bid": book_id}).scalar()
        if existing:
            return int(existing)

        ins = text("""
            INSERT INTO borrow_history (book_id, borrower_id, borrow_date, status)
            VALUES (:bid, :bor, :bdate, 'borrowed')
            RETURNING borrow_id
        """)
        rid = conn.execute(ins, {"bid": book_id, "bor": borrower_id, "bdate": None}).scalar()
        return int(rid)


# ------------- Ingestion -------------

EXPECTED_COLUMNS = {
    "Name": "title",
    "Author": "author",
    "Genre": "genre",
    "Domain": "domain",
    "Subject": "subject",
    "Character": "character",
    "Borrowed by": "borrowed_by",
    "Read": "read",
}

def load_excel(path: str) -> pd.DataFrame:
    df = pd.read_excel(path, engine="openpyxl")
    # rename if the sheet has exactly these headers; otherwise we try best-effort mapping
    cols = {c: c for c in df.columns}
    for src, dst in EXPECTED_COLUMNS.items():
        # try to map case-insensitively
        match = next((c for c in df.columns if c.strip().lower() == src.lower()), None)
        if match and match != dst:
            cols[match] = src
    df = df.rename(columns=cols)

    missing = [c for c in EXPECTED_COLUMNS.keys() if c not in df.columns]
    if missing:
        print(f"⚠️  Missing columns in Excel (will ingest with NULLs where needed): {missing}")

    # keep only relevant columns
    present = [c for c in EXPECTED_COLUMNS.keys() if c in df.columns]
    return df[present].copy()

def ingest_dataframe(engine: Engine, df: pd.DataFrame, dry_run: bool = False) -> Dict[str, int]:
    counters = {
        "rows_seen": 0,
        "books_inserted": 0,
        "books_matched": 0,
        "author_links": 0,
        "character_links": 0,
        "borrow_records": 0,
    }

    for _, row in df.iterrows():
        counters["rows_seen"] += 1

        title = normalize(row.get("Name"))
        if not title:
            print("⏭️  Skipping row without a title.")
            continue

        genre_id   = upsert_lookup(engine, "genres",   normalize(row.get("Genre")))     if not dry_run else None
        domain_id  = upsert_lookup(engine, "domains",  normalize(row.get("Domain")))    if not dry_run else None
        subject_id = upsert_lookup(engine, "subjects", normalize(row.get("Subject")))   if not dry_run else None

        authors     = parse_multi(row.get("Author"))
        characters  = parse_multi(row.get("Character"))
        read_status = to_bool_read(row.get("Read"))
        borrowed_by = normalize(row.get("Borrowed by"))

        author_ids    = upsert_multi_lookup(engine, "authors", authors)     if not dry_run else []
        character_ids = upsert_multi_lookup(engine, "characters", characters) if not dry_run else []

        first_author_id = author_ids[0] if author_ids else None

        book_id = None
        if not dry_run:
            existing_id = find_existing_book(engine, title, first_author_id)
            if existing_id:
                book_id = existing_id
                counters["books_matched"] += 1
                # Optionally update read_status/domain/subject/genre if provided
                upd = text("""
                    UPDATE books
                    SET genre_id = COALESCE(:gid, genre_id),
                        domain_id = COALESCE(:did, domain_id),
                        subject_id = COALESCE(:sid, subject_id),
                        read_status = COALESCE(:r, read_status)
                    WHERE book_id = :bid
                """)
                with engine.begin() as conn:
                    conn.execute(upd, {
                        "gid": genre_id, "did": domain_id, "sid": subject_id,
                        "r": read_status, "bid": book_id
                    })
            else:
                book_id = insert_book(engine, title, genre_id, domain_id, subject_id, read_status)
                counters["books_inserted"] += 1

            a_added, c_added = ensure_book_links(engine, book_id, author_ids, character_ids)
            counters["author_links"] += a_added
            counters["character_links"] += c_added

            borrow_id = upsert_borrow(engine, book_id, borrowed_by)
            if borrow_id:
                counters["borrow_records"] += 1

        else:
            # dry run: just print what would happen
            print(f"[DRY RUN] Would insert book '{title}' with "
                  f"G={genre_id} D={domain_id} S={subject_id} read={read_status}, "
                  f"authors={authors}, characters={characters}, borrowed_by={borrowed_by}")

    return counters


# ------------- CLI -------------

def main():
    load_dotenv()
    parser = argparse.ArgumentParser(description="Ingest Excel into Postgres (normalized schema).")
    parser.add_argument("excel_path", help="Path to Excel file (e.g., api/data/books.xlsx)")
    parser.add_argument("--dry-run", action="store_true", help="Parse and show actions without writing to DB.")
    args = parser.parse_args()

    excel_path = args.excel_path
    if not os.path.exists(excel_path):
        print(f"❌ Excel file not found: {excel_path}")
        sys.exit(1)

    sync_url = derive_sync_url()
    engine = create_engine(sync_url, future=True)

    print(f"🔌 Using DB: {sync_url}")
    print(f"📄 Reading: {excel_path}")

    df = load_excel(excel_path)
    if df.empty:
        print("ℹ️  No rows found in the Excel sheet.")
        sys.exit(0)

    stats = ingest_dataframe(engine, df, dry_run=args.dry_run)

    print("\n✅ Ingestion complete.")
    for k, v in stats.items():
        print(f"  - {k}: {v}")


if __name__ == "__main__":
    main()
