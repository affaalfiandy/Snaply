# dynamic_sql_agents_improved_tools_outer.py
import os
import re
import logging
import json
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence

from dotenv import load_dotenv

from langchain_community.utilities import SQLDatabase
from langchain_openai import ChatOpenAI

from langchain.agents import Tool, AgentExecutor, create_openai_tools_agent
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from langchain.tools.base import ToolException
from langchain_community.agent_toolkits.sql.toolkit import SQLDatabaseToolkit

load_dotenv()
logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO)

# -----------------------------
# Config models
# -----------------------------
@dataclass
class TableMeta:
    description: Optional[str] = None
    columns: Dict[str, str] = field(default_factory=dict)

@dataclass
class DBSpec:
    name: str
    uri: Optional[str] = None
    env_var: Optional[str] = None
    description: str = "General purpose database"
    include_tables: Optional[Sequence[str]] = None
    table_meta: Dict[str, TableMeta] = field(default_factory=dict)
    prompt_rules: Optional[str] = None

# -----------------------------
# Utilities
# -----------------------------
def _resolve_uri(spec: DBSpec) -> str:
    if spec.uri:
        return spec.uri
    if spec.env_var:
        val = os.getenv(spec.env_var)
        if not val:
            raise RuntimeError(f"ENV {spec.env_var} tidak ditemukan untuk DB '{spec.name}'.")
        return val
    raise RuntimeError(f"DBSpec '{spec.name}' butuh uri atau env_var.")

def connect_db(uri: str, tables=None) -> SQLDatabase:
    try:
        return SQLDatabase.from_uri(
            uri,
            sample_rows_in_table_info=5,
            include_tables=tables or None
        )
    except Exception as e:
        raise RuntimeError(f"[{uri}] Database connection error: {e}")

