# app.py
import os
import sys
import re
import pandas as pd
import dateparser
import uuid
import json
from datetime import datetime, timedelta
from dotenv import load_dotenv
from flask import Flask, render_template, request, jsonify, session, redirect, url_for, flash
from sql_performance_analyzer import SQLPerformanceAgent 
from gemini_analyzer import GeminiSqlAnalyzer
from sql_trend_analyzer import get_query_trends

load_dotenv()

CONFIG = {
    "GEMINI_API_KEY": os.getenv("GEMINI_API_KEY"),
    "DB_USER": os.getenv("DB_USER"),
    "DB_PASSWORD": os.getenv("DB_PASSWORD"),
}
os.environ['GOOGLE_API_KEY'] = CONFIG["GEMINI_API_KEY"]
api_key = os.environ.get('GOOGLE_API_KEY')

if not all(CONFIG.values()):
    print("FATAL ERROR: Please ensure GEMINI_API_KEY, DB_USER, and DB_PASSWORD are set in your .env file.")
    sys.exit(1)

app = Flask(__name__)
app.secret_key = os.urandom(24)
agent_cache = {}

HELP_TEXT = """
### --- SQL-AI Agent Help ---
You can ask me to analyze SQL Server performance. Here are some examples:
#### Global Analysis:
- `analyze server performance in last 30 min`
- `blocking`
- `Open Tran`
#### WhoIsActive (Historical from DSToolKit):
- `top queries in last 15 min`
- `active queries between 10:00 and 10:30`
- `wa sql <#>` (Shows the SQL text)
- `wa command <#>` (Shows the command text)
- `wa plan <#>` (Shows the XML plan)
- `wa analyze plan <#>` (Sends the plan to Gemini AI for analysis)
- `wa analyze sql <#>` (Sends the SQL code to Gemini AI for analysis)
#### Query Store (Per-Database Analysis):
- `qs top queries in last 1 hour for <db_pattern>`
- `qs sql <#>` (Shows the SQL text)
- `qs plan <#>` (Shows the XML plan)
- `qs analyze plan <#>` (Sends the plan to Gemini AI for analysis)
- `qs analyze sql <#>` (Sends the SQL code to Gemini AI for analysis)
- `qs compare <#> plans` (Sends ALL captured plans for a query for a comparison analysis)
"""

def get_agents():
    user_id = session.get('user_id')
    return agent_cache.get(user_id)

def parse_time_window(text):
    local_end_time = datetime.now()
    local_start_time = None
    if match := re.search(r"last\s+(\d+)\s+(min|hour|day)s?", text, re.I):
        value, unit_text = int(match.group(1)), match.group(2).lower()
        time_unit_key = {'min': 'minutes', 'hour': 'hours', 'day': 'days'}.get(unit_text, 'minutes')
        delta_args = {time_unit_key: value}
        local_start_time = local_end_time - timedelta(**delta_args)
    elif match := re.search(r"between\s+(.+)\s+and\s+(.+)", text, re.I):
        local_start_time, local_end_time = dateparser.parse(match.group(1)), dateparser.parse(match.group(2))
    return (local_start_time, local_end_time) if local_start_time else (None, None)

def format_dataframe_response(title, df, debug_info=""):
    response = {"type": "dataframe", "title": title, "debug": debug_info}
    if df is None or df.empty:
        return {"content": "<p>No results found.</p>", "usage_msg": "", **response}
    if "error" in df.columns:
        return {"type": "error", "message": f"An error occurred: {df['error'].iloc[0]}"}
    usage_msg = "Follow-up with: `qs sql <#>`, `qs analyze plan <#>`, etc." if "Query Store" in title else "Follow-up with: `wa sql <#>`, `wa command <#>`, `wa plan <#>`, `wa analyze plan <#>`, or `wa analyze sql <#>"
    summary_cols = [c for c in df.columns if c not in ['query_plan', 'sql_text', 'sql_command']]
    return {"content": df[summary_cols].to_html(classes="table table-sm table-bordered table-striped", border=0, index=False), "usage_msg": usage_msg, **response}

@app.route('/')
def root():
    return redirect(url_for('login'))

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        server, pattern = request.form.get('server'), request.form.get('pattern')
        try:
            gemini_analyzer = GeminiSqlAnalyzer(gemini_api_key=CONFIG["GEMINI_API_KEY"])
            sql_agent = SQLPerformanceAgent(gemini_analyzer, server, CONFIG["DB_USER"], CONFIG["DB_PASSWORD"], pattern)
            if not sql_agent.is_ready():
                raise ConnectionError("Connection failed. Check server/credentials and ensure DSToolKit DB and target databases are accessible.")
            user_id = str(uuid.uuid4())
            session.update({'user_id': user_id, 'server': server, 'pattern': pattern})
            agent_cache[user_id] = (sql_agent, gemini_analyzer)
            flash("Connection successful!", "success")
            return redirect(url_for('chat_interface'))
        except Exception as e:
            flash(f"Connection Failed: {e}", "danger")
            return redirect(url_for('login'))
    return render_template('login.html')

