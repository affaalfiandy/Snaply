import streamlit as st
import json, time, re, logging
from typing import Dict, Any, Generator
from datetime import datetime
from streamlit.components.v1 import html as st_html
import atexit

from sql_agent import build_sql_agent_graph_dynamic, DBSpec, TableMeta
from main import db_specs, SmartRouter
import base64, os
import pandas as pd
from typing import Optional

# Import background services
from background_worker import (
    initialize_background_services, 
    cleanup_background_services,
    save_chat_message,
    load_chat_history,
    get_client_ip
)

# ---------- Basic setup ----------
st.set_page_config(page_title="Multi‑DB SQL Agent", page_icon="🤖", layout="wide")

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# ---------- Enhanced styles with streaming animation ----------
st.markdown("""
<style>
  .stApp { background:#f7f7f9; }
  .chat { max-height:70vh; overflow:auto; padding:0.75rem; }
  .bubble { padding:0.75rem 1rem; border-radius:14px; margin:8px 0; box-shadow:0 1px 2px rgba(0,0,0,.06); border:1px solid #eee; }
  .bubble.user { background:#2b6cb0; color:#fff; margin-left:25%; border:none; }
  .bubble.bot  { background:#fff; color:#1f2937; margin-right:25%; }
  .bubble.thinking { background:#f0f9ff; color:#0369a1; margin-right:25%; border:1px solid #bae6fd; }
  .viz-card { background:#fff; border:1px solid #eee; border-radius:14px; padding:.5rem; margin:8px 0; box-shadow:0 1px 2px rgba(0,0,0,.06); }
  .header { text-align:center; margin: .5rem 0 1rem; color:#111827; }
  .input-row { position:sticky; bottom:0; background:#f7f7f9; padding:.5rem .25rem .75rem; }
  .muted { color:#6b7280; font-size:12px; margin-top:2px; }
  
  /* Streaming animation */
  .thinking-dots {
    display: inline-flex;
    align-items: center;
    gap: 2px;
  }
  .thinking-dots span {
    height: 6px;
    width: 6px;
    background-color: #0369a1;
    border-radius: 50%;
    animation: pulse 1.4s ease-in-out infinite both;
  }
  .thinking-dots span:nth-child(1) { animation-delay: -0.32s; }
  .thinking-dots span:nth-child(2) { animation-delay: -0.16s; }
  .thinking-dots span:nth-child(3) { animation-delay: 0; }
  
  @keyframes pulse {
    0%, 80%, 100% { transform: scale(0); opacity: 0.5; }
    40% { transform: scale(1); opacity: 1; }
  }
  
  .step-indicator {
    background: #f0f9ff;
    border: 1px solid #bae6fd;
    border-radius: 8px;
    padding: 8px 12px;
    margin: 4px 0;
    color: #0369a1;
    font-size: 14px;
    display: flex;
    align-items: center;
    gap: 8px;
  }
  
  .step-icon {
    width: 16px;
    height: 16px;
    border-radius: 50%;
    background: #0369a1;
    display: flex;
    align-items: center;
    justify-content: center;
    color: white;
    font-size: 10px;
    font-weight: bold;
  }
  
  /* Background worker status */
  .status-bar {
    position: fixed;
    top: 0;
    right: 0;
    background: rgba(15, 23, 42, 0.9);
    color: white;
    padding: 4px 12px;
    font-size: 11px;
    z-index: 1000;
    border-radius: 0 0 0 8px;
    display: flex;
    align-items: center;
    gap: 6px;
  }
  
  .status-dot {
    width: 6px;
    height: 6px;
    border-radius: 50%;
  }
  
  .status-active { background: #22c55e; animation: pulse 2s infinite; }
  .status-inactive { background: #ef4444; }
  .status-warning { background: #f59e0b; }
  
  /* Chat history indicator */
  .history-loaded {
    background: #f0fdf4;
    border: 1px solid #bbf7d0;
    color: #15803d;
    padding: 6px 12px;
    border-radius: 6px;
    font-size: 12px;
    margin-bottom: 12px;
    text-align: center;
  }
</style>
""", unsafe_allow_html=True)

