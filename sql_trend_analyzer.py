# sql_trend_analyzer.py
import pandas as pd
import pyodbc

def get_query_trends(server, user, password, databases):
    all_db_trends = {}

    if not databases:
        print("No databases provided for trend analysis.")
        return {}

    sql_query = """
    ;WITH DailyFilteredStats AS (
        SELECT
            q.query_id,
            rs.plan_id
        FROM sys.query_store_runtime_stats AS rs
        JOIN sys.query_store_plan AS p ON rs.plan_id = p.plan_id
        JOIN sys.query_store_query AS q ON p.query_id = q.query_id
        WHERE rs.last_execution_time >= DATEADD(day, -7, GETUTCDATE())
          AND q.is_internal_query = 0
        GROUP BY q.query_id, rs.plan_id
    ),
    ConsistentlySlowQueries AS (
        SELECT
            q.query_id
        FROM sys.query_store_runtime_stats rs
        JOIN sys.query_store_plan p ON rs.plan_id = p.plan_id
        JOIN sys.query_store_query q ON p.query_id = q.query_id
        WHERE rs.last_execution_time >= DATEADD(day, -7, GETUTCDATE())
        GROUP BY q.query_id
        HAVING
            MAX(rs.avg_duration) > 5000000
    )
    SELECT TOP 10
        qt.query_sql_text,
        OBJECT_NAME(q.object_id) AS procedure_name,
        SUM(rs.count_executions) AS total_executions,
        AVG(rs.avg_duration) AS avg_duration_microseconds,
        AVG(rs.avg_logical_io_reads) AS avg_logical_reads,
        AVG(rs.avg_cpu_time) AS avg_cpu_time_microseconds,
        AVG(rs.avg_query_max_used_memory) * 8 AS avg_max_memory_kb,
        STRING_AGG(CAST(CAST(rs.last_execution_time AS DATE) AS VARCHAR(10)), ',') WITHIN GROUP (ORDER BY rs.last_execution_time) AS execution_days,
        STRING_AGG(CAST(rs.avg_duration AS VARCHAR(50)), ',') WITHIN GROUP (ORDER BY rs.last_execution_time) AS daily_avg_durations
    FROM sys.query_store_runtime_stats AS rs
    JOIN sys.query_store_plan AS p ON rs.plan_id = p.plan_id
    JOIN sys.query_store_query AS q ON p.query_id = q.query_id
    JOIN sys.query_store_query_text AS qt ON q.query_text_id = qt.query_text_id
    WHERE q.query_id IN (SELECT query_id FROM ConsistentlySlowQueries)
      AND rs.last_execution_time >= DATEADD(day, -7, GETUTCDATE())
    GROUP BY
        qt.query_sql_text, q.object_id
    HAVING
        SUM(rs.count_executions) > 1 AND STDEV(rs.avg_duration) IS NOT NULL
    ORDER BY
        (STDEV(rs.avg_duration) / AVG(rs.avg_duration)) DESC;
    """

    for db_name in databases:
        try:
            conn_str = f'DRIVER={{ODBC Driver 17 for SQL Server}};SERVER={server};DATABASE={db_name};UID={user};PWD={password}'
            with pyodbc.connect(conn_str, timeout=15) as conn:
                df = pd.read_sql(sql_query, conn)

                query_list = []
                for _, row in df.iterrows():
                    durations = [float(d) for d in row['daily_avg_durations'].split(',') if d.strip()]
                    days      = [d for d in row['execution_days'].split(',') if d.strip()]
                    if not durations or not days:
                        continue

                    # procedure_name may be NULL — convert to None cleanly
                    proc_name = row['procedure_name']
                    if pd.isna(proc_name) or not str(proc_name).strip():
                        proc_name = None

                    query_list.append({
                        'query_sql_text':           row['query_sql_text'],
                        'procedure_name':           proc_name,
                        'total_executions':         row['total_executions'],
                        'avg_duration_microseconds':row['avg_duration_microseconds'],
                        'avg_logical_reads':        row['avg_logical_reads'],
                        'avg_cpu_time_microseconds':row['avg_cpu_time_microseconds'],
                        'avg_max_memory_kb':        row['avg_max_memory_kb'],
                        'chart_data': {'labels': days, 'data': durations}
                    })

                if query_list:
                    all_db_trends[db_name] = query_list

        except pyodbc.Error as ex:
            print(f"Database connection error for {db_name}: {ex}")
        except Exception as e:
            print(f"An error occurred while processing {db_name}: {e}")

    return all_db_trends