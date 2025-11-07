from fastapi import APIRouter, HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from ..db import engine

router = APIRouter(prefix="/api", tags=["schema"])


@router.get("/schema")
async def get_schema():
    """
    Returns a structured representation of all tables,
    their columns, and foreign key relationships.
    """
    try:
        async with engine.connect() as conn:
            # Fetch table → columns
            columns_sql = text("""
                SELECT
                    table_name,
                    column_name,
                    data_type,
                    is_nullable,
                    column_default
                FROM information_schema.columns
                WHERE table_schema = 'public'
                ORDER BY table_name, ordinal_position;
            """)
            result_cols = await conn.execute(columns_sql)
            col_rows = result_cols.fetchall()

            # Fetch foreign keys
            fk_sql = text("""
                SELECT
                    tc.table_name AS table_name,
                    kcu.column_name AS column_name,
                    ccu.table_name AS foreign_table_name,
                    ccu.column_name AS foreign_column_name
                FROM
                    information_schema.table_constraints AS tc
                    JOIN information_schema.key_column_usage AS kcu
                      ON tc.constraint_name = kcu.constraint_name
                    JOIN information_schema.constraint_column_usage AS ccu
                      ON ccu.constraint_name = tc.constraint_name
                WHERE constraint_type = 'FOREIGN KEY'
                  AND tc.table_schema = 'public';
            """)
            result_fks = await conn.execute(fk_sql)
            fk_rows = result_fks.fetchall()

        # Organize by table
        schema = {}
        for row in col_rows:
            t = row.table_name
            if t not in schema:
                schema[t] = {"columns": [], "foreign_keys": []}
            schema[t]["columns"].append({
                "name": row.column_name,
                "type": row.data_type,
                "nullable": row.is_nullable == "YES",
                "default": row.column_default,
            })

        for row in fk_rows:
            if row.table_name in schema:
                schema[row.table_name]["foreign_keys"].append({
                    "column": row.column_name,
                    "references_table": row.foreign_table_name,
                    "references_column": row.foreign_column_name,
                })

        return {"tables": schema}

    except SQLAlchemyError as e:
        raise HTTPException(status_code=500, detail=f"Schema query failed: {str(e)}")
