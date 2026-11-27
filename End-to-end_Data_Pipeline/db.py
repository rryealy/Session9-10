from typing import Optional, List, Dict
from datetime import date, timedelta
from sqlalchemy import create_engine, text
from pydantic_settings import BaseSettings, SettingsConfigDict
import pandas as pd
import logging

log = logging.getLogger(__name__)

class DBSettings(BaseSettings):
    database_url: str
    student_name: str

    model_config = SettingsConfigDict(
        env_file=".env", case_sensitive=False, extra="ignore"
    )

settings = DBSettings()
engine = create_engine(settings.database_url)

SCHEMA = "ai_engineer"
ARTICLES_TABLE = f'"{SCHEMA}".articles_{settings.student_name}'
ATTRITION_TABLE_NAME = f"raw_attrition_{settings.student_name}"
ATTRITION_TABLE = f'"{SCHEMA}".{ATTRITION_TABLE_NAME}'

def init_db():
    """Create tables and indexes if they don't exist."""
    ddl = f"""
    CREATE TABLE IF NOT EXISTS {ARTICLES_TABLE} (
        id           SERIAL PRIMARY KEY,
        title        TEXT NOT NULL,
        url          TEXT UNIQUE NOT NULL,
        source       TEXT NOT NULL,
        content      TEXT,
        published_at TIMESTAMP,
        scraped_at   TIMESTAMP DEFAULT NOW()
    );
    CREATE INDEX IF NOT EXISTS idx_articles_source
        ON {ARTICLES_TABLE}(source);
    CREATE INDEX IF NOT EXISTS idx_articles_published
        ON {ARTICLES_TABLE}(published_at DESC);
    """
    with engine.begin() as conn:
        conn.execute(text(ddl))
    log.info("Database ready. Table: %s", ARTICLES_TABLE)

def save_articles(df: pd.DataFrame) -> int:
    """Insert articles with ON CONFLICT — safe to re-run."""
    if df.empty:
        log.warning("DataFrame kosong, tidak ada yang di-insert.")
        return 0

    inserted = 0
    with engine.begin() as conn:
        for _, row in df.iterrows():
            result = conn.execute(
                text(f"""
                    INSERT INTO {ARTICLES_TABLE}
                        (title, url, source, content, published_at)
                    VALUES
                        (:title, :url, :source, :content, :published_at)
                    ON CONFLICT (url) DO NOTHING
                """),
                {
                    "title": row["title"],
                    "url": row["url"],
                    "source": row["source"],
                    "content": row["content"],
                    "published_at": row["published_at"]
                    if pd.notna(row["published_at"])
                    else None,
                },
            )
            inserted += result.rowcount

    log.info("Insert selesai: %d baru dari %d record.", inserted, len(df))
    return inserted


def count_articles() -> int:
    """Count total articles in DB."""
    with engine.connect() as conn:
        result = conn.execute(text(f"SELECT COUNT(*) FROM {ARTICLES_TABLE}"))
        return result.scalar()


def _fetch_all(query: str, params: Optional[Dict] = None) -> List[Dict]:
    """Helper: jalankan query parameterized, return list of dict."""
    with engine.connect() as conn:
        rows = conn.execute(text(query), params or {}).mappings().all()
    return [dict(r) for r in rows]


def count_articles_by_source() -> Dict[str, int]:
    """
    Hitung jumlah artikel per source.
    Return contoh: {"bbc": 50, "nytimes": 30, "books.toscrape": 200}
    """
    # TODO 18
    query = f"""
        SELECT source, COUNT(*) AS total
        FROM {ARTICLES_TABLE}
        GROUP BY source
        ORDER BY total DESC
    """
    with engine.connect() as conn:
        rows = conn.execute(text(query)).fetchall()
    return {row[0]: row[1] for row in rows}


def get_articles(
    source: Optional[str] = None,
    title: Optional[str] = None,
    limit: int = 20,
) -> List[Dict]:
    """
    Cari articles dengan optional filter source dan title.

    Contoh pemanggilan:
      get_articles(source="bbc", limit=5)           → artikel BBC saja
      get_articles(title="python", limit=10)         → judul mengandung "python"
      get_articles(source="bbc", title="AI", limit=5) → BBC + judul ada "AI"
    """
    # TODO 19: Query dinamis, values selalu lewat parameter (aman dari SQL injection)
    query = f"SELECT * FROM {ARTICLES_TABLE} WHERE 1=1"
    params: Dict = {"limit": limit}

    if source:
        query += " AND source = :source"
        params["source"] = source
    if title:
        query += " AND title ILIKE :title"
        params["title"] = f"%{title}%"

    query += " ORDER BY published_at DESC NULLS LAST LIMIT :limit"
    return _fetch_all(query, params)