# -----------------------------
# Improved Dynamic Multi DB Agent (outer agent = OpenAI Tools)
# -----------------------------
class ImprovedDynamicSQLMultiAgent:
    def __init__(self, db_specs: List[DBSpec]):
        if not db_specs:
            raise ValueError("db_specs kosong.")

        openai_api_key = os.getenv("OPENAI_API_KEY")
        self.llm = ChatOpenAI(
            model="gpt-4o-mini",
            temperature=0,
            openai_api_key=openai_api_key,
            stream_usage=True
        )

        # Better query history tracking
        self.query_results: Dict[str, str] = {}  # Store actual results
        self.execution_count: Dict[str, int] = {}  # Count executions per query
        self.schema_fetched: Dict[str, bool] = {}  # Track schema fetching per DB

        # Build all DB connections + agents
        self.db_map: Dict[str, SQLDatabase] = {}
        self.agent_map: Dict[str, AgentExecutor] = {}
        self.desc_map: Dict[str, str] = {}
        self.include_tables_map: Dict[str, Optional[Sequence[str]]] = {}
        self.schema_embedded_str = self._bootstrap_dbs(db_specs)

        # Create the multi-agent (OpenAI Tools outer)
        self.executor = self._create_multi_agent()

    # ---------- INNER (query-only) ----------
    def _build_inner_query_only_agent(self, sql_db: SQLDatabase, spec: DBSpec) -> AgentExecutor:
        """
        Inner agent hanya punya tool eksekusi query (sql_db_query / query_sql_db).
        Dia HARUS memanggil tool itu sekali, tidak boleh membalas dengan teks SQL saja.
        """
        toolkit = SQLDatabaseToolkit(db=sql_db, llm=self.llm)
        tools = [t for t in toolkit.get_tools() if t.name in ("sql_db_query", "query_sql_db")]
        if not tools:
            raise RuntimeError("Tidak menemukan tool query_sql_db/sql_db_query di SQLDatabaseToolkit.")

        rules = spec.prompt_rules or (
            "You are a focused SQL executor for this database.\n"
            "- NEVER use SELECT *.\n"
            "- Only select columns needed.\n"
            "- Use LIMIT when fetching raw rows. But it depends on user question, make it efficient but still answer user question properly\n"
            "- Prefer aggregates (COUNT, SUM, AVG) where helpful.\n"
            "- Answer in the same language as the user.\n"
            "- Use backticks (`) around identifiers (tables/columns), ESPECIALLY names with spaces like `Order Date`.\n"
            "- Use single quotes for string literals.\n"
        )

        strong_aggregation_rules = (
            "CRITICAL RULE: You MUST NOT return large sets of raw data. "
            "Your primary goal is to answer questions using SQL aggregate functions "
            "(like COUNT, SUM, AVG, MIN, MAX) combined with GROUP BY. "
            "For example, instead of selecting thousands of sales rows, calculate the total sales with `SUM(Sales)`. "
            "Instead of listing all dates with high pollution, count them with `COUNT(date)`. "
            "Only return a small sample of raw rows if specifically asked for examples."
        )

        tool_name = tools[0].name  # "sql_db_query" atau "query_sql_db"
        inner_prefix = (
            f"You are a single-shot SQL executor for the '{spec.name}' database. "
            f"You MUST call the tool `{tool_name}` exactly once with the final SQL, "
            "and you MUST NOT respond with plain text or just the SQL string. "
            "Return ONLY the raw result (no explanations). "
            "NEVER ask/list schemas or tables. Use ONLY the provided context.\n"
            f"Database description: {spec.description}\n"
            f"{rules}\n"
            f"{strong_aggregation_rules}\n"
            f"Allowed tables: {spec.include_tables if spec.include_tables else 'All accessible tables'}"
        )

        prompt = ChatPromptTemplate.from_messages(
            [
                ("system", inner_prefix),
                ("human", "{input}"),
                MessagesPlaceholder("agent_scratchpad"),
            ]
        )

        inner_agent = create_openai_tools_agent(
            llm=self.llm,
            tools=tools,
            prompt=prompt
        )

        return AgentExecutor(
            agent=inner_agent,
            tools=tools,
            verbose=True,
            max_iterations=3,
            handle_parsing_errors=True,
            return_intermediate_steps=False,
        )

    # ---------- BOOTSTRAP DBS ----------
    def _bootstrap_dbs(self, db_specs: List[DBSpec]) -> str:
        """
        Bootstrap databases and create embedded schema string
        """
        schema_sections = []

        for spec in db_specs:
            uri = _resolve_uri(spec)
            sql_db = connect_db(uri, spec.include_tables)
            self.db_map[spec.name] = sql_db
            self.desc_map[spec.name] = spec.description
            self.include_tables_map[spec.name] = spec.include_tables
            self.schema_fetched[spec.name] = False

            inner_agent = self._build_inner_query_only_agent(sql_db, spec)
            self.agent_map[spec.name] = inner_agent

            if spec.include_tables:
                schema_txt = sql_db.get_table_info(table_names=spec.include_tables)
            else:
                schema_txt = sql_db.get_table_info()

            meta_lines = []
            for tname, tmeta in spec.table_meta.items():
                if tmeta.description:
                    meta_lines.append(f"- Table `{tname}`: {tmeta.description}")
                if tmeta.columns:
                    for c, d in tmeta.columns.items():
                        meta_lines.append(f"  - `{c}`: {d}")
            meta_block = "\n".join(meta_lines) if meta_lines else "No extra metadata provided."

            section = (
                f"\n=== DATABASE: {spec.name} ===\n"
                f"Description: {spec.description}\n"
                f"Tables allowlist: {spec.include_tables if spec.include_tables else 'not restricted'}\n"
                f"Extra metadata:\n{meta_block}\n\n"
                f"Schema snapshot:\n{schema_txt}\n"
            )
            schema_sections.append(section)

        return "\n".join(schema_sections)

    # ---------- HELPERS FOR SQL NORMALIZATION ----------
    def _collect_spaced_identifiers(self) -> Dict[str, List[str]]:
        """
        Kumpulkan nama identifier (kolom/tabel) yang mengandung spasi dari snapshot schema.
        """
        idents: Dict[str, List[str]] = {}
        for db_name, sql_db in self.db_map.items():
            try:
                schema_txt = sql_db.get_table_info()
                spaced = set(m.group(1) for m in re.finditer(r"`([^`]*\s[^`]*)`", schema_txt))
                idents[db_name] = sorted(spaced, key=len, reverse=True)
            except Exception:
                idents[db_name] = []
        return idents

    def _auto_quote_sql(self, sql: str, bad_idents: List[str]) -> str:
        """
        Quote identifier yang punya spasi dan belum di-backtick, tanpa mengubah string literal.
        """
        # 1) Lindungi string literal
        str_pat = re.compile(r"'([^']*)'")
        strings: List[str] = []

        def _store(m):
            strings.append(m.group(0))
            return f"__STRLIT_{len(strings)-1}__"

        protected = str_pat.sub(_store, sql)

        # 2) Quote setiap identifier bermasalah
        for ident in bad_idents:
            protected = re.sub(
                rf'(?<!`){re.escape(ident)}(?!`)',
                r'`\g<0>`',
                protected,
                flags=re.IGNORECASE
            )

        # 3) Pulihkan string literal
        def _restore(m):
            idx = int(m.group(1))
            return strings[idx]

        protected = re.sub(r"__STRLIT_(\d+)__", _restore, protected)
        return protected

    # ---------- OUTER AGENT ----------
    def _create_multi_agent(self) -> AgentExecutor:
        tools: List[Tool] = []

        # Enhanced visualization prompt
        visualization_prompt_patch = """
        VISUALIZATION MODE (HTML Chart):
        When user requests "chart/grafik/plot/visualisasi" or context clearly indicates visualization need:
        
        1. FIRST: Get the data using appropriate database tool
        2. THEN: Format response as JSON with these fields:
           - type: "visualization"
           - library: "plotly" (or "chartjs", "echarts")  
           - title: descriptive chart title
           - html: complete standalone HTML with embedded JavaScript
        
        IMPORTANT RULES:
        - Field "html" must be standalone: include <div>, <script> with CDN library, and chart initialization
        - Use unique IDs with 'viz-' prefix (6-8 random chars)
        - Render only aggregated data (max 500 points)
        - Don't send markdown, Python code, or base64 images - ONLY JSON
        - If insufficient data, explain in HTML comment and prepare empty container
        - Include proper titles, axis labels, tooltips
        - For dates: normalize to ISO YYYY-MM-DD format
        - Use official CDNs (Plotly, Chart.js, ECharts)
        - If user doesn't want chart, respond normally (text)
        
        CRITICAL: Once you have the data, stop querying and proceed to create visualization!
        """

        system_msg = (
            "You are an expert multi-database analyst. Your primary goal is to answer questions by orchestrating queries across multiple databases. "
            "You have one specialized tool for each database. Follow these rules strictly:\n"
            
            "1. **Single Query Execution**: Each query should only be executed ONCE. If you've already gotten data from a database tool, DO NOT call it again with the same query.\n"
            
            "2. **Data Processing**: After getting data from a tool, process it immediately. For visualization requests, create the chart right after getting the data.\n"
            
            "3. **Sequential Execution for Cross-DB Questions**: For questions requiring multiple databases:\n"
            "   a. Get linking keys from the first database\n"
            "   b. Use those keys to query the second database\n"
            "   c. Synthesize the results\n"

            "4. **Stop Redundant Queries**: If a tool returns an observation containing 'DUPLICATE_QUERY' or 'DB_ERROR', "
            "DO NOT call tools again. Use the data that ALREADY exists in the scratchpad (from previous tool calls) to build the answer/visualization.\n"

            "5. **Efficiency**: Prefer aggregate functions (COUNT, SUM, AVG) in your SQL queries. NEVER use `SELECT *`.\n"
            "HARD RULES:\n"
            "• Use ONLY ONE database per user question, the most relevant one. "
            "• DO NOT enrich with any other database unless the user explicitly asks to combine sources.\n"
            f"{visualization_prompt_patch}"
        )

        human_tmpl = (
            "The following database schemas and metadata are ALREADY PROVIDED and EMBEDDED.\n"
            "Do NOT ask for schemas again. Use them as reference only.\n\n"
            "{schemas}\n\n"
            "Question: {input}\n\n"
            "Remember: Execute each query only ONCE. After getting data, process it immediately for the final answer."
        )

        # Precompute spaced identifiers for auto-quote
        spaced_idents_by_db = self._collect_spaced_identifiers()

        def make_tool(db_name: str) -> Tool:
            inner_agent = self.agent_map[db_name]
            sql_db = self.db_map[db_name]
            spaced_idents = spaced_idents_by_db.get(db_name, [])

            def _query(q: str):
                # Jangan tandai duplicate dulu—beri kesempatan normalisasi SQL
                orig_q = q
                is_sql = bool(re.match(r"^\s*(SELECT|WITH|INSERT|UPDATE|DELETE|EXPLAIN|PRAGMA|BEGIN|CALL)\b", q, re.I))

                # Auto-quote untuk identifier ber-spasi
                if is_sql and spaced_idents:
                    q = self._auto_quote_sql(q, spaced_idents)

                query_key = f"{db_name}::{orig_q.strip().lower()}"

                # DUPLICATE guard berdasarkan input awal (apa yang diminta outer agent)
                if query_key in self.execution_count:
                    self.execution_count[query_key] += 1
                    raise ToolException(
                        "DUPLICATE_QUERY: Tool sudah dieksekusi untuk input yang sama. "
                        "JANGAN panggil tool ini lagi. Gunakan hasil data yang SUDAH ada "
                        "di scratchpad untuk menyusun jawaban/visualisasi."
                    )
                else:
                    self.execution_count[query_key] = 1

                try:
                    if is_sql:
                        # Eksekusi langsung + 1 retry internal bila perlu
                        try:
                            output = sql_db.run(q)
                        except Exception as e:
                            msg = str(e)
                            if ("1064" in msg or "near" in msg) and spaced_idents:
                                q_fixed = self._auto_quote_sql(q, spaced_idents)
                                if q_fixed != q:
                                    output = sql_db.run(q_fixed)
                                else:
                                    raise
                            else:
                                raise
                    else:
                        # Natural language -> biar inner agent membentuk dan MEMANGGIL tool query sekali
                        res = inner_agent.invoke({"input": q, "agent_scratchpad": []})
                        output = res.get("output", f"No output from '{db_name}'.")

                    # Store the result for future reference
                    self.query_results[query_key] = output
                    return output

                except ToolException:
                    # propagate biar ditangani handle_tool_error=True
                    raise
                except Exception as e:
                    logger.error(f"[{db_name}] tool error: {e}")
                    raise ToolException(
                        "DB_ERROR: Eksekusi query gagal. Jangan ulangi query yang sama. "
                        "Gunakan agregasi/pendekatan lain atau rangkum dari data yang tersedia."
                    )

            return Tool(
                name=f"{db_name}_db",
                func=_query,
                description=f"Use for questions related to: {self.desc_map[db_name]}",
                handle_tool_error=True,  # kunci: jangan matikan chain pada error
            )

        for db_name in self.db_map.keys():
            tools.append(make_tool(db_name))

        # Create the outer prompt template
        prompt = ChatPromptTemplate.from_messages(
            [
                ("system", system_msg),
                ("human", human_tmpl),
                MessagesPlaceholder(variable_name="agent_scratchpad"),
            ]
        ).partial(schemas=self.schema_embedded_str)

        agent = create_openai_tools_agent(
            llm=self.llm,
            tools=tools,
            prompt=prompt,
        )

        return AgentExecutor(
            agent=agent,
            tools=tools,
            verbose=True,
            max_iterations=20,
            early_stopping_method="force",
            handle_parsing_errors=True,
            return_intermediate_steps=False,
        )

    def query(self, question: str) -> str:
        try:
            logger.info(f"\n--- QUESTION ---\n{question}\n")
            result = self.executor.invoke({"input": question})
            output = result.get("output", str(result)) if isinstance(result, dict) else str(result)
            logger.info(f"\n--- RESULT ---\n{output}")
            
            # Try to parse as JSON for visualization
            try:
                parsed = json.loads(output)
                if isinstance(parsed, dict) and parsed.get("type") == "visualization":
                    return output  # Return JSON for visualization
            except json.JSONDecodeError:
                pass
            
            return output
        except Exception as e:
            logger.error(f"Error: {e}")
            return f"Error: {e}"

    # Helpers
    def list_dbs(self) -> List[str]:
        return list(self.db_map.keys())

    def get_schema_snapshot(self) -> str:
        return self.schema_embedded_str

    def clear_history(self):
        """Clear query history if needed"""
        self.query_results.clear()
        self.execution_count.clear()
        self.schema_fetched = {db_name: False for db_name in self.db_map.keys()}

# -----------------------------
# Builder function (API utama)
# -----------------------------
def build_sql_agent_graph_dynamic(db_specs: List[DBSpec]) -> ImprovedDynamicSQLMultiAgent:
    """
    Improved version: outer agent uses OpenAI Tools (function-calling),
    with better caching, loop prevention, SQL auto-quoting, and resilient error handling.
    """
    return ImprovedDynamicSQLMultiAgent(db_specs)
