from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from ..llm_helper import ask_llm
import httpx
import json
import re
import os

router = APIRouter(prefix="/api", tags=["question"])

MODEL_USED = os.getenv("LLM_MODEL", "phi4-mini:3.8b")


class QuestionRequest(BaseModel):
    question: str


@router.post("/question")
async def ask_question(req: QuestionRequest):
    """
    Converts a natural language question into a SQL query using your local LLM,
    executes it safely through /api/query, and returns both the SQL and its result.
    """
    question = req.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="Empty question provided.")

    # Step 1: Fetch schema for context
    schema_url = "http://localhost:8000/api/schema"
    async with httpx.AsyncClient() as client:
        schema_resp = await client.get(schema_url)
        if schema_resp.status_code != 200:
            raise HTTPException(status_code=500, detail="Failed to fetch schema.")
        schema_data = schema_resp.json()

    # Step 2: Build a very explicit prompt for PostgreSQL and small models
    prompt = f"""
You are an expert SQL generator for a **PostgreSQL** database.

Your task:
- Generate exactly ONE valid PostgreSQL SELECT query.
- The query must end with a semicolon and nothing else.
- Do NOT include natural language explanations or markdown.
- Do NOT use MySQL-only syntax (like GROUP_CONCAT, CHAR_LENGTH, etc.).
- Do NOT invent tables or columns not in the schema.
- The correct clause order must be:
  SELECT → FROM → JOIN → WHERE → GROUP BY → ORDER BY → LIMIT.

Examples:

Question: show all unread books
SQL: SELECT title FROM books WHERE read_status = false;

Question: show all authors who wrote physics books
SQL: SELECT DISTINCT a.name
     FROM authors a
     JOIN book_authors ba ON a.author_id = ba.author_id
     JOIN books b ON b.book_id = ba.book_id
     JOIN subjects s ON b.subject_id = s.subject_id
     WHERE s.name ILIKE '%Physics%';

Schema (in JSON format):
{json.dumps(schema_data, indent=2)}

User question:
\"\"\"{question}\"\"\"

Output:
- Only the SQL query that answers the question.
- End your response with a semicolon and nothing else.
"""

    # Step 3: Ask the local LLM (Ollama-based)
    try:
        sql = ask_llm(prompt)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"LLM request failed: {str(e)}")

    # Step 4: Clean and extract SQL only (handles commentary safely)
    sql_raw = re.sub(r"```(sql)?", "", sql, flags=re.IGNORECASE).strip()

    # Find all SELECT statements ending with a semicolon
    matches = re.findall(r"(?is)(select\s+.*?;)", sql_raw)

    if matches:
        # Pick the last match, in case model included description first
        sql = matches[-1].strip()
    else:
        # Fallback: try to recover a single-line SELECT if semicolon missing
        lines = [l.strip() for l in sql_raw.splitlines() if l.strip()]
        sql = next((l for l in lines if l.lower().startswith("select")), "")

    if not sql:
        raise HTTPException(status_code=400, detail=f"No valid SQL found in LLM response: {sql_raw[:200]}...")

    # Step 5: Quick validation & MySQL keyword guard
    forbidden_patterns = [
        "group_concat", "char_length", "authorship.", "concat(",
        "update ", "insert ", "delete ", "drop ", "create ", "truncate "
    ]
    for word in forbidden_patterns:
        if word in sql.lower():
            raise HTTPException(
                status_code=400,
                detail=f"Generated query contains invalid or non-PostgreSQL syntax: {word}"
            )

    if not sql.lower().startswith("select"):
        raise HTTPException(status_code=400, detail=f"Generated text is not valid SQL: {sql}")

    # Step 6: Execute SQL via /api/query
    try:
        async with httpx.AsyncClient() as client:
            result = await client.post("http://localhost:8000/api/query", json={"query": sql})
            result.raise_for_status()
            data = result.json()
    except httpx.HTTPError as e:
        raise HTTPException(status_code=500, detail=f"Query execution failed: {str(e)}")

    # Step 7: Return everything cleanly
    return {
        "model_used": MODEL_USED,
        "sql": sql,
        "result": data
    }
