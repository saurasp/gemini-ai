# sql_performance_analyzer.py
import pandas as pd
import pyodbc
from gemini_analyzer import GeminiSqlAnalyzer
import warnings
from datetime import datetime, timedelta
import fnmatch
import time

warnings.simplefilter(action='ignore', category=FutureWarning)

class SqlQueries:
    """A centralized place for all T-SQL queries."""
    GET_DATE = "SELECT GETDATE() as current_server_time;"
    GET_UTC_DATE = "SELECT GETUTCDATE() as utc_time;"
    GET_LOCAL_DATE = "SELECT GETDATE() as local_time;"
    LIST_DATABASES = "SELECT name FROM sys.databases WHERE state = 0 AND name NOT IN ('master', 'tempdb', 'model', 'msdb');"
    CHECK_QS_STATUS = "SELECT is_query_store_on FROM sys.databases WHERE name = ?;"
    SQL_CPU_USAGE = "SELECT SUM(total_cpu_usage_ms) AS total_sql_cpu_ms FROM sys.dm_os_schedulers WHERE status = 'VISIBLE ONLINE';"
    CPU_COUNT = "SELECT COUNT(*) AS cpu_count FROM sys.dm_os_schedulers WHERE status = 'VISIBLE ONLINE';"
    MEMORY_KPIS = """
    SELECT
        (SELECT cntr_value FROM sys.dm_os_performance_counters WHERE object_name LIKE '%Buffer Manager%' AND counter_name = 'Page life expectancy') AS PageLifeExpectancy,
        (SELECT COUNT(*) FROM sys.dm_exec_query_memory_grants) AS OutstandingMemoryGrants,
        (SELECT COUNT(*) FROM sys.dm_exec_query_memory_grants WHERE grant_time IS NULL) AS PendingMemoryGrants,
        (SELECT total_physical_memory_kb / 1024.0 / 1024.0 FROM sys.dm_os_sys_memory) AS TotalServerMemoryGB,
        (SELECT CAST(value_in_use AS INT) / 1024.0 FROM sys.configurations WHERE name = 'max server memory (MB)') AS SQLMaxMemoryGB;
    """
    RUNNING_AGENT_JOBS = """
    SELECT
        j.name AS JobName,
        ja.start_execution_date AS StartTime,
        DATEDIFF(MINUTE, ja.start_execution_date, GETDATE()) AS RunningDurationMinutes,
        (SELECT AVG(run_duration) FROM msdb.dbo.sysjobhistory WHERE job_id = j.job_id) AS AvgRunDurationMinutes
    FROM msdb.dbo.sysjobactivity ja
    LEFT JOIN msdb.dbo.sysjobs j ON ja.job_id = j.job_id
    WHERE ja.session_id = (SELECT MAX(session_id) FROM msdb.dbo.syssessions)
    AND ja.start_execution_date IS NOT NULL
    AND ja.stop_execution_date IS NULL;
    """
    BLOCKING_SESSIONS = "SELECT DB_NAME(req.database_id) AS database_name, req.blocking_session_id,req.session_id AS blocked_session_id,blocking_text.text AS blocking_query,blocked_text.text AS blocked_query,req.wait_time AS wait_duration_ms,req.wait_type FROM sys.dm_exec_requests AS req INNER JOIN sys.dm_exec_connections AS conn ON conn.session_id = req.blocking_session_id CROSS APPLY sys.dm_exec_sql_text(req.sql_handle) AS blocked_text CROSS APPLY sys.dm_exec_sql_text(conn.most_recent_sql_handle) AS blocking_text WHERE req.blocking_session_id <> 0"
    LONG_OPEN_TRANSACTIONS = "SELECT s.session_id, t.transaction_begin_time, DATEDIFF(minute, t.transaction_begin_time, GETDATE()) AS open_transaction_minutes, st.text AS last_sql_text FROM sys.dm_tran_session_transactions AS stt JOIN sys.dm_tran_active_transactions AS t ON stt.transaction_id = t.transaction_id JOIN sys.dm_exec_sessions AS s ON stt.session_id = s.session_id LEFT JOIN sys.dm_exec_connections AS c ON s.session_id = c.session_id OUTER APPLY sys.dm_exec_sql_text(c.most_recent_sql_handle) AS st WHERE s.is_user_process = 1 AND DATEDIFF(minute, t.transaction_begin_time, GETDATE()) > 5 ORDER BY open_transaction_minutes DESC;"
    HISTORICAL_WHO_IS_ACTIVE = """
    WITH LatestSessionActivity AS (
        SELECT
            [dd hh:mm:ss.mss] as duration, session_id, database_name,
            start_time, sql_text, sql_command, login_name, wait_info,
            tran_log_writes, CPU, CPU_delta, reads, reads_delta, writes,
            Writes_delta, blocking_session_id, physical_reads, physical_io,
            query_plan, collection_time,
            ROW_NUMBER() OVER(PARTITION BY session_id, start_time ORDER BY collection_time DESC) AS rn
        FROM DSToolKit.dbo.WhoisActive WHERE collection_time BETWEEN ? AND ? AND database_name LIKE ?
    ) SELECT * FROM LatestSessionActivity WHERE rn = 1 ORDER BY collection_time DESC;
    """
    QUERYSTORE_ANALYSIS = """
    SET NOCOUNT ON;
    DECLARE @StartTime datetime2 = ?;
    DECLARE @EndTime datetime2 = ?;
    DECLARE @TopN int = 50;
    
    ;WITH AggregatedQueryStats AS (
        SELECT
            q.query_id, p.plan_id, qt.query_sql_text,
            TRY_CONVERT(XML, p.query_plan) AS query_plan_xml,
            SUM(rs.count_executions) AS total_executions,
            SUM(rs.count_executions * rs.avg_duration) / 1000.0 AS total_duration_ms,
            AVG(rs.avg_duration) / 1000.0 AS avg_duration_ms,
            MAX(rs.max_duration) / 1000.0 AS max_duration_ms,
            SUM(rs.count_executions * rs.avg_cpu_time) / 1000.0 AS total_cpu_time_ms,
            AVG(rs.avg_cpu_time) / 1000.0 AS avg_cpu_time_ms,
            MAX(rs.max_cpu_time) / 1000.0 AS max_cpu_time_ms,
            SUM(rs.count_executions * rs.avg_logical_io_reads) AS total_logical_reads,
            AVG(rs.avg_logical_io_reads) AS avg_logical_reads,
            SUM(rs.count_executions * rs.avg_physical_io_reads) AS total_physical_reads,
            SUM(rs.count_executions * rs.avg_query_max_used_memory) * 8 AS total_memory_kb
        FROM sys.query_store_runtime_stats AS rs
        JOIN sys.query_store_plan AS p ON p.plan_id = rs.plan_id
        JOIN sys.query_store_query AS q ON q.query_id = p.query_id
        JOIN sys.query_store_query_text AS qt ON qt.query_text_id = q.query_text_id
        WHERE rs.last_execution_time BETWEEN @StartTime AND @EndTime
        GROUP BY q.query_id, p.plan_id, qt.query_sql_text, p.query_plan
    )
    SELECT TOP (@TopN)
        ROW_NUMBER() OVER (ORDER BY aqs.total_cpu_time_ms DESC) AS cpu_rank,
        aqs.query_id, aqs.plan_id, aqs.query_sql_text,
        aqs.total_executions,
        CONVERT(DECIMAL(18,2), aqs.total_cpu_time_ms) AS total_cpu_time_ms,
        CONVERT(DECIMAL(18,2), aqs.avg_cpu_time_ms) AS avg_cpu_time_ms,
        CONVERT(DECIMAL(18,2), aqs.total_duration_ms) AS total_duration_ms,
        CONVERT(DECIMAL(18,2), aqs.avg_duration_ms) AS avg_duration_ms,
        aqs.total_logical_reads, aqs.avg_logical_reads, aqs.total_physical_reads,
        aqs.total_memory_kb, aqs.query_plan_xml
    FROM AggregatedQueryStats AS aqs
    ORDER BY aqs.total_cpu_time_ms DESC;
    """
    SERVER_RESOURCES = "SELECT (SELECT total_physical_memory_kb / 1024.0 FROM sys.dm_os_sys_memory) AS Total_Server_Memory_MB, (SELECT available_physical_memory_kb / 1024.0 FROM sys.dm_os_sys_memory) AS Available_Server_Memory_MB, (SELECT physical_memory_in_use_kb / 1024.0 FROM sys.dm_os_process_memory) AS SQL_Process_Memory_In_Use_MB"
    SQL_MEMORY_GRANTS = "SELECT session_id, wait_time_ms, grant_time, requested_memory_kb, granted_memory_kb, (CASE WHEN grant_time IS NULL THEN 'Pending' ELSE 'Granted' END) as status FROM sys.dm_exec_query_memory_grants;"