@app.route('/chat')
def chat_interface():
    if not get_agents():
        return redirect(url_for('login'))
    return render_template('index.html', server=session['server'], pattern=session['pattern'])

@app.route('/trends')
def trends():
    agents = get_agents()
    if not agents:
        flash('Session expired. Please log in again.', 'warning')
        return redirect(url_for('login'))
    
    sql_agent, _ = agents
    
    try:
        trend_data = get_query_trends(
            sql_agent.server, 
            sql_agent.user, 
            sql_agent.password, 
            sql_agent.databases
        )
        
        if "error" in trend_data:
             flash(f'An error occurred while fetching query trends: {trend_data["error"]}', 'danger')
             trend_data = {}
        elif not trend_data:
            flash('No query trend data found for the specified server and database pattern.', 'info')

    except Exception as e:
        flash(f'A critical error occurred while fetching query trends: {e}', 'danger')
        trend_data = {}
        
    return render_template('trends.html', trend_data_json=json.dumps(trend_data))

@app.route('/logout')
def logout():
    user_id = session.pop('user_id', None)
    if user_id in agent_cache:
        del agent_cache[user_id]
    session.clear()
    flash("You have been disconnected.", "info")
    return redirect(url_for('login'))

@app.route('/api/startup-kpis', methods=['GET'])
def get_startup_kpis():
    agents = get_agents()
    if not agents: 
        return jsonify({"error": "User not authenticated"}), 401
    sql_agent, _ = agents
    kpis = []
    cpu_df, cpu_error = sql_agent.get_average_sql_cpu()
    kpis.append(f"- Avg SQL CPU: <span class='text-danger'>{cpu_error}</span>" if cpu_error else f"- Avg SQL CPU (3s): <strong>{cpu_df['AvgSQLCPU'].iloc[0]:.2f}%</strong>")
    _, mem_df, _ = sql_agent.get_startup_memory_kpis()
    if mem_df.empty or 'error' in mem_df.columns:
        kpis.append("<span class='text-danger'>Could not fetch Memory KPIs.</span>")
    else:
        mem = mem_df.iloc[0]
        kpis.extend([
            f"- Page Life Expectancy: <strong>{mem.get('PageLifeExpectancy', 'N/A')}s</strong>",
            f"- Memory Grants (Out/Pend): <strong>{mem.get('OutstandingMemoryGrants', 'N/A')} / {mem.get('PendingMemoryGrants', 'N/A')}</strong>",
        ])
    jobs_title, jobs_df, _ = sql_agent.get_running_agent_jobs()
    jobs_html = jobs_df.to_html(classes="table table-sm table-bordered table-striped", border=0, index=False) if not jobs_df.empty and 'error' not in jobs_df.columns else "<p>No agent jobs are currently running.</p>"
    return jsonify({"kpis": kpis, "jobs_title": jobs_title, "jobs_html": jobs_html, "help_text": HELP_TEXT})