def generate_welcome_message() -> str:
    DOCUMENTATION_URL = "https://www.notion.so/Project-Documentation-Multi-DB-SQL-Agent-Automated-Report-Generator-24f8d111ef4a8001b3cbe296b52fbba0?source=copy_link"
    return f"""
    <style>
      .welc-wrap {{ font-family: ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, 'Helvetica Neue', Arial; }}
      .welc-box {{ background:#fff; border:1px solid #eee; border-radius:14px; padding:16px; box-shadow:0 1px 2px rgba(0,0,0,.06); }}
      .welc-list {{ display:grid; gap:6px; margin:.5rem 0 1rem; }}
      .welc-item {{ background:#f9fafb; border:1px solid #eee; border-radius:8px; padding:6px 10px; font-size:14px; }}
      .welc-db    {{ line-height:1.6; margin:.25rem 0 1rem; }}
      .welc-link  {{ display:inline-flex; align-items:center; gap:6px; text-decoration:none; border:1px solid #e5e7eb; 
                     padding:6px 10px; border-radius:8px; font-size:14px; }}
    </style>
    <div class="welc-wrap">
      <div class="welc-box">
        <b>👋 Welcome to Multi-DB SQL Agent!</b><br><br>

        <b>🚀 What I can do for you:</b>
        <div class="welc-list">
          <div class="welc-item">📊 Query and join data from multiple databases automatically</div>
          <div class="welc-item">📈 Create interactive visualizations (charts, graphs)</div>
          <div class="welc-item">📄 Analyze datasets using natural language</div>
          <div class="welc-item">💡 Provide insights based on your data</div>
          <div class="welc-item">⏰ Schedule automated reports and tasks</div>
        </div>

        <b>🗄️ Available Databases:</b>
        <div class="welc-db">
          <b>🌦️ Weather DB:</b> Historical weather observations and air quality data for environmental analysis and climate research.  
          Tables: <i>weather_data</i> (temperature, precipitation), <i>pollution_data</i> (ozone, CO, SO₂, NO₂ levels).<br><br>
          
          <b>🛒 Sales DB:</b> Retail sales transactions and Amazon product data for business intelligence and e-commerce analysis.  
          Tables: <i>usa_sales</i> (orders, customers, revenue), <i>amazon</i> (product pricing, ratings, reviews).<br><br>
          
          <b>🌪️ Disaster DB:</b> Historical US tornado events with damage assessments, casualties, and geographic paths for disaster research.  
          Table: <i>us_tornado</i> (date, location, EF scale, path, casualties).
        </div>

        <b>💬 Example questions you can ask:</b>
        <div class="welc-list">
          <!-- Data queries -->
          <div class="welc-item">"create chart for visualize data total sales per day in 2015"</div>
          <div class="welc-item">"Generate comprehensive sales performance report for April 2015 including charts and key insights"</div>
          <div class="welc-item">"create report for daily sales in april 2015 and send to (youremail@email.com)"</div>
          <!-- Scheduling -->
          <div class="welc-item">"schedule daily sales report at 9am"</div>
          <div class="welc-item">"list all my scheduled tasks"</div>
          <div class="welc-item">"delete task #5"</div>
        </div>

        <a href="{DOCUMENTATION_URL}" target="_blank" class="welc-link">📖 Full Documentation</a>
      </div>
    </div>
    """


# ---------- Background worker status ----------
def show_status_bar():
    """Show background worker status"""
    worker_status = st.session_state.get('worker_status', 'inactive')
    chat_status = st.session_state.get('chat_history_loaded', False)
    
    if worker_status == 'active':
        status_class = 'status-active'
        status_text = 'Background Worker: Active'
    elif worker_status == 'warning':
        status_class = 'status-warning' 
        status_text = 'Background Worker: Warning'
    else:
        status_class = 'status-inactive'
        status_text = 'Background Worker: Inactive'
    
    st.markdown(f"""
    <div class="status-bar">
        <div class="status-dot {status_class}"></div>
        <span>{status_text}</span>
        {' | Chat History: Loaded' if chat_status else ''}
    </div>
    """, unsafe_allow_html=True)


