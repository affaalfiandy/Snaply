import os
import pandas as pd
from sqlalchemy import create_engine, text, MetaData
from sqlalchemy.dialects.mysql import insert as mysql_insert
from dotenv import load_dotenv

# === 1) Load koneksi DB ===
load_dotenv()
DB_URL = os.getenv("CLIMATE_DATABASE")
if not DB_URL:
    raise RuntimeError("CLIMATE_DATABASE tidak ditemukan di .env")

engine = create_engine(DB_URL)

# === 2) Baca CSV ===
CSV_PATH = "KCLT.csv"
df = pd.read_csv(CSV_PATH)

# === 3) Drop NaN ===
before = len(df)
df = df.dropna(how="any")
after = len(df)
print(f"Dropped {before - after} rows yang punya NaN; sisa {after} baris.")

# === 4) Buat tabel jika belum ada ===
dtype_map = {}
for col, dtype in df.dtypes.items():
    if pd.api.types.is_integer_dtype(dtype):
        dtype_map[col] = "BIGINT"
    elif pd.api.types.is_float_dtype(dtype):
        dtype_map[col] = "DOUBLE"
    elif pd.api.types.is_datetime64_any_dtype(dtype):
        dtype_map[col] = "DATETIME"
    else:
        dtype_map[col] = "TEXT"

TABLE_NAME = "weather_data"
cols_sql = ",\n  ".join([f"`{col}` {dtype_map[col]}" for col in df.columns])

create_sql = f"""
CREATE TABLE IF NOT EXISTS `{TABLE_NAME}` (
  {cols_sql}
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
"""

with engine.begin() as conn:
    conn.execute(text(create_sql))
    print(f"Tabel `{TABLE_NAME}` siap.")

# === 5) Insert data ===
with engine.begin() as conn:
    md = MetaData()
    md.reflect(bind=conn, only=[TABLE_NAME])
    table = md.tables[TABLE_NAME]

    stmt = mysql_insert(table).prefix_with("IGNORE")
    records = df.to_dict(orient="records")

    chunk = 2000
    for i in range(0, len(records), chunk):
        conn.execute(stmt, records[i:i+chunk])

print(f"Selesai insert {len(df)} baris ke `{TABLE_NAME}`.")