def process_command_logic(command_text, sql_agent, gemini_analyzer, is_rerun=False):
    lower_text = command_text.lower()
    
    if lower_text == 'help':
        return jsonify({"type": "markdown", "content": HELP_TEXT})
    elif any(w in lower_text for w in ["block", "locking"]):
        title, df, debug_info = sql_agent.get_blocking_sessions()
        return jsonify(format_dataframe_response(title, df, debug_info))
    elif any(w in lower_text for w in ["long tran", "open tran"]):
        title, df, debug_info = sql_agent.get_long_open_transactions()
        return jsonify(format_dataframe_response(title, df, debug_info))
    elif lower_text.startswith("wa "):
        try:
            if 'analyze sql' in lower_text:
                query_num = int(re.search(r'analyze\s+sql\s+(\d+)', lower_text).group(1))
                return jsonify({"type": "markdown", "content": sql_agent.analyze_specific_query_code(query_num, 'wa'), "title": f"Gemini SQL Analysis (WA #{query_num})"})
            elif 'analyze plan' in lower_text:
                query_num = int(re.search(r'analyze\s+plan\s+(\d+)', lower_text).group(1))
                return jsonify({"type": "markdown", "content": sql_agent.analyze_specific_plan(query_num, 'wa'), "title": f"Gemini Plan Analysis (WA #{query_num})"})
            parts = lower_text.split()
            content = sql_agent.get_details_for_query(int(parts[2]), parts[1])
            if pd.isna(content):
                content = f"Data for '{parts[1]}' is not available for this query."
            return jsonify({"type": "codeblock", "content": str(content), "title": f"WhoIsActive #{parts[2]}: {parts[1]}"})
        except (IndexError, ValueError, AttributeError):
            return jsonify({"type": "error", "message": "Invalid 'wa' format. Check arguments."})
    elif lower_text.startswith("qs "):
        try:
            if "top queries" in lower_text:
                start_time, end_time = parse_time_window(lower_text)
                if not start_time: return jsonify({"type": "error", "message": "Please specify a time window."})
                pattern_match = re.search(r'for\s+([a-zA-Z0-9\_%]+)', lower_text)
                pattern = pattern_match.group(1) if pattern_match else sql_agent.db_pattern
                title, df, dbg = sql_agent.run_querystore_analysis(start_time + sql_agent.time_offset, end_time + sql_agent.time_offset, pattern)
                return jsonify(format_dataframe_response(title, df, dbg))
            elif 'compare' in lower_text:
                query_num = int(re.search(r'compare\s+(\d+)', lower_text).group(1))
                return jsonify({"type": "markdown", "content": sql_agent.analyze_querystore_plan_comparison(query_num), "title": f"Gemini Comparison (QS #{query_num})"})
            elif 'analyze sql' in lower_text:
                query_num = int(re.search(r'analyze\s+sql\s+(\d+)', lower_text).group(1))
                return jsonify({"type": "markdown", "content": sql_agent.analyze_specific_query_code(query_num, 'qs'), "title": f"Gemini SQL Analysis (QS #{query_num})"})
            elif 'analyze plan' in lower_text:
                query_num = int(re.search(r'analyze\s+plan\s+(\d+)', lower_text).group(1))
                return jsonify({"type": "markdown", "content": sql_agent.analyze_specific_plan(query_num, 'qs'), "title": f"Gemini Plan Analysis (QS #{query_num})"})
            parts = lower_text.split()
            content = sql_agent.get_details_for_querystore_query(int(parts[2]), parts[1])
            if pd.isna(content):
                content = f"Data for '{parts[1]}' is not available for this query."
            return jsonify({"type": "codeblock", "content": str(content), "title": f"Query Store #{parts[2]}: {parts[1]}"})
        except (IndexError, ValueError, AttributeError) as e:
            return jsonify({"type": "error", "message": f"Invalid 'qs' format. Error: {e}"})
    elif "top queries" in lower_text or "active" in lower_text:
        start_time, end_time = parse_time_window(lower_text)
        if not start_time: return jsonify({"type": "error", "message": "Please specify a time window."})
        title, df, dbg = sql_agent.run_whoisactive_historical(start_time + sql_agent.time_offset, end_time + sql_agent.time_offset)
        return jsonify(format_dataframe_response(title, df, dbg))
    elif "server" in lower_text and "performance" in lower_text:
        start_time, end_time = parse_time_window(lower_text)
        if not start_time: return jsonify({"type": "error", "message": "Please specify a time window."})
        analysis = sql_agent.run_comprehensive_server_analysis(start_time + sql_agent.time_offset, end_time + sql_agent.time_offset)
        return jsonify({"type": "markdown", "content": analysis, "title": "Comprehensive Server Analysis"})
    else:
        if not is_rerun:
            mapped_command = gemini_analyzer.get_command_from_natural_language(command_text)
            if mapped_command and mapped_command.lower() != 'unknown':
                return process_command_logic(mapped_command, sql_agent, gemini_analyzer, is_rerun=True)
        return jsonify({"type": "error", "message": "Unknown command. Try 'help'."})

@app.route('/api/command', methods=['POST'])
def handle_command():
    agents = get_agents()
    if not agents:
        return jsonify({"type": "error", "message": "Session expired. Please refresh and log in again."}), 401
    
    command_text = request.json.get('command', '')
    if not command_text:
        return jsonify({"type": "error", "message": "Empty command received."})
    
    return process_command_logic(command_text, agents[0], agents[1])

@app.route('/api/analyze_from_trends', methods=['POST'])
def analyze_from_trends():
    agents = get_agents()
    if not agents:
        return jsonify({"type": "error", "message": "Session expired."}), 401

    sql_query = request.form.get('sql_query')
    if not sql_query:
        return jsonify({"type": "error", "message": "No SQL query provided."}), 400

    _, gemini_analyzer = agents
    try:
        # --- THIS IS THE FIX ---
        # Changed analyze_sql_query to analyze_sql_code to match the actual method name in your classes.
        analysis = gemini_analyzer.analyze_sql_code(sql_query)
        # --- END OF FIX ---
        return jsonify({"type": "markdown", "content": analysis, "title": "Gemini SQL Analysis"})
    except Exception as e:
        # This will now correctly catch errors from the analysis and report them.
        print(f"ERROR in /api/analyze_from_trends: {e}")
        return jsonify({"type": "error", "message": f"Error during Gemini analysis: {e}"}), 500

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5014, debug=True)
