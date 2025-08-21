# Snaply: Multi-DB SQL Agent Platform 🚀
You can try it out here [Link](http://snaply.affaalfiandy.my.id/)
## Inspiration
Working with multiple databases is often time-consuming — analysts and engineers spend more time writing SQL than analyzing insights.  
We wanted to build a tool that turns **natural language into instant insights**: SQL queries, charts, reports, and even scheduled tasks.

## What it does
- Connects to **multiple databases** (via TiDB and others) dynamically with just metadata.  
- Transforms **natural language requests into SQL queries** automatically.  
- Generates **interactive charts** from the results.  
- Compiles analysis into **polished PDF reports**.  
- Supports **scheduled reporting**: users can say “create a daily sales report at 9 AM” and Snaply will handle it.  
- Can **send reports via email** directly.

## How we built it
- **Frontend/UI**: Streamlit for modern chatbot-like interface.  
- **Agents**: 
  - `SQL Agent` → handles query generation and execution.  
  - `Report Generator Agent` → creates detailed reports with charts + insights.  
  - `Scheduler Agent` → automates recurring tasks.  
- **LLM**: OpenAI GPT models for reasoning, query generation, and report drafting.  
- **Database**: TiDB (scalable distributed SQL database) + demo datasets (sales, weather, disaster).  
- **Other tools**: PDF generation libraries, email sender integration, Docker for deployment.

## Challenges we ran into
- Handling different **schemas & column naming** across multiple databases.  
- Ensuring **reports include charts + insights**, not just raw numbers.  
- Dealing with **PDF chart rendering** inside container environments.  
- Making the **scheduler flexible** with natural language input.

## Accomplishments that we're proud of
- Built a **multi-DB SQL agent** that adapts to any schema with just metadata.  
- Generated **end-to-end reports automatically** from a simple user request.  
- Added **scheduling + email delivery** to make the platform production-ready.  
- Created a **clean UI** where agents show their reasoning step-by-step.

## What we learned
- How to design modular **agent-based architectures**.  
- The importance of schema metadata for **reliable SQL generation**.  
- Best practices for integrating TiDB into AI workflows.  
- How scheduling + logging tasks improve **long-term usability**.

## What's next for Snaply
- Add **anomaly detection agent** (e.g., automatically flag unusual sales drops).  
- Support **collaborative workspaces** where teams can share reports.  
- Improve charting with more interactive visualizations.  
- Expand to **RAG over documents + SQL** for hybrid insights.

## Built with
- Python  
- Streamlit  
- LangChain (tools integration)  
- OpenAI GPT  
- TiDB  
- SQLAlchemy  
- ReportLab / Plotly / Kaleido  
- Docker  

## Full Documentation
You can access full documentation here: [📄 Project Docs](https://your-link-here.com)
