import threading
import time
import logging
import json
from datetime import datetime
from typing import Dict, List, Optional, Any
import hashlib
from contextlib import contextmanager

from sqlalchemy import (
    create_engine, MetaData, Table, Column, Integer, String, Text,
    DateTime, select, insert, update, desc, Boolean
)
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
import os
from dotenv import load_dotenv
from job_history_agent import JobHistoryAgent

load_dotenv()
logger = logging.getLogger(__name__)


class ChatHistoryManager:
    """Manages chat history by IP address"""
    
    def __init__(self, engine: Engine):
        self.engine = engine
        self.metadata = MetaData()
        
        # Chat sessions table
        self.chat_sessions = Table(
            "chat_sessions",
            self.metadata,
            Column("id", Integer, primary_key=True, autoincrement=True),
            Column("session_id", String(64), nullable=False, unique=True),
            Column("ip_address", String(45), nullable=False),  # IPv6 compatible
            Column("created_at", DateTime, nullable=False),
            Column("last_active", DateTime, nullable=False),
            Column("is_active", Boolean, default=True)
        )
        
        # Chat messages table
        self.chat_messages = Table(
            "chat_messages",
            self.metadata,
            Column("id", Integer, primary_key=True, autoincrement=True),
            Column("session_id", String(64), nullable=False),
            Column("role", String(32), nullable=False),  # user, assistant, thinking, welcome
            Column("content", Text, nullable=False),
            Column("timestamp", DateTime, nullable=False),
            Column("message_type", String(32), default="text"),  # text, visualization, pdf
            Column("metadata", Text, nullable=True)  # JSON string for additional data
        )
        
        self._init_tables()
    
    def _init_tables(self):
        """Create tables if they don't exist"""
        try:
            self.metadata.create_all(self.engine, tables=[self.chat_sessions, self.chat_messages])
            logger.info("Chat history tables initialized")
        except SQLAlchemyError as e:
            logger.error(f"Failed to initialize chat history tables: {e}")
    
    def get_session_id(self, ip_address: str) -> str:
        """Get or create session ID for IP address"""
        # Create session ID from IP + date (new session per day)
        today = datetime.now().strftime("%Y-%m-%d")
        session_data = f"{ip_address}:{today}"
        session_id = hashlib.sha256(session_data.encode()).hexdigest()[:32]
        
        try:
            with self.engine.begin() as conn:
                # Check if session exists
                existing = conn.execute(
                    select(self.chat_sessions).where(
                        self.chat_sessions.c.session_id == session_id
                    )
                ).first()
                
                if not existing:
                    # Create new session
                    conn.execute(
                        insert(self.chat_sessions).values(
                            session_id=session_id,
                            ip_address=ip_address,
                            created_at=datetime.now(),
                            last_active=datetime.now(),
                            is_active=True
                        )
                    )
                    logger.info(f"Created new chat session for IP: {ip_address}")
                else:
                    # Update last active
                    conn.execute(
                        update(self.chat_sessions)
                        .where(self.chat_sessions.c.session_id == session_id)
                        .values(last_active=datetime.now())
                    )
                
                return session_id
                
        except SQLAlchemyError as e:
            logger.error(f"Error managing session: {e}")
            return session_id  # Return generated ID even if DB fails
    
    def save_message(self, session_id: str, role: str, content: str, 
                    message_type: str = "text", metadata: dict = None):
        """Save a message to chat history"""
        try:
            with self.engine.begin() as conn:
                conn.execute(
                    insert(self.chat_messages).values(
                        session_id=session_id,
                        role=role,
                        content=content,
                        timestamp=datetime.now(),
                        message_type=message_type,
                        metadata=json.dumps(metadata) if metadata else None
                    )
                )
        except SQLAlchemyError as e:
            logger.error(f"Error saving message: {e}")
    
    def get_chat_history(self, session_id: str, limit: int = 50) -> List[Dict[str, Any]]:
        """Get chat history for a session"""
        try:
            with self.engine.connect() as conn:
                stmt = (
                    select(self.chat_messages)
                    .where(self.chat_messages.c.session_id == session_id)
                    .order_by(self.chat_messages.c.timestamp.asc())
                    .limit(limit)
                )
                
                rows = conn.execute(stmt).mappings().all()
                messages = []
                
                for row in rows:
                    msg = {
                        "role": row["role"],
                        "content": row["content"],
                        "timestamp": row["timestamp"].isoformat() if row["timestamp"] else None,
                        "message_type": row["message_type"]
                    }
                    
                    if row["metadata"]:
                        try:
                            msg["metadata"] = json.loads(row["metadata"])
                        except json.JSONDecodeError:
                            pass
                    
                    messages.append(msg)
                
                return messages
                
        except SQLAlchemyError as e:
            logger.error(f"Error getting chat history: {e}")
            return []
    
    def clear_old_sessions(self, days_old: int = 7):
        """Clean up old inactive sessions"""
        cutoff = datetime.now() - timedelta(days=days_old)
        try:
            with self.engine.begin() as conn:
                # Get old session IDs
                old_sessions = conn.execute(
                    select(self.chat_sessions.c.session_id)
                    .where(self.chat_sessions.c.last_active < cutoff)
                ).scalars().all()
                
                if old_sessions:
                    # Delete messages first
                    conn.execute(
                        delete(self.chat_messages)
                        .where(self.chat_messages.c.session_id.in_(old_sessions))
                    )
                    
                    # Delete sessions
                    conn.execute(
                        delete(self.chat_sessions)
                        .where(self.chat_sessions.c.last_active < cutoff)
                    )
                    
                    logger.info(f"Cleaned up {len(old_sessions)} old chat sessions")
                    
        except SQLAlchemyError as e:
            logger.error(f"Error cleaning old sessions: {e}")


