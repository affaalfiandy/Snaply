import os
import json
import glob
import logging
import base64
import re
import requests
from datetime import datetime
from typing import Dict, List, Optional, Any
from dataclasses import dataclass
from io import BytesIO
import ast
import csv

import plotly.graph_objects as go
import plotly.express as px
from plotly.subplots import make_subplots
import plotly.io as pio

from reportlab.lib.pagesizes import letter, A4
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak, Image, ListFlowable, ListItem
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_JUSTIFY

from langchain_openai import ChatOpenAI
from langchain_core.prompts import ChatPromptTemplate
from langchain.agents import Tool, AgentExecutor, create_openai_tools_agent
from langchain.tools import StructuredTool
from pydantic import BaseModel, Field
from langchain_core.prompts import MessagesPlaceholder

from dotenv import load_dotenv

load_dotenv()
logger = logging.getLogger(__name__)

from datetime import date
from decimal import Decimal

class ReportGeneratorAgent:
    def __init__(self, sql_agent):
        """
        Initialize Report Generator Agent
        
        Args:
            sql_agent: Instance of ImprovedDynamicSQLMultiAgent for data queries
        """
        self.sql_agent = sql_agent
        self._chart_counter = 0
        
        # Initialize LLM
        openai_api_key = os.getenv("OPENAI_API_KEY")
        self.llm = ChatOpenAI(
            model="gpt-4o-mini",
            temperature=0.3,
            openai_api_key=openai_api_key,
        )
        
        # Report storage
        self.reports_dir = "reports"
        os.makedirs(self.reports_dir, exist_ok=True)
        
        # Create the report planning agent
        self.executor = self._create_report_agent()
        
        # Report data storage for current report
        self.current_report_data = {}

    def _extract_emails(self, text: str) -> List[str]:
        # Simple email finder
        return re.findall(r'[\w\.-]+@[\w\.-]+\.\w+', text or "")
    

    def _get_latest_report_pdf(self) -> Optional[str]:
        files = glob.glob("reports/*.pdf")
        if not files:
            return None
        # pilih berdasarkan waktu modifikasi terakhir
        latest = max(files, key=os.path.getmtime)
        return latest


    def _send_via_gas_webapp(
        self,
        to_addrs: List[str],
        subject: str,
        body: str,
        attachments: Optional[List[Dict[str, Any]]] = None,
    ) -> str:
        gas_url = os.getenv("GAS_WEBAPP_URL")  # URL dari deployment Apps Script
        api_key = os.getenv("GAS_API_KEY")     # sama dengan API_KEY di Apps Script
        if not gas_url or not api_key:
            raise RuntimeError("GAS_WEBAPP_URL / GAS_API_KEY belum diset.")

        payload = {
            "api_key": api_key,
            "to": to_addrs,
            "subject": subject,
            "body": body,
            "attachments": []
        }

        for att in (attachments or []):
            path = att.get("path")
            filename = att.get("filename") or (os.path.basename(path) if path else "attachment.pdf")
            mime = att.get("mimeType", "application/pdf")
            data_bytes = att.get("data_bytes")
            if path and not data_bytes:
                with open(path, "rb") as f:
                    data_bytes = f.read()
            if data_bytes:
                payload["attachments"].append({
                    "filename": filename,
                    "mimeType": mime,
                    "base64": base64.b64encode(data_bytes).decode("utf-8")
                })

        resp = requests.post(gas_url, json=payload, timeout=30)
        try:
            j = resp.json()
        except Exception:
            raise RuntimeError(f"GAS response not JSON: {resp.text[:200]}")
        if not j.get("ok"):
            raise RuntimeError(f"GAS error: {j.get('error')}")
        return f"EMAIL_SENT_GAS:{to_addrs}"

    
    def _preclean_str(self, s: str) -> str:
        """Buang kalimat pengantar & sisakan bagian yang tampak seperti data."""
        lines = [ln.strip() for ln in s.strip().splitlines()]
        kept = []
        for ln in lines:
            # buang kalimat pengantar umum
            if ln.lower().startswith("if you would like to visualize"):
                continue
            if ln.lower().startswith("here are"):
                continue
            if not ln:
                continue
            kept.append(ln)
        return "\n".join(kept)
    
    def _parse_markdown_bullets(self, s: str, x_col: str, y_col: str) -> List[Dict]:
        """
        Parse bullet markdown seperti:
        - **Office Supplies**: $10,988.88
        - April 1, 2015: $119.89
        """
        rows = []
        for ln in s.splitlines():
            # Pola 1: "- **Label**: $1,234.56"
            m1 = re.match(r'^[-*]\s*(?:\*\*|__)?\s*([^:*]+?)\s*(?:\*\*|__)?\s*[:\-–]\s*\$?\s*([\d,]+(?:\.\d+)?)', ln)
            # Pola 2: "Label: $1,234.56" (tanpa bullet)
            m2 = m1 or re.match(r'^([^:*]+?)\s*[:\-–]\s*\$?\s*([\d,]+(?:\.\d+)?)', ln)
            if m2:
                label = m2.group(1).strip()
                num = float(m2.group(2).replace(",", ""))
                # Coba deteksi tanggal berformat 'April 1, 2015'
                try:
                    dt = datetime.strptime(label, "%B %d, %Y").date()
                    label = dt.isoformat()
                except Exception:
                    pass
                rows.append({x_col: label, y_col: num})
                continue

            # Pola 3: bullet dengan angka saja "- 2015-04-01: 123.45"
            m3 = re.match(r'^[-*]\s*([A-Za-z0-9 ,\-_/]+?)\s*[:\-–]\s*\$?\s*([\d,]+(?:\.\d+)?)', ln)
            if m3:
                label = m3.group(1).strip()
                try:
                    # support 'April 1, 2015' juga di sini
                    label_dt = datetime.strptime(label, "%B %d, %Y").date()
                    label = label_dt.isoformat()
                except Exception:
                    pass
                num = float(m3.group(2).replace(",", ""))
                rows.append({x_col: label, y_col: num})
        return rows


    def _parse_pythonish_or_json_string(self, s: str, x_col: str, y_col: str) -> List[Dict]:
        s = s.strip()
        # 4.1: JSON asli
        if s.startswith('[') or s.startswith('{'):
            try:
                return self._normalize_after_json(json.loads(s), x_col, y_col)
            except Exception:
                # coba konversi single-quote ke double-quote lalu JSON
                try:
                    s2 = re.sub(r"'", '"', s)
                    s2 = re.sub(r',\s*}', '}', s2)
                    s2 = re.sub(r',\s*]', ']', s2)
                    return self._normalize_after_json(json.loads(s2), x_col, y_col)
                except Exception:
                    pass
            # 4.2: Python literal (list/tuple/dict) → ast
            try:
                pyobj = ast.literal_eval(s)
                return self._normalize_after_python_object(pyobj, x_col, y_col)
            except Exception:
                pass

        # 4.3: Representasi Python dari list of tuples dengan datetime.date(...) & Decimal('...')
        try:
            tuples = re.findall(
                r'\(datetime\.date\((\d{4}),\s*(\d{1,2}),\s*(\d{1,2})\),\s*Decimal\([\'"]([\d.]+)[\'"]\)\)',
                s
            )
            if tuples:
                rows = []
                for y, m, d, val in tuples:
                    rows.append({x_col: f"{int(y):04d}-{int(m):02d}-{int(d):02d}", y_col: float(val)})
                return rows
        except Exception:
            pass

        # 4.4: CSV sederhana "col1,col2\nv1,v2..."
        if '\n' in s and ',' in s and '|' not in s:
            try:
                lines = [ln for ln in s.splitlines() if ln.strip()]
                rdr = csv.DictReader(lines)
                rows = []
                for r in rdr:
                    x = r.get(x_col); y = r.get(y_col)
                    if x is not None and y is not None:
                        try:
                            yv = float(str(y).replace(',', '').replace('$', '').replace('₹', ''))
                        except:
                            yv = y
                        rows.append({x_col: x, y_col: yv})
                if rows:
                    return rows
            except Exception:
                pass

        return []

    def _normalize_after_json(self, obj, x_col: str, y_col: str) -> List[Dict]:
        if isinstance(obj, list):
            if obj and isinstance(obj[0], dict):
                out = []
                for d in obj:
                    if x_col in d and y_col in d:
                        x, y = d[x_col], d[y_col]
                        if isinstance(x, date): x = x.isoformat()
                        if isinstance(y, Decimal): y = float(y)
                        out.append({x_col: x, y_col: y})
                return out
            if obj and isinstance(obj[0], (list, tuple)) and len(obj[0]) >= 2:
                return [{x_col: r[0], y_col: float(r[1])} for r in obj]
        if isinstance(obj, dict) and x_col in obj and y_col in obj:
            return [{x_col: obj[x_col], y_col: obj[y_col]}]
        return []

    def _normalize_after_python_object(self, pyobj, x_col: str, y_col: str) -> List[Dict]:
        # list of dicts
        if isinstance(pyobj, list) and pyobj and isinstance(pyobj[0], dict):
            out = []
            for d in pyobj:
                if x_col in d and y_col in d:
                    x, y = d[x_col], d[y_col]
                    if isinstance(x, date): x = x.isoformat()
                    if isinstance(y, Decimal): y = float(y)
                    out.append({x_col: x, y_col: y})
            return out
        # list of tuples
        if isinstance(pyobj, list) and pyobj and isinstance(pyobj[0], (list, tuple)) and len(pyobj[0]) >= 2:
            rows = []
            for a, b, *rest in pyobj:
                if isinstance(a, (int, float)) and not isinstance(b, (int, float)):
                    a, b = b, a
                rows.append({x_col: a, y_col: float(b) if isinstance(b, (int, float)) else b})
            return rows
        # single dict
        if isinstance(pyobj, dict) and x_col in pyobj and y_col in pyobj:
            return [{x_col: pyobj[x_col], y_col: pyobj[y_col]}]
        return []

        
    def _extract_data_from_json_visualization(self, data_str: str) -> List[Dict]:
        try:
            data_str = data_str.strip()

            # Ambil blok array traces dari Plotly.newPlot(..., [ ... ], ...)
            m = re.search(r'Plotly\.newPlot\([^,]+,\s*(\[[\s\S]*?\])\s*,', data_str)
            if m:
                arr_txt = m.group(1)
                # samakan kutip ke double-quote agar valid JSON
                arr_txt_norm = re.sub(r"'", '"', arr_txt)
                # hilangkan trailing koma di objek jika ada
                arr_txt_norm = re.sub(r",\s*}", "}", arr_txt_norm)
                arr = json.loads(arr_txt_norm)
                if isinstance(arr, list) and arr:
                    trace = arr[0]
                    xs = trace.get('x', [])
                    ys = trace.get('y', [])
                    out = []
                    for i in range(min(len(xs), len(ys))):
                        out.append({'x': xs[i], 'y': ys[i]})
                    logger.info(f"Extracted {len(out)} points from Plotly HTML")
                    return out

            # Backup: pola lama (tidak wajib, tapi tetap dipertahankan)
            script_match = re.search(r'var data = \[({[^}]+})\];', data_str)
            if script_match:
                data_json_str = script_match.group(1).replace("'", '"')
                chart_data = json.loads(data_json_str)
                x_values = chart_data.get('x', []); y_values = chart_data.get('y', [])
                return [{'x': x_values[i], 'y': y_values[i]} for i in range(min(len(x_values), len(y_values)))]

            # Backup 2: cari x:[...], y:[...]
            x_match = re.search(r'x:\s*\[([^\]]+)\]', data_str)
            y_match = re.search(r'y:\s*\[([^\]]+)\]', data_str)
            if x_match and y_match:
                xs = re.findall(r'"([^"]+)"|\'([^\']+)\'|([\d.]+)', x_match.group(1))
                ys = re.findall(r'([\d.]+)', y_match.group(1))
                # flatten xs
                x_vals = []
                for t in xs:
                    x_vals.append(next(filter(None, t)))
                return [{'x': x_vals[i], 'y': float(ys[i])} for i in range(min(len(x_vals), len(ys)))]

            return []
        except Exception as e:
            logger.error(f"Error extracting data from visualization: {e}")
            return []

    def _auto_build_sections_from_cache(self, title_hint: str = "Report Highlights"):
        sections = []

        # 1) Bagian insight ringkas kalau ada hasil query yang disimpan
        insight_lines = []
        # Cari ringkasan kategori
        for k, v in self.current_report_data.items():
            if isinstance(v, str) and ("total sales" in v.lower() or "here are the" in v.lower()):
                insight_lines.append(v)

        if insight_lines:
            sections.append({
                "title": title_hint,
                "content": "\n\n".join(insight_lines)
            })

        # 2) Satu section per chart_*
        chart_keys = [k for k, v in self.current_report_data.items()
                    if isinstance(v, dict) and v.get("type") == "chart"]
        # Urutkan berdasarkan nomor chart agar konsisten
        chart_keys.sort(key=lambda s: int(s.split("_")[1]) if s.startswith("chart_") else 9999)

        for ck in chart_keys:
            cfg = self.current_report_data[ck].get("config", {})
            sec_title = cfg.get("title", ck)
            desc = cfg.get("description", "")
            sections.append({
                "title": sec_title,
                "content": desc or "",
                "chart_key": ck
            })

        # Fallback kalau benar-benar kosong
        if not sections:
            sections = [{
                "title": "No Data",
                "content": "No sections or charts were available to include."
            }]
        return sections

    
    def _coerce_to_rows(self, data_result, x_col: str, y_col: str):
        logger.info(f"Processing data for columns: x='{x_col}', y='{y_col}'")
        logger.info(f"Data type: {type(data_result)}")

        # 0) Visualization HTML first
        if isinstance(data_result, str) and ('visualization' in data_result or 'plotly' in data_result or 'Plotly.newPlot' in data_result):
            logger.info("Detected visualization format, extracting data...")
            extracted_data = self._extract_data_from_json_visualization(data_result)
            if extracted_data:
                return [{x_col: it['x'], y_col: it['y']} for it in extracted_data]

        # 1) list[dict]
        if isinstance(data_result, list) and data_result and isinstance(data_result[0], dict):
            rows = []
            for row in data_result:
                x, y = row.get(x_col), row.get(y_col)
                if isinstance(x, date): x = x.isoformat()
                if isinstance(y, Decimal): y = float(y)
                if x is not None and y is not None:
                    rows.append({x_col: x, y_col: y})
            return rows

        # 2) list[tuple]
        if isinstance(data_result, list) and data_result and isinstance(data_result[0], tuple):
            rows = []
            for a, b, *rest in data_result:
                # pastikan urutan x,y
                if isinstance(a, (Decimal, int, float)) and not isinstance(b, (Decimal, int, float)):
                    a, b = b, a
                if isinstance(a, date): a = a.isoformat()
                if isinstance(b, Decimal): b = float(b)
                rows.append({x_col: a, y_col: float(b) if isinstance(b, (int, float, Decimal)) else b})
            return rows

        # 3) STRING: coba beberapa parser berurutan
        if isinstance(data_result, str):
            s = self._preclean_str(data_result)

            # 3a. coba HTML Plotly
            if ('visualization' in s or 'plotly' in s or 'Plotly.newPlot' in s):
                extracted = self._extract_data_from_json_visualization(s)
                if extracted:
                    return [{x_col: it['x'], y_col: it['y']} for it in extracted]

            # 3b. IMPROVED: Extract data from descriptive text
            # Look for patterns like "April 1, 2015: $119.89" or date-value pairs
            date_value_pattern = r'(\w+\s+\d+,\s+\d{4}):\s*\$?([\d,]+\.?\d*)'
            matches = re.findall(date_value_pattern, s)
            if matches:
                logger.info(f"Found {len(matches)} date-value pairs in descriptive text")
                rows = []
                for date_str, value_str in matches:
                    try:
                        # Parse date
                        parsed_date = datetime.strptime(date_str, "%B %d, %Y").date()
                        date_iso = parsed_date.isoformat()
                        # Parse value
                        value = float(value_str.replace(',', ''))
                        rows.append({x_col: date_iso, y_col: value})
                    except Exception as e:
                        logger.warning(f"Failed to parse date-value pair: {date_str}, {value_str} - {e}")
                if rows:
                    return rows

            # 3c. Look for bullet point patterns with values
            # Pattern: "- **Category**: $value" or "- Date: $value"
            bullet_pattern = r'[-*]\s*(?:\*\*)?([^:*$]+?)(?:\*\*)?\s*[:\-–]\s*\$?([\d,]+(?:\.\d+)?)'
            bullet_matches = re.findall(bullet_pattern, s)
            if bullet_matches:
                logger.info(f"Found {len(bullet_matches)} bullet point values")
                rows = []
                for label, value_str in bullet_matches:
                    try:
                        label = label.strip()
                        # Try to parse as date first
                        try:
                            parsed_date = datetime.strptime(label, "%B %d, %Y").date()
                            label = parsed_date.isoformat()
                        except:
                            pass  # Keep original label if not a date
                        
                        value = float(value_str.replace(',', ''))
                        rows.append({x_col: label, y_col: value})
                    except Exception as e:
                        logger.warning(f"Failed to parse bullet point: {label}, {value_str} - {e}")
                if rows:
                    return rows

            # 3d. Look for tabular data in the string
            # Check if there are lines that look like "date | value" or similar
            lines = [line.strip() for line in s.split('\n') if line.strip()]
            potential_data_lines = []
            for line in lines:
                # Skip explanatory text
                if any(skip_word in line.lower() for skip_word in [
                    'total sales', 'here are', 'results:', 'calculated', 'summing', 
                    'individual', 'specified', 'period', 'retrieved'
                ]):
                    continue
                
                # Look for lines with date-like patterns and numbers
                if re.search(r'\d{4}[-/]\d{1,2}[-/]\d{1,2}', line) and re.search(r'[\d,]+\.?\d*', line):
                    potential_data_lines.append(line)
                elif re.search(r'\w+\s+\d+,\s+\d{4}', line) and re.search(r'\$?[\d,]+\.?\d*', line):
                    potential_data_lines.append(line)

            if potential_data_lines:
                logger.info(f"Found {len(potential_data_lines)} potential data lines")
                rows = []
                for line in potential_data_lines:
                    # Extract date and value from the line
                    date_match = re.search(r'(\d{4}[-/]\d{1,2}[-/]\d{1,2})', line)
                    if not date_match:
                        date_match = re.search(r'(\w+\s+\d+,\s+\d{4})', line)
                    
                    value_match = re.search(r'\$?([\d,]+\.?\d*)', line)
                    
                    if date_match and value_match:
                        try:
                            date_str = date_match.group(1)
                            value_str = value_match.group(1)
                            
                            # Try to normalize date format
                            try:
                                if '/' in date_str or '-' in date_str:
                                    # Already in ISO-ish format
                                    parsed_date = datetime.strptime(date_str, "%Y-%m-%d").date()
                                else:
                                    # Month Day, Year format
                                    parsed_date = datetime.strptime(date_str, "%B %d, %Y").date()
                                date_iso = parsed_date.isoformat()
                            except:
                                date_iso = date_str  # Keep original if parsing fails
                            
                            value = float(value_str.replace(',', ''))
                            rows.append({x_col: date_iso, y_col: value})
                        except Exception as e:
                            logger.warning(f"Failed to parse data line: {line} - {e}")
                
                if rows:
                    return rows

            # 3e. coba JSON/python-ish/CSV (existing logic)
            parsed_pyjson = self._parse_pythonish_or_json_string(s, x_col, y_col)
            if parsed_pyjson:
                return parsed_pyjson

            # 3f. coba markdown bullets / "Label: $value" (existing logic)
            md_rows = self._parse_markdown_bullets(s, x_col, y_col)
            if md_rows:
                return md_rows

            # 3g. fallback ke tabel pipa (existing logic)
            parsed_tabular = self._parse_tabular_data_for_chart(s, {"x_column": x_col, "y_column": y_col})
            if parsed_tabular:
                return parsed_tabular

            # If we still have no data, log the first part of the string for debugging
            logger.error(f"Could not parse data from string. First 500 chars: {s[:500]}")

        logger.error(f"Unsupported data format: {type(data_result)}")
        return {"error": "Unsupported data format"}
    
    def _parse_tabular_data_for_chart(self, data_str: str, chart_config: Dict) -> List[Dict]:
        """Parse tabular text data for chart generation"""
        try:
            # Try to parse as JSON first
            if data_str.strip().startswith('[') or data_str.strip().startswith('{'):
                data = json.loads(data_str)
                return data if isinstance(data, list) else []
            
            # If it's tabular text data, parse it
            lines = data_str.strip().split('\n')
            if len(lines) < 2:
                return []
            
            # Simple parsing for common formats
            headers = []
            rows = []
            
            for i, line in enumerate(lines):
                if '|' in line and not line.strip().startswith('|--'):
                    parts = [p.strip() for p in line.split('|') if p.strip()]
                    if i == 0 or not headers:
                        headers = parts
                    else:
                        rows.append(parts)
            
            if headers and rows:
                # Convert to list of dictionaries
                data = []
                for row in rows:
                    if len(row) == len(headers):
                        data.append(dict(zip(headers, row)))
                return data
            
            return []
            
        except Exception as e:
            logger.error(f"Error parsing tabular data for chart: {e}")
            return []

    def _create_report_agent(self) -> AgentExecutor:
        """Create the main report planning and generation agent"""
        
        # Define input schemas for structured tools
        class ChartInput(BaseModel):
            title: str = Field(description="Chart title")
            chart_type: str = Field(description="Chart type: bar, line, pie, or scatter")
            data_query: str = Field(description="SQL query or natural language request for data")
            x_column: str = Field(description="Column name for X axis")
            y_column: str = Field(description="Column name for Y axis") 
            description: str = Field(default="", description="Brief description of what the chart shows")
        
        class ReportInput(BaseModel):
            title: str = Field(description="Report title")
            subtitle: str = Field(default="", description="Report subtitle")
            sections: list = Field(description="List of report sections with title, content, and optional chart_key")
        
        def _query_data_tool(query: str) -> str:
            try:
                logger.info(f"Report agent requesting data: {query}")
                res = self.sql_agent.query(query)
                qkey = query.lower().strip()
                if not (isinstance(res, str) and res.upper().startswith("DUPLICATE_QUERY")):
                    self.current_report_data[qkey] = res
                return res
            except Exception as e:
                logger.error(f"Error querying data: {e}")
                return f"ERROR:QUERY_EXCEPTION:{str(e)}"

        def _generate_chart_tool(
            title: str,
            chart_type: str,
            data_query: str,
            x_column: str,
            y_column: str,
            description: str = ""
        ) -> str:
            try:
                chart_config = {
                    'title': title,
                    'type': chart_type,
                    'data_query': data_query,
                    'x_column': x_column,
                    'y_column': y_column,
                    'description': description
                }

                # Get or fetch data
                qkey = (data_query or "").strip().lower()
                cached = self.current_report_data.get(qkey)
                if cached:
                    data_result = cached
                else:
                    data_result = self.sql_agent.query(data_query)
                    if isinstance(data_result, str) and data_result.upper().startswith("DUPLICATE_QUERY"):
                        return "ERROR:DUPLICATE_QUERY_NO_CACHE"
                    self.current_report_data[qkey] = data_result

                if not data_result:
                    return "ERROR:DATA_UNAVAILABLE"
                
                # Use enhanced coercion method
                parsed = self._coerce_to_rows(data_result, x_column, y_column)
                if isinstance(parsed, dict) and parsed.get("error"):
                    return f"ERROR:PARSE_FAILED:{parsed['error']}"
                if not isinstance(parsed, list) or not parsed:
                    snippet = (str(data_result)[:300] + '...') if isinstance(data_result, str) else str(type(data_result))
                    logger.error(f"EMPTY_PARSED_DATA. First bytes: {snippet}")
                    return "ERROR:EMPTY_PARSED_DATA"

                
                # Store chart data
                self._chart_counter = getattr(self, "_chart_counter", 0) + 1
                chart_key = f"chart_{self._chart_counter}"
                self.current_report_data[chart_key] = {
                    'config': chart_config,
                    'data': parsed,
                    'type': 'chart'
                }
                
                logger.info(f"Chart {chart_key} generated successfully with {len(parsed)} data points")
                return f"OK:CHART_SAVED:{chart_key}"
                
            except Exception as e:
                logger.error(f"Error generating chart: {e}")
                return f"ERROR:CHART_EXCEPTION:{str(e)}"

        def _create_pdf_tool(
            title: str,
            subtitle: str = "",
            sections: List[Dict] = None
        ) -> str:
            try:
                if not sections:
                    sections = self._auto_build_sections_from_cache("Key Insights")

                report_config = {
                    'title': title,
                    'subtitle': subtitle,
                    'sections': sections
                }
                pdf_path = self._generate_pdf_report(report_config)
                return f"PDF report generated successfully: {pdf_path}"
            except Exception as e:
                logger.error(f"Error creating PDF: {e}")
                return f"ERROR:CREATE_PDF_EXCEPTION:{str(e)}"

        
        # Define tools using StructuredTool
        tools = [
            Tool(
                name="query_data",
                func=_query_data_tool,
                description="Query data from available databases. Use this to get facts, statistics, and raw data for the report."
            ),
            StructuredTool.from_function(
                func=_generate_chart_tool,
                name="generate_chart",
                description="Generate charts for the report using structured input parameters."
            ),
            StructuredTool.from_function(
                func=_create_pdf_tool,
                name="create_pdf",
                description="Create PDF from report structure using structured input parameters."
            )
        ]

        # System prompt for report agent
        system_prompt = """You are an expert business report generator. Your job is to create comprehensive, 
        professional reports based on user requests. Follow this process:

        1. **Understanding**: Analyze the user's report request to understand what data, analysis, and insights are needed.

        2. **Data Planning**: Identify what specific data queries are needed to support the report.

        3. **Data Collection**: Use the query_data tool to gather all necessary information from databases.

        4. **Analysis & Insights**: Analyze the collected data and extract key insights, trends, and findings.

        5. **Visualization Planning**: Identify what charts would best support the narrative and insights.

        6. **Chart Generation**: Use generate_chart tool with proper structured parameters:
           - title: descriptive chart title
           - chart_type: bar, line, pie, or scatter
           - data_query: the exact query needed for chart data
           - x_column: name of column for X-axis (use generic names like 'x', 'date', 'category')
           - y_column: name of column for Y-axis (use generic names like 'y', 'value', 'amount')
           - description: brief chart description

        7. **Report Structure**: Plan the report structure with clear sections, narrative flow, and strategic placement of charts.

        8. **PDF Generation**: Use create_pdf tool with proper structured parameters.

        **IMPORTANT TOOL USAGE:**
        - For generate_chart: Use structured parameters, NOT JSON strings
        - For create_pdf: Use structured parameters, NOT JSON strings  
        - Always call tools with the exact parameter names defined
        - If any tool returns a string that starts with "ERROR:", DO NOT call the same tool again. 
        - Never retry the same SQL query text after a "DUPLICATE_QUERY" response.
        - The system can handle JSON visualization data automatically - don't worry about data format
        - When calling create_pdf, you must include a sections array. Each section should have title, content (bulleted insights), and chart_key (like chart_1, chart_2) for any charts you generated

        **Chart Guidelines:**
        - Use simple column names: 'x'/'date'/'category' for X-axis, 'y'/'value'/'amount' for Y-axis
        - The system will automatically extract data from complex visualization responses
        - Use bar charts for comparisons
        - Use line charts for trends over time
        - Use pie charts for composition/percentages

        **Available Databases:**
        - weather: Climate and environmental data
        - sales: Retail sales and e-commerce data
        - disaster: US tornado events and disaster data

        Answer in the same language as the user request."""

        prompt = ChatPromptTemplate.from_messages([
            ("system", system_prompt),
            ("human", "{input}"),
            MessagesPlaceholder(variable_name="agent_scratchpad"),
        ])
        
        agent = create_openai_tools_agent(
            llm=self.llm,
            tools=tools,
            prompt=prompt
        )
        
        return AgentExecutor(
            agent=agent,
            tools=tools,
            verbose=True,
            max_iterations=15,
            handle_parsing_errors=True,
            return_intermediate_steps=False,
        )
    
    def _create_plotly_chart(self, data: List[Dict], chart_config: Dict) -> str:
        """Create Plotly chart and return as base64 image"""
        try:
            chart_type = chart_config.get('type', 'bar')
            title = chart_config.get('title', 'Chart')
            x_col = chart_config.get('x_column', list(data[0].keys())[0] if data else 'x')
            y_col = chart_config.get('y_column', list(data[0].keys())[1] if len(data[0].keys()) > 1 else 'y')
            
            logger.info(f"Creating {chart_type} chart with {len(data)} data points")
            
            # Extract data for plotting
            x_data = [item.get(x_col, '') for item in data]
            y_data = []
            
            for item in data:
                val = item.get(y_col, 0)
                try:
                    # Try to convert to number
                    if isinstance(val, str):
                        val = val.replace(',', '').replace('$', '').replace('₹', '')
                        val = float(val) if '.' in val else int(val)
                    y_data.append(val)
                except:
                    y_data.append(0)
            
            # Create chart based on type
            if chart_type == 'bar':
                fig = px.bar(x=x_data, y=y_data, title=title)
            elif chart_type == 'line':
                fig = px.line(x=x_data, y=y_data, title=title)
                fig.update_traces(mode='lines+markers')
            elif chart_type == 'pie':
                fig = px.pie(values=y_data, names=x_data, title=title)
            elif chart_type == 'scatter':
                fig = px.scatter(x=x_data, y=y_data, title=title)
            else:
                fig = px.bar(x=x_data, y=y_data, title=title)
            
            fig.update_layout(
                title_font_size=16,
                width=600,
                height=400,
                margin=dict(l=50, r=50, t=50, b=50),
                font=dict(size=10)
            )
            
            # Convert to image
            img_bytes = pio.to_image(fig, format="png", width=600, height=400)
            img_b64 = base64.b64encode(img_bytes).decode()
            
            logger.info("Chart image created successfully")
            return img_b64
            
        except Exception as e:
            logger.error(f"Error creating chart: {e}")
            return None
    
    def _generate_pdf_report(self, report_config: Dict) -> str:
        """Generate PDF report from configuration"""
        try:
            # Setup filename
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = report_config.get('filename', f"report_{timestamp}.pdf")
            if not filename.endswith('.pdf'):
                filename += '.pdf'
            
            pdf_path = os.path.join(self.reports_dir, filename)
            
            # Create PDF
            doc = SimpleDocTemplate(pdf_path, pagesize=A4)
            styles = getSampleStyleSheet()
            
            # Custom styles
            title_style = ParagraphStyle(
                'CustomTitle',
                parent=styles['Title'],
                fontSize=24,
                spaceAfter=30,
                alignment=TA_CENTER,
                textColor=colors.darkblue
            )
            
            heading_style = ParagraphStyle(
                'CustomHeading',
                parent=styles['Heading1'],
                fontSize=16,
                spaceAfter=12,
                spaceBefore=20,
                textColor=colors.darkblue
            )
            
            normal_style = ParagraphStyle(
                'CustomNormal',
                parent=styles['Normal'],
                fontSize=11,
                spaceAfter=12,
                alignment=TA_JUSTIFY
            )
            
            story = []
            
            # Title page
            story.append(Paragraph(report_config.get('title', 'Business Report'), title_style))
            if report_config.get('subtitle'):
                story.append(Paragraph(report_config.get('subtitle', ''), styles['Heading2']))
            
            # Add metadata
            story.append(Spacer(1, 20))
            story.append(Paragraph(f"Generated on: {datetime.now().strftime('%B %d, %Y')}", styles['Normal']))
            story.append(Paragraph(f"Author: {report_config.get('author', 'AI Report Generator')}", styles['Normal']))
            story.append(PageBreak())
            
            # Process sections
            sections = report_config.get('sections', [])
            for section in sections:
                # Section title
                story.append(Paragraph(section.get('title', 'Section'), heading_style))
                
                # Section content
                # Section content (dukung str atau list)
                content = section.get('content', '')
                if isinstance(content, list):
                    # Render bullet list rapi
                    bullets = [
                        ListItem(Paragraph(str(item), normal_style))
                        for item in content
                        if str(item).strip()
                    ]
                    if bullets:
                        story.append(ListFlowable(
                            bullets,
                            bulletType='bullet',
                            leftIndent=18
                        ))
                elif isinstance(content, str) and content.strip():
                    # Pecah paragraf double-newline
                    for para in re.split(r'\n\s*\n', content.strip()):
                        if para.strip():
                            story.append(Paragraph(para.strip(), normal_style))

                
                # Add chart if specified
                chart_key = section.get('chart_key')

                # Normalize to list of strings
                if not chart_key:
                    keys = []
                elif isinstance(chart_key, str):
                    keys = [chart_key]
                elif isinstance(chart_key, list):
                    keys = [k for k in chart_key if isinstance(k, str)]
                else:
                    keys = []

                for ck in keys:
                    chart_data = self.current_report_data.get(ck)
                    if not chart_data or chart_data.get('type') != 'chart':
                        logger.warning(f"Chart {ck} not found or invalid")
                        continue

                    data_result = chart_data.get('data', [])
                    chart_config = chart_data.get('config', {})

                    # Only render if we have valid data
                    if isinstance(data_result, list) and data_result:
                        chart_b64 = self._create_plotly_chart(data_result, chart_config)
                        if chart_b64:
                            img_data = base64.b64decode(chart_b64)
                            img = Image(BytesIO(img_data))
                            img.drawHeight = 4 * inch
                            img.drawWidth = 6 * inch
                            story.append(Spacer(1, 12))
                            story.append(img)
                            # Optional: caption below chart
                            if chart_config.get('title'):
                                story.append(Paragraph(chart_config['title'], styles['Italic']))
                            story.append(Spacer(1, 12))
                            logger.info(f"Added chart {ck} to PDF")
                        else:
                            logger.error(f"Failed to create chart image for {ck}")
                    else:
                        logger.warning(f"No valid data for chart {ck}")
                
                story.append(Spacer(1, 20))
            
            # Build PDF
            doc.build(story)
            logger.info(f"PDF report generated: {pdf_path}")
            return pdf_path
            
        except Exception as e:
            logger.error(f"Error generating PDF report: {e}")
            raise
    
    def generate_report(self, request: str) -> str:
        """Main method to generate a report based on user request"""
        try:
            logger.info(f"Generating report for request: {request}")

            # ➊ reset cache report
            self.current_report_data = {}
            self._chart_counter = 0

            # ➋ deteksi email tujuan dari prompt user
            recipients = self._extract_emails(request)

            # ➌ jalankan agent untuk bikin report & PDF
            result = self.executor.invoke({"input": request})
            output = result.get("output", str(result)) if isinstance(result, dict) else str(result)
            logger.info(f"Report generation completed: {output}")

            # ➍ cari path PDF dari output
            pdf_path = self._get_latest_report_pdf()

            # ➎ jika user minta kirim email & pdf ada, kirim sekarang
            if recipients and pdf_path:
                try:
                    subject = "Your requested report"
                    body = "Hi,\n\nAttached is the report you requested.\n\n— Multi-DB SQL Agent"
                    # Pakai GAS, bukan SMTP
                    email_status = self._send_via_gas_webapp(
                        to_addrs=recipients,
                        subject=subject,
                        body=body,
                        attachments=[{"path": pdf_path, "filename": os.path.basename(pdf_path)}]
                    )
                    output = f"{output}\n{email_status}"

                except Exception as e:
                    logger.error(f"Email send failed (GAS): {e}")
                    output = f"{output}\nEMAIL_ERROR_GAS:{str(e)}"

            return output

        except Exception as e:
            logger.error(f"Error in report generation: {e}")
            return f"Error generating report: {str(e)}"

    
    def list_reports(self) -> List[str]:
        """List all generated reports"""
        try:
            files = [f for f in os.listdir(self.reports_dir) if f.endswith('.pdf')]
            return sorted(files, reverse=True)  # Most recent first
        except Exception as e:
            logger.error(f"Error listing reports: {e}")
            return []
    
    def get_report_path(self, filename: str) -> str:
        """Get full path to a report file"""
        return os.path.join(self.reports_dir, filename)