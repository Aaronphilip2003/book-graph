from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from ..db import engine

router = APIRouter(prefix="/api/widgets", tags=["widgets"])


def rows_to_dicts(result):
    # Use mappings() for nice dict-like rows across dialects
    return [dict(row) for row in result.mappings().all()]


# -----------------------------
# Books per domain
# -----------------------------
@router.get("/books-per-domain")
async def books_per_domain():
    sql = text("""
        SELECT d.name AS domain, COUNT(*) AS total
        FROM books b
        JOIN domains d ON b.domain_id = d.domain_id
        GROUP BY d.name
        ORDER BY total DESC;
    """)
    try:
        async with engine.connect() as conn:
            result = await conn.execute(sql)
            data = rows_to_dicts(result)
        return {"data": data}
    except SQLAlchemyError as e:
        raise HTTPException(status_code=500, detail=str(e))


# -----------------------------
# Books per subject
# -----------------------------
@router.get("/books-per-subject")
async def books_per_subject():
    sql = text("""
        SELECT s.name AS subject, COUNT(*) AS total
        FROM books b
        JOIN subjects s ON b.subject_id = s.subject_id
        GROUP BY s.name
        ORDER BY total DESC;
    """)
    try:
        async with engine.connect() as conn:
            result = await conn.execute(sql)
            data = rows_to_dicts(result)
        return {"data": data}
    except SQLAlchemyError as e:
        raise HTTPException(status_code=500, detail=str(e))


# -----------------------------
# Books per genre
# -----------------------------
@router.get("/books-per-genre")
async def books_per_genre():
    sql = text("""
        SELECT g.name AS genre, COUNT(*) AS total
        FROM books b
        JOIN genres g ON b.genre_id = g.genre_id
        GROUP BY g.name
        ORDER BY total DESC;
    """)
    try:
        async with engine.connect() as conn:
            result = await conn.execute(sql)
            data = rows_to_dicts(result)
        return {"data": data}
    except SQLAlchemyError as e:
        raise HTTPException(status_code=500, detail=str(e))


# -----------------------------
# Read vs Unread by domain
# -----------------------------
@router.get("/read-vs-unread-domain")
async def read_vs_unread_domain():
    sql = text("""
        SELECT
            d.name AS domain,
            SUM(CASE WHEN b.read_status THEN 1 ELSE 0 END) AS read,
            SUM(CASE WHEN NOT b.read_status THEN 1 ELSE 0 END) AS unread
        FROM books b
        JOIN domains d ON b.domain_id = d.domain_id
        GROUP BY d.name
        ORDER BY d.name;
    """)
    try:
        async with engine.connect() as conn:
            result = await conn.execute(sql)
            data = rows_to_dicts(result)
        return {"data": data}
    except SQLAlchemyError as e:
        raise HTTPException(status_code=500, detail=str(e))


# -----------------------------
# Borrowers leaderboard
# -----------------------------
@router.get("/borrowers")
async def borrowers(limit: int = Query(50, ge=1, le=500)):
    sql = text(f"""
        SELECT br.name, COUNT(bh.book_id) AS total
        FROM borrowers br
        JOIN borrow_history bh ON br.borrower_id = bh.borrower_id
        GROUP BY br.name
        ORDER BY total DESC
        LIMIT :limit;
    """)
    try:
        async with engine.connect() as conn:
            result = await conn.execute(sql, {"limit": limit})
            data = rows_to_dicts(result)
        return {"data": data, "limit": limit}
    except SQLAlchemyError as e:
        raise HTTPException(status_code=500, detail=str(e))


# -----------------------------
# Most read authors
# -----------------------------
@router.get("/most-read-authors")
async def most_read_authors(limit: int = Query(50, ge=1, le=500)):
    sql = text("""
        SELECT a.name, SUM(CASE WHEN b.read_status THEN 1 ELSE 0 END) AS read_books
        FROM authors a
        JOIN book_authors ba ON a.author_id = ba.author_id
        JOIN books b ON b.book_id = ba.book_id
        GROUP BY a.name
        ORDER BY read_books DESC
        LIMIT :limit;
    """)
    try:
        async with engine.connect() as conn:
            result = await conn.execute(sql, {"limit": limit})
            data = rows_to_dicts(result)
        return {"data": data, "limit": limit}
    except SQLAlchemyError as e:
        raise HTTPException(status_code=500, detail=str(e))
