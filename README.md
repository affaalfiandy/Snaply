# Snaply: Boss is waiting, your report isn’t.  
With **Snaply**, raw data become ready-to-share insights in seconds. 🚀  
👉 Try it out here: [Snaply Demo](http://snaply.affaalfiandy.my.id/)

---

## 📌 Inspiration
Working with multiple databases is often time-consuming — analysts and engineers spend more time writing SQL than analyzing insights.  
We wanted to build a tool that turns **natural language into instant insights**: SQL queries, charts, reports, and even scheduled tasks.

---

## ⚡ What it does
- Connects to **multiple databases** (via TiDB and others) dynamically with just metadata.  
- Transforms **natural language requests into SQL queries** automatically.  
- Generates **interactive charts** from the results.  
- Compiles analysis into **polished PDF reports**.  
- Supports **scheduled reporting**: users can say “create a daily sales report at 9 AM” and Snaply will handle it.  
- Can **send reports via email** directly.

---

## 🛠 How we built it
- **Frontend/UI**: Streamlit for modern chatbot-like interface.  
- **Agents**:  
  - `SQL Agent` → handles query generation and execution.  
  - `Report Generator Agent` → creates detailed reports with charts + insights.  
  - `Scheduler Agent` → automates recurring tasks.  
- **LLM**: OpenAI GPT models for reasoning, query generation, and report drafting.  
- **Database**: TiDB (scalable distributed SQL database) + demo datasets (sales, weather, disaster).  
- **Other tools**: PDF generation libraries, email sender integration, Docker for deployment.

---

## 🚧 Challenges we ran into
- Handling different **schemas & column naming** across multiple databases.  
- Ensuring **reports include charts + insights**, not just raw numbers.  
- Dealing with **PDF chart rendering** inside container environments.  
- Making the **scheduler flexible** with natural language input.

---

## 🏆 Accomplishments we’re proud of
- Built a **multi-DB SQL agent** that adapts to any schema with just metadata.  
- Generated **end-to-end reports automatically** from a simple user request.  
- Added **scheduling + email delivery** to make the platform production-ready.  
- Created a **clean UI** where agents show their reasoning step-by-step.

---

## 📚 What we learned
- How to design modular **agent-based architectures**.  
- The importance of schema metadata for **reliable SQL generation**.  
- Best practices for integrating TiDB into AI workflows.  
- How scheduling + logging tasks improve **long-term usability**.

---

## 🔮 What’s next
- Add **anomaly detection agent** (e.g., automatically flag unusual sales drops).  
- Support **collaborative workspaces** where teams can share reports.  
- Improve charting with more interactive visualizations.  
- Expand to **RAG over documents + SQL** for hybrid insights.

---

## 🧰 Built with
- Python  
- Streamlit  
- LangChain (tools integration)  
- OpenAI GPT  
- TiDB  
- SQLAlchemy  
- ReportLab / Plotly / Kaleido  
- Docker  

---

## 📖 Full Documentation
[📄 Project Docs](https://www.notion.so/Project-Documentation-Multi-DB-SQL-Agent-Automated-Report-Generator-24f8d111ef4a8001b3cbe296b52fbba0)

---

## 🚀 How to Run Snaply

You can run Snaply in **two ways**:  
1. Clone & run locally  
2. Use the Docker image  

---

### 🔹 Option A: Run Locally

#### 1) Clone the repo
```bash
git clone https://github.com/affaalfiandy/snaply.git
cd snaply
```

#### 2) (Optional) Create a virtual environment
**Mac/Linux**
```bash
python3 -m venv .venv
source .venv/bin/activate
```
**Windows (PowerShell)**
```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
```

#### 3) Install dependencies
```bash
pip install -U pip
pip install -r requirements.txt
```

#### 4) Create a `.env` file
Prepare a `.env` file in the project root:

```dotenv
# --- DATABASE CONNECTIONS ---
SALES_DATABASE=postgresql+psycopg2://user:pass@host:5432/sales_db
CLIMATE_DATABASE=mysql+pymysql://user:pass@host:3306/climate_db
DISASTER_DATABASE=tidb+pymysql://user:pass@host:4000/disaster_db

# --- OPENAI / LLM ---
OPENAI_API_KEY=sk-xxxxxxxxxxxxxxxxxxxxxxxx

# --- Scheduler / Notifications ---
GAS_WEBAPP_URL=https://script.google.com/macros/s/xxx/exec
GAS_API_KEY=xxxxxxxxxxxxxxxx
SCHEDULER_DATABASE_URL=sqlite:///scheduler.db
```

#### 5) Prepare PEM file
Add your **PEM file** (database SSL certificate) in the project root.  
This is required for secure database connections.

#### 6) Run Snaply
```bash
streamlit run app.py
```

---

### 🔹 Option B: Run via Docker

#### 1) Pull the Docker image
```bash
docker pull affaalfiandy/snaply
```

#### 2) Run the container with `.env` and PEM file
```bash
docker run --env-file .env \
  -v $(pwd)/cert.pem:/app/cert.pem \
  -p 8501:8501 \
  affaalfiandy/snaply
```

---

## 🔑 Environment & PEM Files
- The `.env` and PEM files are available in the shared Google Drive folder.  
- If you haven’t received them, please request access by emailing:  
📩 **affaalfiandy@gmail.com**