class BackgroundTaskWorker:
    """Background worker for executing scheduled tasks"""
    
    def __init__(self, scheduler_agent, smart_router):
        self.scheduler_agent = scheduler_agent
        self.smart_router = smart_router
        self.is_running = False
        self.worker_thread = None
        self.check_interval = 30
        self.history_agent = JobHistoryAgent()  # <— NEW: koneksi ke TiDB

    @contextmanager
    def _capture_logs(self, level=logging.INFO):
        logger = logging.getLogger()
        buffer: list[str] = []
        class ListHandler(logging.Handler):
            def emit(self, record):
                try:
                    msg = self.format(record)
                except Exception:
                    msg = record.getMessage()
                buffer.append(msg)
        h = ListHandler(level=level)
        fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        h.setFormatter(fmt)
        logger.addHandler(h)
        try:
            yield buffer
        finally:
            logger.removeHandler(h)
    
    def start(self):
        """Start the background worker"""
        if self.is_running:
            logger.warning("Background worker is already running")
            return
        
        self.is_running = True
        self.worker_thread = threading.Thread(target=self._worker_loop, daemon=True)
        self.worker_thread.start()
        logger.info("Background task worker started")
    
    def stop(self):
        """Stop the background worker"""
        self.is_running = False
        if self.worker_thread:
            self.worker_thread.join(timeout=5)
        logger.info("Background task worker stopped")
    
    def _worker_loop(self):
        """Main worker loop"""
        logger.info("Background worker loop started")
        
        while self.is_running:
            try:
                self._process_pending_tasks()
                time.sleep(self.check_interval)
            except Exception as e:
                logger.error(f"Error in worker loop: {e}")
                time.sleep(self.check_interval)  # Continue even on error
    
    def _process_pending_tasks(self):
        """Check for and execute pending tasks"""
        try:
            pending_tasks = self.scheduler_agent.get_pending_tasks()
            
            if not pending_tasks:
                return
            
            logger.info(f"Found {len(pending_tasks)} pending task(s) to execute")
            
            for task in pending_tasks:
                try:
                    self._execute_task(task)
                except Exception as e:
                    logger.error(f"Error executing task {task['id']}: {e}")
                    # Mark task as failed
                    self.scheduler_agent.mark_task_completed(
                        task['id'], 
                        result=f"ERROR: {str(e)}"
                    )
                    
        except Exception as e:
            logger.error(f"Error getting pending tasks: {e}")
    
    def _execute_task(self, task: Dict[str, Any]):
        task_id = task['id']
        task_name = task['task_name']
        prompt = task['prompt']
        agent_type = task.get('agent_type', 'SQL_AGENT')

        logging.info(f"Executing task {task_id}: {task_name}")
        started = datetime.now()
        status = "success"
        result_summary = ""
        error_text = None

        with self._capture_logs() as logs:
            try:
                if agent_type == 'REPORT_AGENT':
                    result = self.smart_router.report_agent.generate_report(prompt)
                elif agent_type == 'SQL_AGENT':
                    result = self.smart_router.sql_agent.query(prompt)
                else:
                    result = self.smart_router.route_query(prompt)

                result_summary = f"OK at {datetime.now():%Y-%m-%d %H:%M:%S}"
                self.scheduler_agent.mark_task_completed(task_id, result=result_summary)
                logging.info(f"Task {task_id} completed successfully")

            except Exception as e:
                status = "failed"
                error_text = str(e)
                result_summary = f"Task failed: {error_text}"
                self.scheduler_agent.mark_task_completed(task_id, result=result_summary)
                logging.error(f"Task {task_id} failed: {e}")

        finished = datetime.now()
        log_text = "\n".join(logs)

        # Simpan ke TiDB Vector
        try:
            self.history_agent.log_job_run(
                task_id=task_id,
                task_name=task_name,
                agent_type=agent_type,
                status=status,
                started_at=started,
                finished_at=finished,
                result_summary=result_summary,
                error_text=error_text,
                log_text=log_text,
                meta={"prompt": prompt},
            )
        except Exception as e:
            logging.error(f"Failed to save job run to TiDB: {e}")


