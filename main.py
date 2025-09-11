import os
from sql_agent import DBSpec, TableMeta, build_sql_agent_graph_dynamic
from langchain_openai import ChatOpenAI
from dotenv import load_dotenv
import logging
from report_generator import ReportGeneratorAgent
import re
import json
from scheduler_agent import SchedulingAgent
from job_history_agent import JobHistoryAgent

load_dotenv()
logger = logging.getLogger(__name__)

db_specs = [
    DBSpec(
        name="weather",
        env_var="CLIMATE_DATABASE",
        description="Historical weather observations and air quality data for environmental analysis and climate research.",
        include_tables=["weather_data", "pollution_data"],
        table_meta={
            "weather_data": TableMeta(
                description="Daily weather observations with temperature records, precipitation data, and historical comparisons.",
                columns={
                    "index": "Unique record identifier",
                    "date": "Observation date (YYYY-MM-DD format)",
                    "actual_mean_temp": "Actual daily mean temperature (°F)",
                    "actual_min_temp": "Actual daily minimum temperature (°F)", 
                    "actual_max_temp": "Actual daily maximum temperature (°F)",
                    "average_min_temp": "Historical average minimum temperature for this date (°F)",
                    "average_max_temp": "Historical average maximum temperature for this date (°F)",
                    "record_min_temp": "Historical record low temperature for this date (°F)",
                    "record_max_temp": "Historical record high temperature for this date (°F)",
                    "record_min_temp_year": "Year when record low temperature occurred",
                    "record_max_temp_year": "Year when record high temperature occurred",
                    "actual_precipitation": "Actual daily precipitation (inches)",
                    "average_precipitation": "Historical average precipitation for this date (inches)",
                    "record_precipitation": "Historical record precipitation for this date (inches)"
                }
            ),
            "pollution_data": TableMeta(
                description="Daily air quality measurements including ozone, carbon monoxide, sulfur dioxide, and nitrogen dioxide levels by location.",
                columns={
                    "Date": "Measurement date",
                    "Year": "Year of measurement", 
                    "Month": "Month of measurement (1-12)",
                    "Day": "Day of measurement (1-31)",
                    "Address": "Monitoring station address/location",
                    "State": "US state code",
                    "County": "County name",
                    "City": "City name",
                    "O3 Mean": "Daily mean ozone concentration (ppm)",
                    "O3 1st Max Value": "Daily maximum ozone reading (ppm)",
                    "O3 1st Max Hour": "Hour when maximum ozone occurred (0-23)",
                    "O3 AQI": "Ozone Air Quality Index (0-500 scale)",
                    "CO Mean": "Daily mean carbon monoxide concentration (ppm)",
                    "CO 1st Max Value": "Daily maximum CO reading (ppm)", 
                    "CO 1st Max Hour": "Hour when maximum CO occurred (0-23)",
                    "CO AQI": "Carbon monoxide Air Quality Index (0-500 scale)",
                    "SO2 Mean": "Daily mean sulfur dioxide concentration (ppb)",
                    "SO2 1st Max Value": "Daily maximum SO2 reading (ppb)",
                    "SO2 1st Max Hour": "Hour when maximum SO2 occurred (0-23)", 
                    "SO2 AQI": "Sulfur dioxide Air Quality Index (0-500 scale)",
                    "NO2 Mean": "Daily mean nitrogen dioxide concentration (ppb)",
                    "NO2 1st Max Value": "Daily maximum NO2 reading (ppb)",
                    "NO2 1st Max Hour": "Hour when maximum NO2 occurred (0-23)",
                    "NO2 AQI": "Nitrogen dioxide Air Quality Index (0-500 scale)"
                }
            )
        },
        prompt_rules="""You are a climate and environmental data analyst.
            - Temperature data is in Fahrenheit (°F), precipitation in inches
            - Air quality data uses EPA standards: AQI 0-50=Good, 51-100=Moderate, 101-150=Unhealthy for Sensitive Groups, 151-200=Unhealthy, 201-300=Very Unhealthy, 301+=Hazardous
            - When analyzing trends, consider seasonal patterns and long-term climate changes
            - For pollution queries, focus on health impacts and regulatory thresholds
            - Use proper date filtering and aggregations for time-series analysis
            - NEVER use SELECT *. Always specify needed columns and use LIMIT for sample data. But it depends on user question, make it eficient but still answer user question properly"""
    ),
    
    DBSpec(
        name="sales",
        env_var="SALES_DATABASE", 
        description="Retail sales transactions and product reviews for business intelligence and market analysis.",
        include_tables=["usa_sales", "amazon"],
        table_meta={
            "usa_sales": TableMeta(
                description="US retail sales orders with customer demographics, shipping details, and product performance metrics.",
                columns={
                    "Row ID": "Unique row identifier for each record",
                    "Order ID": "Unique order identifier (can have multiple products per order)",
                    "Order Date": "Date when order was placed",
                    "Ship Date": "Date when order was shipped",
                    "Ship Mode": "Shipping method (Standard, Second Class, First Class, Same Day)",
                    "Customer ID": "Unique customer identifier",
                    "Customer Name": "Customer full name",
                    "Segment": "Customer segment (Consumer, Corporate, Home Office)",
                    "Country": "Country (primarily United States)",
                    "City": "Customer city",
                    "State": "US state or territory", 
                    "Postal Code": "ZIP/postal code",
                    "Region": "Geographic region (East, West, Central, South)",
                    "Product ID": "Unique product identifier",
                    "Category": "Product category (Furniture, Office Supplies, Technology)",
                    "Sub-Category": "Product subcategory (e.g., Chairs, Paper, Phones)",
                    "Product Name": "Full product name and description",
                    "Sales": "Sales revenue in USD for this line item"
                }
            ),
            "amazon": TableMeta(
                description="Amazon marketplace product listings with pricing, ratings, and customer reviews for e-commerce analysis.",
                columns={
                    "product_id": "Unique Amazon product identifier",
                    "product_name": "Product title/name as listed",
                    "category": "Product category classification",
                    "discounted_price": "Current selling price after discounts (₹ Indian Rupees)",
                    "actual_price": "Original/list price before discounts (₹ Indian Rupees)", 
                    "discount_percentage": "Percentage discount applied (0-100)",
                    "rating": "Average customer rating (1.0-5.0 stars)",
                    "rating_count": "Total number of customer ratings/reviews",
                    "about_product": "Product description and features text",
                    "user_id": "Unique reviewer identifier",
                    "user_name": "Customer reviewer name",
                    "review_id": "Unique review identifier",
                    "review_title": "Review headline/title",
                    "review_content": "Full review text content",
                    "img_link": "Product image URL",
                    "product_link": "Amazon product page URL"
                }
            )
        },
        prompt_rules="""You are a retail and e-commerce business analyst.
            - USA sales data is in USD, Amazon data is in Indian Rupees (₹)
            - For revenue analysis, focus on trends, seasonality, and geographic patterns
            - Customer segments: Consumer (individual buyers), Corporate (businesses), Home Office (small businesses)
            - Ship modes indicate service level and cost implications
            - Amazon ratings are 1-5 stars; consider sample size (rating_count) for reliability
            - When analyzing reviews, focus on sentiment patterns and product feedback themes
            - Use aggregations for performance metrics, avoid returning raw customer data
            - NEVER use SELECT *. Be specific about columns needed and use LIMIT appropriately. But it depends on user question, make it eficient but still answer user question properly"""
    ),
    
    DBSpec(
        name="disaster",
        env_var="DISASTER_DATABASE",
        description="Historical US tornado events with damage assessments and geographic tracking for disaster research and emergency planning.",
        include_tables=["us_tornado"],
        table_meta={
            "us_tornado": TableMeta(
                description="Comprehensive tornado event records including Enhanced Fujita Scale ratings, casualty data, and precise geographic paths.",
                columns={
                    "yr": "Year of tornado occurrence (YYYY)",
                    "mo": "Month of occurrence (1-12)",
                    "dy": "Day of month (1-31)", 
                    "date": "Full date of tornado event",
                    "st": "US state abbreviation where tornado occurred",
                    "mag": "Enhanced Fujita Scale magnitude (EF0-EF5: EF0=65-85mph, EF1=86-110mph, EF2=111-135mph, EF3=136-165mph, EF4=166-200mph, EF5=200+mph)",
                    "inj": "Total number of injuries caused",
                    "fat": "Total number of fatalities caused", 
                    "slat": "Starting latitude coordinate (decimal degrees)",
                    "slon": "Starting longitude coordinate (decimal degrees)",
                    "elat": "Ending latitude coordinate (decimal degrees)",
                    "elon": "Ending longitude coordinate (decimal degrees)",
                    "len": "Tornado path length in miles",
                    "wid": "Maximum tornado path width in yards"
                }
            )
        },
        prompt_rules="""You are a disaster research and emergency management analyst.
            - Enhanced Fujita Scale (EF): EF0-EF1 are weak, EF2-EF3 are strong, EF4-EF5 are violent tornadoes
            - Path coordinates allow calculation of tornado direction and total distance
            - Focus on patterns: seasonal timing (peak season April-June), geographic clustering (Tornado Alley), intensity trends
            - For safety analysis, correlate magnitude with casualties and path characteristics
            - Length is in miles, width in yards - convert units as needed for analysis
            - Zero casualties doesn't mean no damage occurred
            - Consider population density when analyzing casualty rates
            - NEVER use SELECT *. Use appropriate aggregations and LIMIT for sample data. But it depends on user question, make it eficient but still answer user question properly"""
    )
]
# multi = build_sql_agent_graph_dynamic(db_specs)