# ---------- Helpers ----------
def show_pdf_inline(pdf_path: str, height: int = 720):
    """Render PDF di dalam iframe + tombol download."""
    if not os.path.exists(pdf_path):
        st.error(f"PDF not found: {pdf_path}")
        return
    if os.path.getsize(pdf_path) == 0:
        st.error(f"PDF is empty (0 bytes): {pdf_path}")
        return

    with open(pdf_path, "rb") as f:
        pdf_bytes = f.read()
    b64 = base64.b64encode(pdf_bytes).decode("utf-8")

    st.markdown("### 📄 Report preview")
    st.components.v1.html(
        f"""
        <iframe
            src="data:application/pdf;base64,{b64}"
            width="100%" height="{height}" style="border:0;"
        ></iframe>
        """,
        height=height + 20,
    )

    st.download_button(
        "⬇️ Download PDF",
        data=pdf_bytes,
        file_name=os.path.basename(pdf_path),
        mime="application/pdf"
    )

def extract_viz_json_blob(s: str) -> dict | None:
    """Ambil JSON visualization dari pesan (support ```json ...``` dan plain)."""
    if isinstance(s, dict):
        return s
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", s, flags=re.S)
    blob = m.group(1) if m else s[s.find("{"):s.rfind("}")+1] if "{" in s and "}" in s else None
    if not blob:
        return None
    try:
        obj = json.loads(blob)
        if obj.get("type") == "visualization" and obj.get("html"):
            return obj
    except Exception:
        return None
    return None

def try_parse_json(s: str) -> Optional[dict]:
    if not isinstance(s, str):
        return None
    s = s.strip()
    if not (s.startswith("{") and s.endswith("}")):
        # coba ekstrak dari blok ```json ... ```
        m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", s, flags=re.S)
        if m:
            s = m.group(1)
        else:
            return None
    try:
        return json.loads(s)
    except Exception:
        return None

def render_scheduler_response(obj: dict):
    """
    Tampilkan blok khusus untuk balasan Scheduler:
    - Pesan status (success/message)
    - Tabel task kalau ada 'data' (list)
    - Detail task baru kalau ada 'task_details'
    """
    # Header bubble
    status_emoji = "✅" if obj.get("success") else "⚠️"
    msg = obj.get("message", "")
    st.markdown(f"<div class='bubble bot'><b>Scheduler</b><br>{status_emoji} {msg}</div>", unsafe_allow_html=True)

    # Tabel task (list)
    if isinstance(obj.get("data"), list) and obj["data"]:
        df = pd.DataFrame(obj["data"])

        # Urutkan kolom yang penting dulu
        order = [
            "id", "task_name", "agent_type", "status",
            "repeat_pattern", "scheduled_time", "next_run",
            "last_run", "created_at", "prompt"
        ]
        df = df[[c for c in order if c in df.columns]]

        # Opsi: format kolom waktu agar lebih rapi (string -> string sudah ok)
        st.markdown("#### 📋 Scheduled tasks")
        st.dataframe(df, use_container_width=True, hide_index=True)

    # Detail task baru (bukan list)
    if isinstance(obj.get("task_details"), dict):
        st.markdown("#### 🆕 Task details")
        td = obj["task_details"]
        nice = {
            "Task Name": td.get("task_name"),
            "Agent Type": td.get("agent_type"),
            "Repeat": td.get("repeat_pattern"),
            "Scheduled Time": td.get("scheduled_time"),
            "Prompt": td.get("prompt"),
        }
        st.table(pd.DataFrame(nice.items(), columns=["Field", "Value"]))