# Enhanced app.py integration functions
def get_client_ip(request) -> str:
    """Get client IP address from Streamlit request"""
    # Try different headers in order of preference
    headers_to_check = [
        'X-Forwarded-For',
        'X-Real-IP', 
        'CF-Connecting-IP',  # Cloudflare
        'X-Forwarded',
        'Forwarded-For',
        'Forwarded'
    ]
    
    # In Streamlit, we can access request info through session state
    # This is a simplified approach - in production you'd use proper request handling
    try:
        import streamlit as st
        
        # Try to get from session state if available
        if hasattr(st.session_state, 'client_ip'):
            return st.session_state.client_ip
        
        # For development, return localhost
        return "127.0.0.1"
        
    except:
        return "127.0.0.1"


def initialize_background_services(smart_router):
    """Initialize background services"""
    try:
        # Get database engine (reuse from scheduler agent)
        engine = smart_router.scheduler_agent.engine
        
        # Initialize chat history manager
        chat_manager = ChatHistoryManager(engine)
        
        # Initialize and start background worker
        worker = BackgroundTaskWorker(
            smart_router.scheduler_agent,
            smart_router
        )
        worker.start()
        
        return chat_manager, worker
        
    except Exception as e:
        logger.error(f"Failed to initialize background services: {e}")
        return None, None


# Usage example for app.py integration
def save_chat_message(chat_manager, ip_address: str, role: str, content: str, 
                     message_type: str = "text", metadata: dict = None):
    """Helper function to save chat messages"""
    if chat_manager:
        session_id = chat_manager.get_session_id(ip_address)
        chat_manager.save_message(session_id, role, content, message_type, metadata)


def load_chat_history(chat_manager, ip_address: str) -> List[Dict[str, Any]]:
    """Helper function to load chat history"""
    if not chat_manager:
        return []
    
    session_id = chat_manager.get_session_id(ip_address)
    return chat_manager.get_chat_history(session_id)


# Cleanup function for graceful shutdown
def cleanup_background_services(worker):
    """Cleanup background services on app shutdown"""
    if worker:
        worker.stop()
        logger.info("Background services cleaned up")


if __name__ == "__main__":
    # Test the background worker
    from main import SmartRouter
    
    router = SmartRouter()
    chat_manager, worker = initialize_background_services(router)
    
    try:
        # Test chat history
        test_ip = "192.168.1.100"
        save_chat_message(chat_manager, test_ip, "user", "Hello, this is a test message")
        save_chat_message(chat_manager, test_ip, "assistant", "Hello! How can I help you today?")
        
        history = load_chat_history(chat_manager, test_ip)
        print("Chat History:", json.dumps(history, indent=2, default=str))
        
        # Test scheduling
        schedule_result = router.scheduler_agent.schedule_task(
            "Generate daily sales report tomorrow at 9am"
        )
        print("Schedule Result:", json.dumps(schedule_result, indent=2))
        
        # Let worker run for a bit
        print("Background worker running... Press Ctrl+C to stop")
        time.sleep(60)
        
    except KeyboardInterrupt:
        print("\nStopping...")
    finally:
        cleanup_background_services(worker)