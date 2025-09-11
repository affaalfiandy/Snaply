import os
import json
import logging
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Any

from dotenv import load_dotenv
from langchain_openai import ChatOpenAI

# === NEW: SQLAlchemy imports ===
from sqlalchemy import (
    create_engine, MetaData, Table, Column, Integer, String, Text,
    DateTime, select, insert, update, delete, func, desc
)
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

import re

load_dotenv()
logger = logging.getLogger(__name__)


def _build_engine_from_env() -> Engine:
    """
    Build a SQLAlchemy engine from SCHEDULER_DATABASE_URL.
    Supports sqlite/mysql/tidb/postgres depending on URL.
    """
    url = os.getenv("SCHEDULER_DATABASE_URL")
    if not url:
        raise ValueError("SCHEDULER_DATABASE_URL is not set in environment.")

    # Special handling for SQLite to allow multi-thread usage if needed
    connect_args = {}
    if url.startswith("sqlite:"):
        connect_args = {"check_same_thread": False}

    engine = create_engine(url, pool_pre_ping=True, future=True, connect_args=connect_args)
    return engine


class SchedulingAgent:
    """Agent for scheduling and managing automated tasks"""

    def __init__(self):
        # === NEW: use SQLAlchemy engine instead of sqlite3 path ===
        self.engine: Engine = _build_engine_from_env()

        # Define table metadata (dialect-agnostic)
        self.metadata = MetaData()
        self.scheduled_tasks = Table(
            "scheduled_tasks",
            self.metadata,
            Column("id", Integer, primary_key=True, autoincrement=True),
            Column("task_name", String(255), nullable=False),
            Column("prompt", Text, nullable=False),
            Column("scheduled_time", DateTime, nullable=False),
            Column("created_at", DateTime, nullable=False),
            Column("status", String(32), nullable=False, default="pending"),
            Column("result", Text, nullable=True),
            Column("agent_type", String(32), nullable=False, default="SQL_AGENT"),
            Column("repeat_pattern", String(32), nullable=True),
            Column("last_run", DateTime, nullable=True),
            Column("next_run", DateTime, nullable=True),
        )

        self.llm = ChatOpenAI(
            model="gpt-4o-mini",
            temperature=0,
            openai_api_key=os.getenv("OPENAI_API_KEY"),
        )

        self._init_database()

    def _init_database(self):
        """Create table if not exists using SQLAlchemy metadata."""
        try:
            self.metadata.create_all(self.engine, tables=[self.scheduled_tasks])
        except SQLAlchemyError as e:
            logger.exception("Failed to initialize DB schema")
            raise

    def schedule_task(self, user_input: str) -> Dict[str, Any]:
        """Process user input and create a scheduled task"""
        try:
            parsed_task = self._parse_user_input(user_input)
            if not parsed_task:
                return {
                    "success": False,
                    "message": (
                        "Could not understand the scheduling request. "
                        "Please be more specific about what task you want to schedule and when."
                    ),
                }

            task_id = self._save_task_to_db(parsed_task)

            return {
                "success": True,
                "message": f"Task '{parsed_task['task_name']}' has been scheduled successfully!",
                "task_id": task_id,
                "task_details": parsed_task,
            }

        except Exception as e:
            logger.error(f"Error scheduling task: {e}")
            return {"success": False, "message": f"Error scheduling task: {str(e)}"}

    def _parse_user_input(self, user_input: str) -> Optional[Dict[str, Any]]:
        """Use LLM to parse user input into structured task data"""
        parsing_prompt = f"""
        You are a smart scheduling assistant. Parse the user's natural language input into a structured scheduled task.

        User Input: "{user_input}"

        Extract the following information and return as JSON:
        1. task_name: A clear, descriptive name for the task
        2. prompt: The actual query/command to be executed by the SQL or Report agent
        3. scheduled_time: When to run the task (ISO format: YYYY-MM-DD HH:MM:SS)
        4. agent_type: "SQL_AGENT" for data queries/charts, "REPORT_AGENT" for comprehensive reports
        5. repeat_pattern: null for one-time, or "daily", "weekly", "monthly" for recurring tasks

        Time parsing rules:
        - "tomorrow" = next day at 09:00
        - "next week" = next Monday at 09:00
        - "every day" = daily at 09:00
        - "every Monday" = weekly on Monday at 09:00
        - "monthly" = first day of next month at 09:00
        - Specific times: "at 2pm", "at 14:30", etc.
        - If no time specified, default to 09:00

        Current datetime: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}

        Examples:
        Input: "Schedule a sales report every Monday morning"
        Output: {{
            "task_name": "Weekly Sales Report",
            "prompt": "Generate comprehensive sales performance report with charts and key insights",
            "scheduled_time": "2024-08-26 09:00:00",
            "agent_type": "REPORT_AGENT",
            "repeat_pattern": "weekly"
        }}

        Input: "Show me tornado data tomorrow at 2pm"
        Output: {{
            "task_name": "Tornado Data Query",
            "prompt": "Show me recent tornado statistics and trends",
            "scheduled_time": "2024-08-19 14:00:00",
            "agent_type": "SQL_AGENT",
            "repeat_pattern": null
        }}

        Return ONLY valid JSON. If you cannot parse the input, return null.
        """

        try:
            response = self.llm.invoke(parsing_prompt)
            content = response.content.strip()

            if content.startswith("```json"):
                content = content[7:-3].strip()
            elif content.startswith("```"):
                content = content[3:-3].strip()

            parsed = json.loads(content)

            required = ["task_name", "prompt", "scheduled_time", "agent_type"]
            if not all(k in parsed for k in required):
                logger.error("Missing required fields in parsed task")
                return None

            # Validate datetime
            try:
                datetime.strptime(parsed["scheduled_time"], "%Y-%m-%d %H:%M:%S")
            except ValueError:
                logger.error("Invalid datetime format in parsed task")
                return None

            return parsed

        except json.JSONDecodeError as e:
            logger.error(f"Failed to parse JSON from LLM response: {e}")
            return None
        except Exception as e:
            logger.error(f"Error parsing user input: {e}")
            return None

    def _save_task_to_db(self, task_data: Dict[str, Any]) -> int:
        """Save parsed task to database using SQLAlchemy."""
        # Convert string to datetime
        scheduled_dt = datetime.strptime(task_data["scheduled_time"], "%Y-%m-%d %H:%M:%S")
        now_dt = datetime.now()

        values = {
            "task_name": task_data["task_name"],
            "prompt": task_data["prompt"],
            "scheduled_time": scheduled_dt,
            "created_at": now_dt,
            "status": "pending",
            "agent_type": task_data.get("agent_type", "SQL_AGENT"),
            "repeat_pattern": task_data.get("repeat_pattern"),
            "next_run": scheduled_dt,
        }

        stmt = insert(self.scheduled_tasks).values(**values)
        try:
            with self.engine.begin() as conn:
                result = conn.execute(stmt)
                # Works for most dialects; fallback if needed:
                new_id = result.inserted_primary_key[0] if result.inserted_primary_key else None
                if not new_id:
                    # Fallback: fetch last row id (dialect-specific)
                    q = select(func.max(self.scheduled_tasks.c.id))
                    new_id = conn.execute(q).scalar_one()
                return int(new_id)
        except SQLAlchemyError as e:
            logger.exception("DB insert failed")
            raise

    def list_scheduled_tasks(self, status: str = None) -> List[Dict[str, Any]]:
        """List all scheduled tasks, optionally filtered by status"""
        try:
            stmt = select(self.scheduled_tasks)
            if status:
                stmt = stmt.where(self.scheduled_tasks.c.status == status)
            stmt = stmt.order_by(desc(self.scheduled_tasks.c.scheduled_time))

            with self.engine.connect() as conn:
                rows = conn.execute(stmt).mappings().all()
                return [self._row_to_dict(r) for r in rows]
        except SQLAlchemyError:
            logger.exception("DB select failed")
            return []

    def get_pending_tasks(self) -> List[Dict[str, Any]]:
        """Get tasks that are ready to be executed"""
        now_dt = datetime.now()
        try:
            stmt = (
                select(self.scheduled_tasks)
                .where(
                    (self.scheduled_tasks.c.status == "pending")
                    & (self.scheduled_tasks.c.next_run <= now_dt)
                )
                .order_by(self.scheduled_tasks.c.next_run.asc())
            )
            with self.engine.connect() as conn:
                rows = conn.execute(stmt).mappings().all()
                return [self._row_to_dict(r) for r in rows]
        except SQLAlchemyError:
            logger.exception("DB select failed")
            return []

    def mark_task_completed(self, task_id: int, result: str = None):
        """Mark a task as completed and update next run if recurring"""
        try:
            with self.engine.begin() as conn:
                # Fetch task
                row = conn.execute(
                    select(self.scheduled_tasks).where(self.scheduled_tasks.c.id == task_id)
                ).mappings().first()
                if not row:
                    return

                # Update to completed
                conn.execute(
                    update(self.scheduled_tasks)
                    .where(self.scheduled_tasks.c.id == task_id)
                    .values(status="completed", result=result, last_run=datetime.now())
                )

                # Handle recurring
                pattern = row["repeat_pattern"]
                if pattern:
                    next_run_str = self._calculate_next_run(
                        self._dt_to_string(row["scheduled_time"]), pattern
                    )
                    if next_run_str:
                        next_dt = datetime.strptime(next_run_str, "%Y-%m-%d %H:%M:%S")
                        conn.execute(
                            update(self.scheduled_tasks)
                            .where(self.scheduled_tasks.c.id == task_id)
                            .values(status="pending", next_run=next_dt, result=None)
                        )
        except SQLAlchemyError:
            logger.exception("DB update failed")

    def _calculate_next_run(self, last_run: str, pattern: str) -> Optional[str]:
        """Calculate next run time for recurring tasks"""
        try:
            last_dt = datetime.strptime(last_run, "%Y-%m-%d %H:%M:%S")
            if pattern == "daily":
                next_dt = last_dt + timedelta(days=1)
            elif pattern == "weekly":
                next_dt = last_dt + timedelta(weeks=1)
            elif pattern == "monthly":
                # naive month increment (keeps day if possible)
                year = last_dt.year + (1 if last_dt.month == 12 else 0)
                month = 1 if last_dt.month == 12 else last_dt.month + 1
                # clamp day to 28 to avoid invalid dates
                day = min(last_dt.day, 28)
                next_dt = last_dt.replace(year=year, month=month, day=day)
            else:
                return None
            return next_dt.strftime("%Y-%m-%d %H:%M:%S")
        except Exception as e:
            logger.error(f"Error calculating next run: {e}")
            return None

    def delete_task(self, task_id: int) -> bool:
        """Delete a scheduled task"""
        try:
            with self.engine.begin() as conn:
                res = conn.execute(
                    delete(self.scheduled_tasks).where(self.scheduled_tasks.c.id == task_id)
                )
                return res.rowcount and res.rowcount > 0
        except SQLAlchemyError:
            logger.exception("DB delete failed")
            return False

    def get_task_by_id(self, task_id: int) -> Optional[Dict[str, Any]]:
        """Get a specific task by ID"""
        try:
            with self.engine.connect() as conn:
                row = conn.execute(
                    select(self.scheduled_tasks).where(self.scheduled_tasks.c.id == task_id)
                ).mappings().first()
                return self._row_to_dict(row) if row else None
        except SQLAlchemyError:
            logger.exception("DB select by id failed")
            return None

    def handle_user_message(self, user_input: str) -> Dict[str, Any]:
        """
        One-shot natural language handler: list / delete / schedule.
        Returns a dict {success, message, data?}
        """
        intent = self._parse_intent(user_input)
        action = intent.get("action")

        if action == "schedule":
            # Reuse flow jadwal yang sudah ada
            return self.schedule_task(intent.get("raw_text", user_input))

        if action == "list":
            # Filter: status: pending/completed/all, timeframe: today/tomorrow/this_week/upcoming
            status = intent.get("status")  # 'pending', 'completed', None
            timeframe = intent.get("timeframe")  # 'today', 'tomorrow', 'this_week', 'upcoming', None
            tasks = self._list_with_timeframe(status=status, timeframe=timeframe)
            return {
                "success": True,
                "message": f"Found {len(tasks)} task(s).",
                "data": tasks
            }

        if action == "delete":
            by_id = intent.get("task_id")
            by_name = intent.get("task_name")
            scope = intent.get("scope")  # 'all' (e.g., delete all completed)

            # 1) Delete by id (exact)
            if by_id:
                ok = self.delete_task(int(by_id))
                return {
                    "success": ok,
                    "message": f"Task #{by_id} deleted." if ok else f"Task #{by_id} not found."
                }

            # 2) Delete by name (best-effort match)
            if by_name:
                matched = self._find_tasks_by_name(by_name)
                if not matched:
                    return {"success": False, "message": f"No task matched name '{by_name}'."}
                if len(matched) > 1:
                    # Jangan ambil keputusan kalau ambigu
                    return {
                        "success": False,
                        "message": f"Multiple tasks matched '{by_name}'. Specify id.",
                        "data": matched
                    }
                ok = self.delete_task(matched[0]["id"])
                return {
                    "success": ok,
                    "message": f"Task '{matched[0]['task_name']}' (#{matched[0]['id']}) deleted."
                }

            # 3) Bulk delete by scope (e.g., all completed)
            if scope == "all" and intent.get("status") in {"completed", "pending"}:
                to_del = self.list_scheduled_tasks(status=intent["status"])
                count = 0
                for t in to_del:
                    if self.delete_task(t["id"]):
                        count += 1
                return {"success": True, "message": f"Deleted {count} {intent['status']} task(s)."}

            return {"success": False, "message": "Specify which task to delete (by id or name), or a scope (e.g., 'all completed')."}

        # Fallback / help
        return {
            "success": True,
            "message": "I can: (1) list tasks, (2) delete tasks, (3) schedule tasks. Examples:\n"
                       "- 'list pending tasks today'\n"
                       "- 'delete task #12'\n"
                       "- 'delete weekly sales report'\n"
                       "- 'schedule daily sales report at 9am'",
        }

    def _parse_intent(self, user_input: str) -> Dict[str, Any]:
        """
        Parse NL command into a small JSON intent.
        Output schema:
        {
          "action": "list" | "delete" | "schedule" | "help",
          "status": "pending" | "completed" | null,
          "timeframe": "today" | "tomorrow" | "this_week" | "upcoming" | null,
          "task_id": 12 | null,
          "task_name": "..." | null,
          "scope": "all" | null,
          "raw_text": original_input
        }
        """
        prompt = f"""
        You are an intent parser for a scheduling system.
        Classify the user's request into a JSON with keys:
        - action: one of ["list","delete","schedule","help"]
        - status: one of ["pending","completed", null]
        - timeframe: one of ["today","tomorrow","this_week","upcoming", null]
        - task_id: integer or null
        - task_name: string or null
        - scope: "all" or null (e.g., "delete all completed")
        - raw_text: echo the original input

        Rules:
        - If the message asks to create/schedule something, action="schedule".
        - If it asks to see/show/list tasks, action="list".
        - If it asks to delete/remove, action="delete".
        - Extract task_id if the text contains patterns like "#12" or "id 12".
        - For delete by name, fill task_name with the most likely name phrase.
        - If text says "all completed", set scope="all" and status="completed".
        - If time hints like "today/tomorrow/this week/upcoming", fill timeframe.
        - If unspecified listing filter, leave status/timeframe as null.

        User: "{user_input}"

        Return ONLY compact JSON.
        """
        try:
            resp = self.llm.invoke(prompt).content.strip()
            if resp.startswith("```json"):
                resp = resp[7:-3].strip()
            elif resp.startswith("```"):
                resp = resp[3:-3].strip()
            data = json.loads(resp)
        except Exception:
            # lightweight regex fallback for task_id
            import re
            task_id = None
            m = re.search(r"(?:#|id\\s*)(\\d+)", user_input, flags=re.I)
            if m:
                task_id = int(m.group(1))
            data = {
                "action": "help",
                "status": None,
                "timeframe": None,
                "task_id": task_id,
                "task_name": None,
                "scope": None,
                "raw_text": user_input,
            }
        data.setdefault("raw_text", user_input)
        return data

    def _list_with_timeframe(self, status: Optional[str], timeframe: Optional[str]) -> List[Dict[str, Any]]:
        """
        List with optional status + simple timeframe filters.
        """
        tasks = self.list_scheduled_tasks(status=status)
        if not timeframe:
            return tasks

        now = datetime.now()
        start, end = None, None

        if timeframe == "today":
            start = now.replace(hour=0, minute=0, second=0, microsecond=0)
            end = start + timedelta(days=1)
        elif timeframe == "tomorrow":
            start = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
            end = start + timedelta(days=1)
        elif timeframe == "this_week":
            # ISO week: Monday start
            monday = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
            start = monday
            end = monday + timedelta(days=7)
        elif timeframe == "upcoming":
            start = now
            end = None

        def in_range(t: Dict[str, Any]) -> bool:
            # check next_run first, else scheduled_time
            ts = t.get("next_run") or t.get("scheduled_time")
            if not ts:
                return False
            dt = datetime.strptime(ts, "%Y-%m-%d %H:%M:%S")
            if start and dt < start:
                return False
            if end and dt >= end:
                return False
            return True

        return [t for t in tasks if in_range(t)]

    def _find_tasks_by_name(self, name: str) -> List[Dict[str, Any]]:
        """
        Case-insensitive contains match on task_name.
        """
        all_tasks = self.list_scheduled_tasks()
        needle = name.strip().lower()
        return [t for t in all_tasks if needle in (t.get("task_name","").lower())]


    # ---------- helpers ----------
    @staticmethod
    def _dt_to_string(dt: Optional[datetime]) -> Optional[str]:
        if dt is None:
            return None
        if isinstance(dt, str):
            # sudah string, langsung balikin
            return dt
        return dt.strftime("%Y-%m-%d %H:%M:%S")


    def _row_to_dict(self, row_map) -> Dict[str, Any]:
        d = dict(row_map)
        # Normalize datetimes to string for consistent external shape
        for k in ["scheduled_time", "created_at", "last_run", "next_run"]:
            if isinstance(d.get(k), datetime):
                d[k] = self._dt_to_string(d[k])
        return d


# Example usage and testing
if __name__ == "__main__":
    agent = SchedulingAgent()

    queries = [
        "tampilkan semua task pending hari ini",
        "list task this week",
        "hapus task #1",
        "hapus weekly sales report",
        "hapus semua task completed",
        "schedule daily sales report at 9am",  # tetap bisa menjadwalkan
    ]
    for q in queries:
        out = agent.handle_user_message(q)
        print(q, "=>", json.dumps(out, indent=2, ensure_ascii=False))