# # contoh query:
# print(multi.list_dbs())  # ['weather', 'sales', 'disaster']

# # tanya sesuatu, agent akan memilih tool DB yang tepat:
# ans = multi.query("Buat visualisasi data total sales kita per hari selama tahun 2015")
# print(ans)

class SmartRouter:
    """Router that uses LLM to determine which agent to use"""
    
    def __init__(self):
        self.llm = ChatOpenAI(
            model="gpt-4o-mini",
            temperature=0,
            openai_api_key=os.getenv("OPENAI_API_KEY"),
        )
        
        # Initialize agents
        self.sql_agent = build_sql_agent_graph_dynamic(db_specs)
        self.report_agent = ReportGeneratorAgent(self.sql_agent)
        self.scheduler_agent = SchedulingAgent()
        self.job_history_agent = JobHistoryAgent()
        
    def _looks_like_scheduler(self, text: str) -> bool:
        """
        Lightweight heuristic fallback when LLM is unsure or offline.
        Covers EN + ID common phrases.
        """
        patterns = [
            r"\b(schedule|scheduling|remind|reminder|cron)\b",
            r"\b(jadwal|jadwalkan|penjadwalan)\b",
            r"\b(list|tampilkan|lihat)\s+(task|tugas)\b",
            r"\b(hapus|delete|remove)\s+(task|tugas)\b",
            r"\b(task|tugas)\b.*\b(pending|completed|selesai|hari ini|minggu ini|besok)\b",
        ]
        text_l = text.lower()
        return any(re.search(p, text_l) for p in patterns)
    
    def route_query(self, user_query: str) -> str:
        """Route user query to appropriate agent"""

        # Router prompt now includes SCHEDULER_AGENT
        routing_prompt = f"""
            You are a smart router that determines which AI agent should handle a user query.

            Available agents:
            1) SQL_AGENT: For direct database queries, data analysis, creating charts/visualizations, specific data points from weather/sales/disaster databases.
            
            2) REPORT_AGENT: For generating comprehensive PDF reports, business reports, executive summaries, multi-section documents with charts and analysis.
            
            3) SCHEDULER_AGENT: For creating/listing/deleting scheduled tasks, reminders, cron jobs. Keywords: "schedule", "jadwalkan", "remind", "task", "tugas".
            
            4) JOB_HISTORY: For queries about background job execution, task logs, run history, job status, errors, performance metrics. Keywords: "history", "log", "run", "execution", "job", "task history", "error", "failed", "success", "when did", "how long", "status", "background", "riwayat", "histori", "gagal", "berhasil", "kapan jalan", "berapa lama".

            Available databases:
            - weather: Climate and environmental data (temperature, precipitation, air quality)
            - sales: Retail sales and e-commerce data (USA sales in USD, Amazon data in INR)  
            - disaster: US tornado events and disaster data

            User Query: "{user_query}"

            Routing Priority Rules:
            1. If asking about job/task execution history, logs, status, errors, runtime, "when did X run", "why did X fail" -> JOB_HISTORY
            2. If wanting to schedule/create/list/delete tasks or reminders -> SCHEDULER_AGENT
            3. If requesting comprehensive reports/documents (PDF, multi-section analysis) -> REPORT_AGENT
            4. If querying specific data points, charts, or analysis from databases -> SQL_AGENT
            5. If unclear, default to SQL_AGENT

            Examples:
            - "Show me job history" -> JOB_HISTORY
            - "Why did my report generation fail?" -> JOB_HISTORY  
            - "When was the last successful run?" -> JOB_HISTORY
            - "List all failed tasks" -> JOB_HISTORY
            - "Schedule a daily report" -> SCHEDULER_AGENT
            - "Create sales report" -> REPORT_AGENT
            - "Show me sales data" -> SQL_AGENT

            Respond with ONLY one of: SQL_AGENT, REPORT_AGENT, SCHEDULER_AGENT, JOB_HISTORY
            """


        agent_choice = "SQL_AGENT"
        try:
            response = self.llm.invoke(routing_prompt)
            agent_choice = response.content.strip().upper()
        except Exception as e:
            logger.warning(f"Router LLM failed: {e}. Falling back to heuristics.")

        # Validate + heuristic fallback
        valid = {"SQL_AGENT", "REPORT_AGENT", "SCHEDULER_AGENT", "JOB_HISTORY"}
        if agent_choice not in valid:
            if self._looks_like_scheduler(user_query):
                agent_choice = "SCHEDULER_AGENT"
            else:
                # try to infer report keywords
                if re.search(r"\b(report|laporan|summary|executive)\b", user_query, re.I):
                    agent_choice = "REPORT_AGENT"
                else:
                    agent_choice = "SQL_AGENT"

        logger.info(f"Routing query to: {agent_choice}")

        try:
            if agent_choice == "REPORT_AGENT":
                # Tetap seperti semula
                return self.report_agent.generate_report(user_query)

            elif agent_choice == "SCHEDULER_AGENT":
                # Pakai NL handler agar bisa: schedule/list/delete via user message
                result = self.scheduler_agent.handle_user_message(user_query)
                # Kembalikan JSON string supaya mudah dirender di UI chat
                return json.dumps(result, ensure_ascii=False, indent=2)
            
            elif agent_choice == "JOB_HISTORY":
                # Panggil JobHistoryAgent → lakukan vector search
                results = self.job_history_agent.search(user_query, k=5)
                if not results:
                    return "Tidak ada run yang relevan."
                lines = []
                for r in results:
                    lines.append(
                        f"- [{r['status'].upper()}] {r['task_name']} "
                        f"({r['started_at']} → {r['finished_at']}, "
                        f"{round(r['duration_s'] or 0, 2)}s)"
                    )
                return "Berikut run yang paling relevan:\n" + "\n".join(lines)
            # Default: SQL agent
            return self.sql_agent.query(user_query)

        except Exception as e:
            logger.error(f"Error in routed agent ({agent_choice}): {e}")
            # Last resort: SQL agent
            try:
                return self.sql_agent.query(user_query)
            except Exception as e2:
                logger.error(f"SQL agent also failed: {e2}")
                return "Sorry, something went wrong while processing your request."
    
    def list_databases(self) -> list:
        """List available databases"""
        return self.sql_agent.list_dbs()
    
    def get_database_schema(self) -> str:
        """Get schema information for all databases"""
        return self.sql_agent.get_schema_snapshot()
    
    def list_reports(self) -> list:
        """List generated reports"""
        return self.report_agent.list_reports()