def render_message(msg: Dict[str, Any]):
    if msg["role"] == "user":
        st.markdown(f"<div class='bubble user'><b>You</b><br>{msg['content']}</div>", unsafe_allow_html=True)
    elif msg["role"] == "welcome":
        # Render complex HTML safely & fully
        st_html(msg["content"], height=420, scrolling=True)
        return
    elif msg["role"] == "thinking":
        # Render thinking/step message
        step_text = msg.get('content', 'Processing...')
        icon = msg.get('icon', '🤔')
        st.markdown(f"""
        <div class='step-indicator'>
            <div class='step-icon'>{icon}</div>
            <span>{step_text}</span>
            <div class='thinking-dots'>
                <span></span>
                <span></span>
                <span></span>
            </div>
        </div>
        """, unsafe_allow_html=True)
    else:
        viz = extract_viz_json_blob(msg["content"])
        if viz:
            st.markdown("<div class='viz-card'>", unsafe_allow_html=True)
            st.components.v1.html(viz["html"], height=520, scrolling=True)
            st.markdown("</div>", unsafe_allow_html=True)
            with st.expander("Details", expanded=False):
                st.code(json.dumps({k:v for k,v in viz.items() if k!="html"}, indent=2), language="json")
        else:
            content = msg["content"]

            # 🔎 Baru: deteksi apakah ini JSON balasan scheduler
            sched_obj = try_parse_json(content)
            if isinstance(sched_obj, dict) and (
                "success" in sched_obj and ("data" in sched_obj or "task_details" in sched_obj)
            ):
                # Render khusus scheduler (tabel, dll.)
                render_scheduler_response(sched_obj)
                return  # selesai, jangan render bubble biasa
            
            # 🔗 detect & remove markdown link ke PDF
            pdf_match = re.search(r"\(([^)]+\.pdf)\)", content)
            if pdf_match:
                pdf_path = pdf_match.group(1)
                # buang link dari konten bubble
                content = re.sub(r"\[.*?\]\([^)]+\.pdf\)", "", content).strip()
            else:
                pdf_path = None

            # render bubble agent tanpa link .pdf
            if content:
                st.markdown(f"<div class='bubble bot'><b>Agent</b><br>{content}</div>", unsafe_allow_html=True)

            # render pdf inline kalau ketemu
            if pdf_path and os.path.exists(pdf_path):
                show_pdf_inline(pdf_path, height=720)


# ---------- Enhanced streaming with detailed steps ----------
def simulate_agent_thinking(query: str, agent) -> Generator[Dict[str, Any], None, None]:
    """Simulate detailed agent thinking process with streaming updates"""
    
    # Step 1: Understanding query
    yield {
        "type": "step", 
        "content": "Memahami pertanyaan Anda...", 
        "icon": "🧠",
        "status": "thinking"
    }
    time.sleep(0.8)
    
    # Step 2: Analyzing databases
    yield {
        "type": "step", 
        "content": "Menganalisis database yang tersedia...", 
        "icon": "🗄️",
        "status": "analyzing"
    }
    time.sleep(0.6)
    
    # Step 3: Planning query
    yield {
        "type": "step", 
        "content": "Merencanakan strategi query...", 
        "icon": "📋",
        "status": "planning"
    }
    time.sleep(0.7)
    
    # Step 4: Executing
    yield {
        "type": "step", 
        "content": "Menjalankan query SQL...", 
        "icon": "⚡",
        "status": "executing"
    }
    time.sleep(1.0)
    
    try:
        # Step 5: Processing results
        yield {
            "type": "step", 
            "content": "Memproses hasil data...", 
            "icon": "📊",
            "status": "processing"
        }
        time.sleep(0.5)
        
        # Actual agent execution
        result = agent.route_query(query)
        
        # Step 6: Generating response
        yield {
            "type": "step", 
            "content": "Menyiapkan respons...", 
            "icon": "✨",
            "status": "finalizing"
        }
        time.sleep(0.3)
        
        yield {"type": "result", "content": result, "status": "complete"}
        
    except Exception as e:
        yield {
            "type": "step", 
            "content": f"Terjadi error: {str(e)}", 
            "icon": "❌",
            "status": "error"
        }
        time.sleep(0.3)
        yield {"type": "result", "content": f"❌ Error: {e}", "status": "error"}