def get_article_by_id(article_id: int) -> Optional[Dict]:
    """Get single article by ID. Return None jika tidak ditemukan."""
    # TODO 20
    with engine.connect() as conn:
        row = conn.execute(
            text(f"SELECT * FROM {ARTICLES_TABLE} WHERE id = :id"),
            {"id": article_id},
        ).mappings().first()
    return dict(row) if row else None

def get_attrition_summary() -> Dict:
    """
    Overall stats: total karyawan, jumlah & rate attrition.
    Return contoh: {"total_employees": 1470, "attrition_yes": 237, ...}
    """
    # TODO 21
    query = f"""
        SELECT
            COUNT(*) AS total_employees,
            COUNT(*) FILTER (WHERE "Attrition" = 'Yes') AS attrition_yes,
            COUNT(*) FILTER (WHERE "Attrition" = 'No')  AS attrition_no,
            ROUND(
                COUNT(*) FILTER (WHERE "Attrition" = 'Yes')::numeric
                / NULLIF(COUNT(*), 0), 4
            )::float AS attrition_rate
        FROM {ATTRITION_TABLE}
    """
    result = _fetch_all(query)
    return result[0]


def get_attrition_by_department() -> List[Dict]:
    """
    Attrition rate + avg income per department.
    Ini gabungan query 1 & 2 dari transform_attrition.sql Session 9.
    """
    # TODO 22
    query = f"""
        SELECT
            "Department",
            COUNT(*) AS total,
            COUNT(*) FILTER (WHERE "Attrition" = 'Yes') AS attrition_count,
            ROUND(
                COUNT(*) FILTER (WHERE "Attrition" = 'Yes')::numeric / COUNT(*), 3
            )::float AS attrition_rate,
            ROUND(AVG("MonthlyIncome")::numeric, 2)::float AS avg_income
        FROM {ATTRITION_TABLE}
        GROUP BY "Department"
        ORDER BY attrition_rate DESC
    """
    return _fetch_all(query)


def get_attrition_by_tenure() -> List[Dict]:
    """
    Attrition by tenure bucket.
    Ini query 3 dari transform_attrition.sql Session 9.
    """
    # TODO 23
    query = f"""
        SELECT
            CASE
                WHEN "YearsAtCompany" < 2 THEN '1. new (<2y)'
                WHEN "YearsAtCompany" < 5 THEN '2. mid (2-5y)'
                ELSE '3. veteran (5y+)'
            END AS tenure_bucket,
            COUNT(*) AS total,
            COUNT(*) FILTER (WHERE "Attrition" = 'Yes') AS attrition_count,
            ROUND(
                COUNT(*) FILTER (WHERE "Attrition" = 'Yes')::numeric / COUNT(*), 3
            )::float AS attrition_rate
        FROM {ATTRITION_TABLE}
        GROUP BY tenure_bucket
        ORDER BY tenure_bucket
    """
    return _fetch_all(query)


def get_attrition_by_overtime() -> List[Dict]:
    """
    Attrition by overtime status.
    Ini query 4 dari transform_attrition.sql Session 9.
    """
    # TODO 24
    query = f"""
        SELECT
            "OverTime",
            COUNT(*) AS total,
            COUNT(*) FILTER (WHERE "Attrition" = 'Yes') AS attrition_count,
            ROUND(
                COUNT(*) FILTER (WHERE "Attrition" = 'Yes')::numeric / COUNT(*), 3
            )::float AS attrition_rate
        FROM {ATTRITION_TABLE}
        GROUP BY "OverTime"
        ORDER BY "OverTime"
    """
    return _fetch_all(query)


def get_top_earners_by_department(limit_per_dept: int = 5) -> List[Dict]:
    """
    Top earners per department menggunakan RANK() window function.
    Ini query 5 dari transform_attrition.sql Session 9.
    """
    # TODO 25
    query = f"""
        SELECT *
        FROM (
            SELECT
                "EmployeeNumber",
                "Department",
                "JobRole",
                "MonthlyIncome",
                "Attrition",
                RANK() OVER (
                    PARTITION BY "Department"
                    ORDER BY "MonthlyIncome" DESC
                ) AS income_rank
            FROM {ATTRITION_TABLE}
        ) ranked
        WHERE income_rank <= :limit_per_dept
        ORDER BY "Department", income_rank, "EmployeeNumber"
    """
    return _fetch_all(query, {"limit_per_dept": limit_per_dept})