# # Initialize the smart router
# router = SmartRouter()

# def main():
#     """Main function for testing and demonstration"""
#     print("=== Smart AI Router System ===")
#     print("Available databases:", router.list_databases())
#     print("\nExample queries:")
#     print("1. SQL Agent: 'Show me total sales by region for 2015'")
#     print("2. SQL Agent: 'Create a chart of weather trends'") 
#     print("3. Report Agent: 'Generate a comprehensive sales report for Q1 2015'")
#     print("4. Report Agent: 'Create a weather analysis report with charts'")
#     print("\n" + "="*50)
    
#     # Example queries for testing
#     example_queries = [
#         "Buat visualisasi data total sales kita per hari selama tahun 2015",
#         "Generate comprehensive sales performance report for 2015 with charts and analysis",
#         "Show me tornado statistics by state",
#         "Create a detailed weather analysis report for environmental impact assessment"
#     ]
    
#     for i, query in enumerate(example_queries, 1):
#         print(f"\n--- Example {i} ---")
#         print(f"Query: {query}")
#         try:
#             result = router.route_query(query)
#             print("Result:", result[:200] + "..." if len(result) > 200 else result)
#         except Exception as e:
#             print(f"Error: {e}")
#         print("-" * 50)

# if __name__ == "__main__":
#     # Example usage
#     print(router.list_databases())  # ['weather', 'sales', 'disaster']
    
#     # Test SQL Agent query
#     # print("\n=== SQL Agent Test ===")
#     # sql_result = router.route_query("Buat visualisasi data total sales kita per hari selama tahun 2015")
#     # print(sql_result)
    
#     # Test Report Agent query  
#     print("\n=== Report Agent Test ===")
#     report_result = router.route_query("Generate comprehensive sales performance report for April 2015 including charts and key insights")
#     print(report_result)
    
#     # List generated reports
#     print("\n=== Generated Reports ===")
#     reports = router.list_reports()
#     print("Available reports:", reports)
    
#     # Run main demo if needed
#     # main()