class SQLPerformanceAgent:
    def __init__(self, gemini_analyzer: GeminiSqlAnalyzer, server: str, user: str, password: str, db_pattern: str):
        self.gemini_analyzer = gemini_analyzer; self.server = server; self.user = user; self.password = password
        self.db_pattern = db_pattern; self.whoisactive_df = pd.DataFrame()
        self.querystore_df = pd.DataFrame()
        self.querystore_summary_df = pd.DataFrame()
        self.toolkit_db = "DSToolKit"
        self.time_offset = self._sync_server_time()
        self.connection_ok = self.time_offset is not None
        # --- THIS IS THE ONLY ADDITION TO YOUR FILE ---
        # It calls the agent's own method to find and store the databases.
        self.databases = self._get_matching_databases(self.db_pattern)
        # --- END OF ADDITION ---

    def _get_connection_string(self, database: str) -> str:
        return f"DRIVER={{ODBC Driver 17 for SQL Server}};SERVER={self.server};DATABASE={database};UID={self.user};PWD={self.password}"

    def _sync_server_time(self):
        try:
            local_time_before_call = datetime.now()
            df = self._execute_query(SqlQueries.GET_DATE, self.toolkit_db)
            if 'error' in df.columns:
                print(f"DEBUG: Could not sync time. Error: {df['error'].iloc[0]}")
                return None
            server_time = pd.to_datetime(df['current_server_time'].iloc[0])
            local_time_after_call = datetime.now()
            latency = (local_time_after_call - local_time_before_call) / 2
            effective_local_time = local_time_before_call + latency
            offset = server_time - effective_local_time
            print(f"DEBUG: Time sync successful. Server is ahead of local time by: {offset}")
            return offset
        except Exception as e:
            print(f"DEBUG: Time sync failed. Error: {e}")
            return None

    def _execute_query(self, query: str, database: str, params=None) -> pd.DataFrame:
        print(f"DEBUG: Executing query on DB '{database}' with params: {params}")
        try:
            with pyodbc.connect(self._get_connection_string(database), timeout=10) as conn:
                return pd.read_sql_query(query, conn, params=params)
        except Exception as e:
            return pd.DataFrame([{"error": str(e)}])

    def _get_matching_databases(self, pattern: str) -> list:
        all_dbs_df = self._execute_query(SqlQueries.LIST_DATABASES, database='master')
        if all_dbs_df.empty or 'error' in all_dbs_df.columns:
            print("DEBUG: Could not list databases.")
            return []
        db_list = all_dbs_df['name'].tolist()
        fnmatch_pattern = pattern.replace('%', '*').replace('_', '?')
        lower_pattern = fnmatch_pattern.lower()
        matching_dbs = [db for db in db_list if fnmatch.fnmatch(db.lower(), lower_pattern)]
        print(f"DEBUG: SQL Pattern '{pattern}' matched: {matching_dbs}")
        return matching_dbs

    def is_ready(self) -> bool:
        # Modified to check for toolkit connection AND if any target databases were found
        return self.connection_ok and self.databases

    def get_average_sql_cpu(self):
        try:
            cpu_count_df = self._execute_query(SqlQueries.CPU_COUNT, 'master')
            if 'error' in cpu_count_df.columns: return pd.DataFrame(), f"Could not get CPU Count: {cpu_count_df['error'].iloc[0]}"
            cpu_count = cpu_count_df['cpu_count'].iloc[0]
            df1 = self._execute_query(SqlQueries.SQL_CPU_USAGE, 'master')
            if 'error' in df1.columns: return pd.DataFrame(), f"Could not get CPU Usage: {df1['error'].iloc[0]}"
            time.sleep(3)
            df2 = self._execute_query(SqlQueries.SQL_CPU_USAGE, 'master')
            if 'error' in df2.columns: return pd.DataFrame(), f"Could not get CPU Usage on second attempt: {df2['error'].iloc[0]}"
            cpu_ms_delta = df2['total_sql_cpu_ms'].iloc[0] - df1['total_sql_cpu_ms'].iloc[0]
            sql_cpu_percent = (cpu_ms_delta / (3000.0 * cpu_count)) * 100
            return pd.DataFrame([{"AvgSQLCPU": sql_cpu_percent}]), ""
        except Exception as e:
            return pd.DataFrame(), f"Error calculating CPU: {e}"

    def get_startup_memory_kpis(self):
        return "Memory KPIs", self._execute_query(SqlQueries.MEMORY_KPIS, 'master'), ""

    def get_running_agent_jobs(self):
        return "Running Agent Jobs", self._execute_query(SqlQueries.RUNNING_AGENT_JOBS, 'msdb'), ""

    def get_blocking_sessions(self): 
        return "Blocking Sessions (current)", self._execute_query(SqlQueries.BLOCKING_SESSIONS, 'master'), ""

    def get_long_open_transactions(self): 
        return "Long-Running Open Transactions (current)", self._execute_query(SqlQueries.LONG_OPEN_TRANSACTIONS, 'master'), ""

    def get_server_resources(self): 
        return "Overall Server Resources", self._execute_query(SqlQueries.SERVER_RESOURCES, 'master'), ""

    def get_sql_memory_grants(self): 
        return "SQL Memory Grants (Pending & Granted)", self._execute_query(SqlQueries.SQL_MEMORY_GRANTS, 'master'), ""

    def run_whoisactive_historical(self, start_time, end_time):
        debug_info = f"WhoIsActive query time range (Server Local): {start_time.strftime('%Y-%m-%d %H:%M:%S')} to {end_time.strftime('%Y-%m-%d %H:%M:%S')}"
        df = self._execute_query(SqlQueries.HISTORICAL_WHO_IS_ACTIVE, self.toolkit_db, params=[start_time, end_time, '%'])
        if df.empty or 'error' in df.columns: self.whoisactive_df = pd.DataFrame()
        else:
            df_numbered = df.reset_index(drop=True).reset_index().rename(columns={'index': 'query_number'})
            df_numbered['query_number'] += 1; self.whoisactive_df = df_numbered.copy()
        title = f"Top Queries (WhoIsActive) - All Databases"
        return title, self.whoisactive_df, debug_info

    def run_querystore_analysis(self, start_time, end_time, pattern):
        matching_dbs = self._get_matching_databases(pattern)
        if not matching_dbs:
            return f"No online databases found matching pattern '{pattern}'", pd.DataFrame(), ""
        all_dfs = []
        error_log = []
        debug_log = [f"Initial server time range for analysis: {start_time.strftime('%Y-%m-%d %H:%M:%S')} to {end_time.strftime('%Y-%m-%d %H:%M:%S')}"]
        for db_name in matching_dbs:
            try:
                qs_status_df = self._execute_query(SqlQueries.CHECK_QS_STATUS, db_name, params=[db_name])
                if qs_status_df.empty or 'error' in qs_status_df.columns or not qs_status_df.iloc[0]['is_query_store_on']:
                    status_reason = "Query Store is not enabled."
                    debug_log.append(f"-> Skipped '{db_name}': {status_reason}")
                    continue
                utc_df = self._execute_query(SqlQueries.GET_UTC_DATE, db_name)
                local_df = self._execute_query(SqlQueries.GET_LOCAL_DATE, db_name)
                if 'error' in utc_df.columns or 'error' in local_df.columns:
                    debug_log.append(f"-> Skipped '{db_name}': Could not determine UTC offset.")
                    continue
                utc_time = pd.to_datetime(utc_df['utc_time'].iloc[0])
                local_time = pd.to_datetime(local_df['local_time'].iloc[0])
                utc_offset = local_time - utc_time
                utc_start = start_time - utc_offset
                utc_end = end_time - utc_offset
                df = self._execute_query(SqlQueries.QUERYSTORE_ANALYSIS, db_name, params=[utc_start, utc_end])
                if not df.empty and 'error' not in df.columns:
                    df['database_name'] = db_name
                    all_dfs.append(df)
            except Exception as e:
                error_log.append(f"Database '{db_name}': An unexpected error occurred: {e}")
                continue
        final_debug_info = "\\n".join(debug_log)
        if not all_dfs:
            return "Query Store Analysis Failed", pd.DataFrame([{"error": "No Query Store data was found for any matching databases."}]), final_debug_info
        self.querystore_df = pd.concat(all_dfs, ignore_index=True)
        summary = self.querystore_df.groupby(['database_name', 'query_id']).agg(
            total_executions=('total_executions', 'sum'),
            total_cpu_time_ms=('total_cpu_time_ms', 'sum'),
            avg_duration_ms=('avg_duration_ms', 'mean'),
            total_logical_reads=('total_logical_reads', 'sum'),
            plans_captured=('plan_id', 'count'),
            sql_text=('query_sql_text', 'first')
        ).sort_values(by='total_cpu_time_ms', ascending=False).reset_index()
        summary = summary.reset_index().rename(columns={'index': 'query_number'}); summary['query_number'] += 1
        self.querystore_summary_df = summary.copy()
        title = f"Top Queries (Query Store) for '{pattern}'"
        return title, self.querystore_summary_df, final_debug_info

    def get_details_for_query(self, query_number: int, detail_type: str):
        if self.whoisactive_df.empty: return "No WhoIsActive data available. Please run a 'top queries' command first."
        if not (query_number in self.whoisactive_df['query_number'].values): return f"Error: Query #{query_number} not found."
        column_map = {"sql": "sql_text", "command": "sql_command", "plan": "query_plan"}
        column = column_map.get(detail_type)
        if not column: return f"Invalid detail type '{detail_type}'."
        result = self.whoisactive_df.loc[self.whoisactive_df['query_number'] == query_number, column].iloc[0]
        return result

    def get_details_for_querystore_query(self, query_number: int, detail_type: str):
        if self.querystore_summary_df.empty: return "No Query Store data available. Please run a 'qs top queries' command first."
        if not (query_number in self.querystore_summary_df['query_number'].values): return f"Error: Query #{query_number} not found in Query Store results."
        row = self.querystore_summary_df[self.querystore_summary_df['query_number'] == query_number].iloc[0]
        query_id, db_name = row['query_id'], row['database_name']
        query_details = self.querystore_df[(self.querystore_df['query_id'] == query_id) & (self.querystore_df['database_name'] == db_name)]
        if detail_type == 'sql': return query_details['query_sql_text'].iloc[0]
        if detail_type == 'plan': return query_details['query_plan_xml'].iloc[0]
        return f"Invalid detail type '{detail_type}'."
        
    def analyze_specific_plan(self, query_number: int, source: str = 'wa') -> str:
        plan, query_info = None, None
        if source == 'wa':
            if self.whoisactive_df.empty: return f"No WhoIsActive data. Run 'top queries' first."
            if not (query_number in self.whoisactive_df['query_number'].values): return f"Cannot find WhoIsActive query {query_number}."
            query_info = self.whoisactive_df.loc[self.whoisactive_df['query_number'] == query_number].iloc[0]
            plan = query_info.get('query_plan')
            if pd.isna(plan) or not str(plan).strip():
                return f"### Analysis Skipped\n**Reason:** An execution plan was not captured for WhoIsActive query #{query_number}."
        elif source == 'qs':
            if self.querystore_summary_df.empty: return f"No Query Store data. Run 'qs top queries' first."
            if not (query_number in self.querystore_summary_df['query_number'].values): return f"Cannot find Query Store query {query_number}."
            row = self.querystore_summary_df[self.querystore_summary_df['query_number'] == query_number].iloc[0]
            query_id, db_name = row['query_id'], row['database_name']
            query_info = self.querystore_df[(self.querystore_df['query_id'] == query_id) & (self.querystore_df['database_name'] == db_name)].iloc[0]
            plan = query_info.get('query_plan_xml')
            if pd.isna(plan) or not str(plan).strip():
                return f"### Analysis Skipped\n**Reason:** An execution plan was not captured for Query Store query #{query_number}."
        else: return "Invalid analysis source."
        
        return self.gemini_analyzer.analyze_query_plan(query_info, str(plan))

    def analyze_specific_query_code(self, query_number: int, source: str) -> str:
        if source == 'wa':
            sql_code = self.get_details_for_query(query_number, 'sql')
        else: #qs
            sql_code = self.get_details_for_querystore_query(query_number, 'sql')
        if pd.isna(sql_code) or not str(sql_code).strip():
            return f"### Analysis Skipped\n**Reason:** The SQL text for query #{query_number} is not available."
        return self.gemini_analyzer.analyze_sql_code(str(sql_code))

    def analyze_querystore_plan_comparison(self, query_number: int) -> str:
        if not (query_number in self.querystore_summary_df['query_number'].values): return f"Error: Query #{query_number} not found."
        row = self.querystore_summary_df[self.querystore_summary_df['query_number'] == query_number].iloc[0]
        plans_df = self.querystore_df[(self.querystore_df['query_id'] == row['query_id']) & (self.querystore_df['database_name'] == row['database_name'])]
        if len(plans_df) < 2: return f"Query #{query_number} has only one plan. Cannot compare."
        query_text = plans_df['query_sql_text'].iloc[0]
        plans_data = [{'plan': r['query_plan_xml'], 'stats': r.drop(['query_id', 'plan_id', 'query_sql_text', 'query_plan_xml', 'database_name'])} for _, r in plans_df.iterrows()]
        return self.gemini_analyzer.analyze_query_plan_comparison(query_text, plans_data)

    def run_comprehensive_server_analysis(self, start_time, end_time):
        report_parts = []
        for name, df, _ in [self.get_blocking_sessions(), self.get_long_open_transactions(), self.get_server_resources(), self.get_sql_memory_grants()]:
            report_parts.append(f"--- {name} ---\n{df.to_string(index=False)}\n")
        title, top_queries_df, _ = self.run_whoisactive_historical(start_time, end_time)
        if not top_queries_df.empty:
            summary_cols = [c for c in top_queries_df.columns if c not in ['query_plan', 'sql_text', 'sql_command']]
            report_parts.append(f"--- {title} ---\n{top_queries_df[summary_cols].to_string(index=False)}\n")
        qs_title, qs_summary_df, _ = self.run_querystore_analysis(start_time, end_time, self.db_pattern)
        if not qs_summary_df.empty and 'error' not in qs_summary_df.columns:
                report_parts.append(f"--- {qs_title} ---\n{qs_summary_df.to_string(index=False)}\n")
        full_report = "\\n".join(report_parts)
        return self.gemini_analyzer.analyze_server_health_report(full_report)