# ---------- Build agent ----------
def initialize_agent():
    try:
        router = SmartRouter()
        return router
    except Exception as e:
        st.error(f"Init error: {e}")
        return None

def initialize_background_services_cached():
    """Initialize background services with caching"""
    if 'background_services' not in st.session_state:
        try:
            chat_manager, worker = initialize_background_services(st.session_state.agent)
            st.session_state.background_services = {
                'chat_manager': chat_manager,
                'worker': worker
            }
            st.session_state.worker_status = 'active' if worker else 'inactive'
            logger.info("Background services initialized successfully")
        except Exception as e:
            logger.error(f"Failed to initialize background services: {e}")
            st.session_state.background_services = {'chat_manager': None, 'worker': None}
            st.session_state.worker_status = 'warning'
    
    return (
        st.session_state.background_services.get('chat_manager'),
        st.session_state.background_services.get('worker')
    )

def load_chat_history_cached():
    """Load chat history for current IP with caching"""
    chat_manager, _ = initialize_background_services_cached()
    
    if not chat_manager:
        return []
    
    client_ip = get_client_ip(None)  # Will return localhost for development
    
    # Only load once per session
    if 'chat_history_loaded' not in st.session_state:
        try:
            history = load_chat_history(chat_manager, client_ip)
            # Convert to streamlit message format
            converted_messages = []
            
            for msg in history:
                # Skip system messages and welcome if reloading
                if msg['role'] in ['welcome']:
                    continue
                    
                converted_msg = {
                    "role": msg['role'],
                    "content": msg['content']
                }
                
                # Add metadata if available
                if 'metadata' in msg:
                    converted_msg.update(msg['metadata'])
                
                converted_messages.append(converted_msg)
            
            st.session_state.loaded_history = converted_messages
            st.session_state.chat_history_loaded = True
            
            if converted_messages:
                logger.info(f"Loaded {len(converted_messages)} messages from chat history")
            
        except Exception as e:
            logger.error(f"Failed to load chat history: {e}")
            st.session_state.loaded_history = []
            st.session_state.chat_history_loaded = False
    
    return st.session_state.get('loaded_history', [])

def save_message_to_history(role: str, content: str, message_type: str = "text"):
    """Save message to chat history"""
    chat_manager, _ = initialize_background_services_cached()
    
    if chat_manager:
        try:
            client_ip = get_client_ip(None)
            save_chat_message(chat_manager, client_ip, role, content, message_type)
        except Exception as e:
            logger.error(f"Failed to save message to history: {e}")

# ---------- App ----------
st.markdown("<h2 class='header'>🤖 Multi‑DB SQL Agent</h2>", unsafe_allow_html=True)

# Show status bar
show_status_bar()

# Initialize agent
if "agent" not in st.session_state:
    with st.spinner("Initializing agent..."):
        st.session_state.agent = initialize_agent()

# Initialize background services
chat_manager, worker = initialize_background_services_cached()

# Initialize messages with history
if "messages" not in st.session_state:
    st.session_state.messages = []
    
    # Add welcome message first
    welcome_msg = {
        "role": "welcome", 
        "content": generate_welcome_message()
    }
    st.session_state.messages.append(welcome_msg)
    
    # Load chat history after welcome message
    loaded_messages = load_chat_history_cached()
    
    if loaded_messages:
        # Show history loaded indicator
        st.markdown(f"<div class='history-loaded'>📚 Loaded {len(loaded_messages)} messages from previous sessions</div>", unsafe_allow_html=True)
        st.session_state.messages.extend(loaded_messages)

if "is_thinking" not in st.session_state:
    st.session_state.is_thinking = False

# Chat history
chat_container = st.container()
with chat_container:
    st.markdown("<div class='chat'>", unsafe_allow_html=True)
    for m in st.session_state.messages:
        render_message(m)
    st.markdown("</div>", unsafe_allow_html=True)

