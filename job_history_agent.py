# job_history_agent.py
import os, json, logging
from typing import List, Dict, Any, Optional
from sqlalchemy import create_engine, text
from datetime import datetime
from openai import OpenAI  # pip install openai
logger = logging.getLogger(__name__)

EMBED_MODEL = os.getenv("JOB_EMBED_MODEL", "text-embedding-3-small")  # 1536 dims
TIDB_DSN = os.getenv("SCHEDULER_DATABASE_URL")

class JobHistoryAgent:
    def __init__(self):
        if not TIDB_DSN:
            raise RuntimeError("TIDB_DSN is not set")
        self.engine = create_engine(TIDB_DSN, pool_pre_ping=True)
        self.client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
        self._ensure_schema()

    def _ensure_schema(self):
        ddl = """
        CREATE TABLE IF NOT EXISTS job_runs (
          id BIGINT PRIMARY KEY AUTO_INCREMENT,
          task_id BIGINT,
          task_name VARCHAR(255),
          agent_type VARCHAR(32),
          status VARCHAR(16),
          started_at DATETIME,
          finished_at DATETIME,
          duration_s DOUBLE,
          result_summary TEXT,
          error_text TEXT,
          log_text MEDIUMTEXT,
          embedding VECTOR(1536),
          meta JSON
        );
        CREATE INDEX IF NOT EXISTS idx_task_time ON job_runs(task_id, started_at);
        CREATE INDEX IF NOT EXISTS idx_status ON job_runs(status);
        """
        with self.engine.begin() as conn:
            for stmt in [s.strip() for s in ddl.split(";") if s.strip()]:
                conn.exec_driver_sql(stmt)

    def _embed(self, text_input: str) -> List[float]:
        resp = self.client.embeddings.create(model=EMBED_MODEL, input=text_input)
        return resp.data[0].embedding

    def log_job_run(
        self,
        task_id: Optional[int],
        task_name: str,
        agent_type: str,
        status: str,
        started_at: datetime,
        finished_at: datetime,
        result_summary: str,
        error_text: Optional[str],
        log_text: str,
        meta: Optional[Dict[str, Any]] = None,
    ) -> int:
        # Build text to embed: ringkas yang penting + sebagian log
        head = f"task:{task_name} agent:{agent_type} status:{status} result:{result_summary or ''} error:{error_text or ''}"
        preview = log_text[:4000]  # jangan terlalu panjang
        emb_text = f"{head}\n\nLOG:\n{preview}"
        emb = self._embed(emb_text)
        emb_json = json.dumps(emb)  # TiDB menerima string '[..]'

        duration_s = (finished_at - started_at).total_seconds()
        ins = text("""
            INSERT INTO job_runs
              (task_id, task_name, agent_type, status, started_at, finished_at, duration_s,
               result_summary, error_text, log_text, embedding, meta)
            VALUES
              (:task_id, :task_name, :agent_type, :status, :started_at, :finished_at, :duration_s,
               :result_summary, :error_text, :log_text, :embedding, :meta)
        """)
        with self.engine.begin() as conn:
            res = conn.execute(ins, {
                "task_id": task_id,
                "task_name": task_name,
                "agent_type": agent_type,
                "status": status,
                "started_at": started_at,
                "finished_at": finished_at,
                "duration_s": duration_s,
                "result_summary": result_summary,
                "error_text": error_text,
                "log_text": log_text,
                "embedding": emb_json,
                "meta": json.dumps(meta) if meta else None,
            })
            return res.lastrowid or 0

    def search(self, question: str, k: int = 5,
               status: Optional[str] = None,
               since: Optional[datetime] = None,
               until: Optional[datetime] = None) -> List[Dict[str, Any]]:
        q_emb = json.dumps(self._embed(question))
        where = []
        params = {"q": q_emb, "k": k}
        if status:
            where.append("status = :status")
            params["status"] = status
        if since:
            where.append("started_at >= :since"); params["since"] = since
        if until:
            where.append("started_at < :until"); params["until"] = until
        wh = f"WHERE {' AND '.join(where)}" if where else ""
        sql = text(f"""
            SELECT id, task_id, task_name, agent_type, status,
                   started_at, finished_at, duration_s,
                   result_summary, error_text,
                   vec_cosine_distance(embedding, :q) AS distance
            FROM job_runs
            {wh}
            ORDER BY distance
            LIMIT :k
        """)
        with self.engine.connect() as conn:
            rows = conn.execute(sql, params).mappings().all()
            return [dict(r) for r in rows]