# ==================================================================
# MINI PROJECT 2
# ==================================================================
def search_articles(
    source: Optional[str] = None,
    title: Optional[str] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    page: int = 1,
    per_page: int = 10,
) -> Dict:
    """Task 1: cari artikel dengan filter + pagination (LIMIT/OFFSET)."""
    where = "WHERE 1=1"
    params: Dict = {}

    if source:
        where += " AND source = :source"
        params["source"] = source
    if title:
        where += " AND title ILIKE :title"
        params["title"] = f"%{title}%"
    if date_from:
        where += " AND published_at >= :date_from"
        params["date_from"] = date_from
    if date_to:
        # date_to inklusif: ambil sampai akhir hari tsb
        where += " AND published_at < :date_to_excl"
        params["date_to_excl"] = date_to + timedelta(days=1)

    with engine.connect() as conn:
        total_items = conn.execute(
            text(f"SELECT COUNT(*) FROM {ARTICLES_TABLE} {where}"), params
        ).scalar()

        rows = conn.execute(
            text(f"""
                SELECT * FROM {ARTICLES_TABLE} {where}
                ORDER BY published_at DESC NULLS LAST, id
                LIMIT :limit OFFSET :offset
            """),
            {**params, "limit": per_page, "offset": (page - 1) * per_page},
        ).mappings().all()

    return {"data": [dict(r) for r in rows], "total_items": total_items}


def get_department_detail(dept_name: str) -> Optional[Dict]:
    """Task 3: statistik lengkap satu department. None jika tidak ditemukan."""
    stats_query = f"""
        SELECT
            "Department" AS department,
            COUNT(*) AS total_employees,
            COUNT(*) FILTER (WHERE "Attrition" = 'Yes') AS attrition_count,
            ROUND(
                COUNT(*) FILTER (WHERE "Attrition" = 'Yes')::numeric / COUNT(*), 4
            )::float AS attrition_rate,
            ROUND(AVG("MonthlyIncome")::numeric, 2)::float AS avg_income,
            MIN("MonthlyIncome") AS min_income,
            MAX("MonthlyIncome") AS max_income
        FROM {ATTRITION_TABLE}
        WHERE LOWER("Department") = LOWER(:dept)
        GROUP BY "Department"
    """
    top_query = f"""
        SELECT "EmployeeNumber", "JobRole", "MonthlyIncome"
        FROM (
            SELECT
                "EmployeeNumber", "JobRole", "MonthlyIncome",
                RANK() OVER (ORDER BY "MonthlyIncome" DESC) AS income_rank
            FROM {ATTRITION_TABLE}
            WHERE LOWER("Department") = LOWER(:dept)
        ) ranked
        ORDER BY income_rank, "EmployeeNumber"
        LIMIT 3
    """
    stats = _fetch_all(stats_query, {"dept": dept_name})
    if not stats:
        return None
    result = stats[0]
    result["top_earners"] = _fetch_all(top_query, {"dept": dept_name})
    return result


def get_risk_profile(limit: int = 20) -> List[Dict]:
    """Task 4: karyawan high-risk (OverTime Yes, <3 tahun, gaji < rata-rata dept)."""
    query = f"""
        WITH dept_avg AS (
            SELECT "Department", AVG("MonthlyIncome") AS avg_income
            FROM {ATTRITION_TABLE}
            GROUP BY "Department"
        )
        SELECT
            e."EmployeeNumber",
            e."Department",
            e."JobRole",
            e."YearsAtCompany",
            e."OverTime",
            e."MonthlyIncome",
            ROUND(d.avg_income::numeric, 2)::float AS dept_avg_income,
            e."Attrition"
        FROM {ATTRITION_TABLE} e
        JOIN dept_avg d ON e."Department" = d."Department"
        WHERE e."OverTime" = 'Yes'
          AND e."YearsAtCompany" < 3
          AND e."MonthlyIncome" < d.avg_income
        ORDER BY (d.avg_income - e."MonthlyIncome") DESC, e."EmployeeNumber"
        LIMIT :limit
    """
    return _fetch_all(query, {"limit": limit})