# Input row
with st.container():
    st.markdown("<div class='input-row'>", unsafe_allow_html=True)
    c1, c2 = st.columns([8,1])
    with c1:
        prompt = st.text_input(
            "Type a message", 
            key="chat_input", 
            label_visibility="collapsed",
            placeholder="Tanyakan data weather/sales/disaster atau jadwalkan task...",
            disabled=st.session_state.is_thinking
        )
    with c2:
        send = st.button("Send", use_container_width=True, disabled=st.session_state.is_thinking)
    st.markdown("</div>", unsafe_allow_html=True)

# Actions with streaming
if send and prompt and not st.session_state.is_thinking:
    # Add user message
    user_msg = {"role": "user", "content": prompt}
    st.session_state.messages.append(user_msg)
    
    # Save to chat history
    save_message_to_history("user", prompt, "text")
    
    st.session_state.is_thinking = True
    
    # Create placeholder for streaming updates
    thinking_placeholder = st.empty()
    
    try:
        current_step = None
        for step in simulate_agent_thinking(prompt, st.session_state.agent):
            if step["type"] == "step":
                # Update current thinking step
                current_step = {"role": "thinking", "content": step["content"], "icon": step["icon"]}
                
                # Show current step in placeholder
                with thinking_placeholder.container():
                    render_message(current_step)
                
            elif step["type"] == "result":
                # Clear thinking placeholder
                thinking_placeholder.empty()
                
                # Add final result
                assistant_msg = {"role": "assistant", "content": step["content"]}
                st.session_state.messages.append(assistant_msg)
                
                # Save to chat history
                message_type = "visualization" if extract_viz_json_blob(step["content"]) else "text"
                save_message_to_history("assistant", step["content"], message_type)
                
                st.session_state.is_thinking = False
                break
                
    except Exception as e:
        thinking_placeholder.empty()
        error_msg = {"role": "assistant", "content": f"❌ {e}"}
        st.session_state.messages.append(error_msg)
        
        # Save error to history
        save_message_to_history("assistant", f"❌ {e}", "error")
        
        st.session_state.is_thinking = False
    
    # Rerun to show updated messages
    st.rerun()

# Show status indicator
if st.session_state.is_thinking:
    st.markdown("""
    <div style='position: fixed; bottom: 80px; right: 20px; background: #0369a1; color: white; 
                padding: 8px 16px; border-radius: 20px; font-size: 12px; z-index: 1000;'>
        Agent sedang berpikir...
    </div>
    """, unsafe_allow_html=True)

# Cleanup on app termination
def cleanup_on_exit():
    """Cleanup function to run on app exit"""
    if 'background_services' in st.session_state:
        worker = st.session_state.background_services.get('worker')
        cleanup_background_services(worker)

# Register cleanup function
atexit.register(cleanup_on_exit)

# Optional: Add sidebar with background task info
with st.sidebar:
    st.markdown("### 🔧 System Status")
    
    if st.button("🔄 Refresh Status", help="Refresh background worker status"):
        # Force refresh background services
        if 'background_services' in st.session_state:
            del st.session_state.background_services
        st.rerun()
    
    # Show worker status
    worker_status = st.session_state.get('worker_status', 'inactive')
    if worker_status == 'active':
        st.success("Background Worker: Active ✅")
    elif worker_status == 'warning':
        st.warning("Background Worker: Warning ⚠️")
    else:
        st.error("Background Worker: Inactive ❌")
    
    # Show chat history status
    chat_loaded = st.session_state.get('chat_history_loaded', False)
    if chat_loaded:
        history_count = len(st.session_state.get('loaded_history', []))
        st.info(f"Chat History: {history_count} messages loaded 📚")
    else:
        st.info("Chat History: No previous messages 📝")
    
    # Quick actions
    st.markdown("### ⚡ Quick Actions")
    
    if st.button("🧹 Clear Chat History", help="Clear current chat session"):
        if st.button("⚠️ Confirm Clear", help="This will clear your current chat"):
            st.session_state.messages = []
            if 'loaded_history' in st.session_state:
                del st.session_state.loaded_history
            if 'chat_history_loaded' in st.session_state:
                del st.session_state.chat_history_loaded
            st.success("Chat history cleared!")
            st.rerun()