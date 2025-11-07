from fastapi import FastAPI
from .db import Base, engine
from .routers import query, schema, question, widgets

app = FastAPI(title="Book Graph API")

@app.on_event("startup")
async def startup():
    # Ensures connection
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    print("✅ Database ready")

app.include_router(query.router)
app.include_router(schema.router)
app.include_router(question.router)
app.include_router(widgets.router)

@app.get("/")
async def root():
    return {"message": "Book Graph API is running"}
