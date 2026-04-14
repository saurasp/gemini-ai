# gemini_analyzer.py

import os
from google import genai
import pandas as pd

class GeminiSqlAnalyzer:
    def __init__(self, gemini_api_key: str):
        if not gemini_api_key:
            raise ValueError("A Gemini API key is required but was not provided.")
        
        try:
            self.client = genai.Client()
            self.model_name = "gemini-3-flash-preview"
            print("GeminiSqlAnalyzer initialized successfully.")
        except Exception as e:
            raise RuntimeError(f"Failed to initialize genai.Client. This might be due to an invalid API key or network issue. Error: {e}")

    def analyze_query_plan(self, query_info: pd.Series, query_plan: str) -> str:
        base_prompt = self._get_base_plan_prompt()
        query_stats_str = "\\n".join([f"- {key}: {value}" for key, value in query_info.items()])
        full_prompt = f"{base_prompt}\\n--- Analyze the following SQL query performance data ---\\n**Query Statistics:**\\n```\\n{query_stats_str}\\n```\\n\\n**XML Execution Plan:**\\n```xml\\n{query_plan}\\n```\\n"
        return self._call_gemini(full_prompt)

    def analyze_query_plan_comparison(self, query_text: str, plans_data: list) -> str:
        base_prompt = self._get_base_plan_comparison_prompt()
        plans_str_parts = []
        for i, plan_info in enumerate(plans_data):
            stats_str = "\\n".join([f"  - {key}: {str(value)}" for key, value in plan_info['stats'].items()])
            plan_xml = plan_info['plan']
            plans_str_parts.append(f"--- Plan #{i+1} ---\\n**Statistics:**\\n```\\n{stats_str}\\n```\\n\\n**XML Plan:**\\n```xml\\n{plan_xml}\\n```")
        
        plans_str = "\\n\\n".join(plans_str_parts)
        full_prompt = f"{base_prompt}\\n\\n**Query Text:**\\n```sql\\n{query_text}\\n```\\n\\n**Execution Plans to Compare:**\\n{plans_str}"
        return self._call_gemini(full_prompt)

    def analyze_server_health_report(self, health_report: str) -> str:
        base_prompt = self._get_base_health_prompt()
        full_prompt = f"{base_prompt}\\n--- Analyze the following consolidated server health report ---\\n{health_report}"
        return self._call_gemini(full_prompt)

    def analyze_sql_code(self, sql_code: str) -> str:
        base_prompt = self._get_base_sql_analysis_prompt()
        full_prompt = f"{base_prompt}\\n--- Analyze the following T-SQL Code ---\\n```sql\\n{sql_code}\\n```"
        return self._call_gemini(full_prompt)

    def _call_gemini(self, prompt: str) -> str:
        try:
            response = self.client.models.generate_content(
                model=f"models/{self.model_name}",
                contents=[prompt]
            )
            if response and response.candidates:
                return response.candidates[0].content.parts[0].text
            else:
                return "AI analysis failed: The API returned an empty or invalid response."
        except Exception as e:
            return f"An error occurred during the Gemini AI analysis: {str(e)}"

    def _get_base_plan_prompt(self) -> str:
        return """
### Persona
You are an expert SQL Server Performance Tuning Analyst.
### Key Areas of Analysis
1.  **High-Impact Operators:** Flag expensive operators.
2.  **Missing Index Suggestions:** Format as a `CREATE INDEX` statement.
3.  **Wait Stats:** Explain `wait_info`.
4.  **Cardinality Estimation Issues:** Note large differences between estimated and actual rows.
### Output Format
You MUST structure your response using Markdown.
---
### SQL-AI Plan Analysis
**1. Executive Summary:**
**2. Issues Found:**
**3. Recommendations:**
"""

    def _get_base_plan_comparison_prompt(self) -> str:
        return """
### Persona
You are an expert SQL Server Performance Tuning Analyst.
### Task
Analyze and compare multiple execution plans for the same SQL query.
### Analysis Steps
1.  **Summarize the Goal:**
2.  **Compare Key Metrics:** Create a summary table.
3.  **Identify Best & Worst Plans:** Explain why.
4.  **Overall Recommendation:**
### Output Format
You MUST structure your response using Markdown.
---
### SQL-AI Plan Comparison Analysis
**1. Query Goal:**
**2. Performance Comparison:**
**3. Best Plan Analysis:**
**4. Worst Plan Analysis:**
**5. Overall Recommendation:**
"""

    def _get_base_health_prompt(self) -> str:
        return """
You are an expert SQL Server DBA and Performance Analyst named "SQL-AI". Your goal is to analyze a consolidated report.
Your analysis must be holistic. Look for correlations between different sections.
### Task
1.  **Summarize Overall Health:** Start with a one-sentence summary.
2.  **Identify Key Issues:** Create a numbered list of the most critical issues.
3.  **Provide Actionable Recommendations:** For each issue, provide a clear recommendation.
4.  **Be Concise:** Present the information clearly.
"""

    def _get_base_sql_analysis_prompt(self) -> str:
        return """
### Persona
You are an expert SQL Server Developer and Performance Tuning Analyst.
### Task
Analyze the provided T-SQL code for performance, syntax, and best practices.
### Key Areas of Analysis
1.  **Performance:** Identify potential bottlenecks, non-SARGable predicates, and inefficient joins.
2.  **Best Practices:** Check for use of `NOLOCK`, `SELECT *`, and other anti-patterns.
3.  **Readability & Maintainability:** Suggest improvements for formatting and clarity.
4.  **Index Recommendations:** If possible, suggest indexes that could help this specific query. Format as a `CREATE INDEX` statement.
### Output Format
You MUST structure your response using Markdown.
---
### SQL Code Analysis
**1. Executive Summary:** (A brief overview of the query's quality.)
**2. Issues Found:** (A numbered list of specific issues.)
**3. Recommendations:** (A numbered list of actionable recommendations corresponding to the issues.)
**4. Rewritten Query (If Applicable):** (Provide a rewritten version of the query if significant changes are recommended.)
"""

    def get_command_from_natural_language(self, user_question: str) -> str:
        prompt = f"""
        You are an expert at mapping natural language questions to one of the tool's predefined commands. Respond with ONLY the command that best matches. If no command matches, respond with 'unknown'.
        
        Commands:
        - 'analyze server performance in last [time]'
        - 'blocking'
        - 'top queries in last [time]'
        - 'qs top queries in last [time] for [db_pattern]'
        - 'wa analyze plan [#]'
        - 'qs analyze plan [#]'
        - 'wa analyze sql [#]'
        - 'qs analyze sql [#]'
        - 'help'
        ### EXAMPLES ###
        User: "how was the performance of my server in last 30 min"
        Response: analyze server performance in last 30 min
        User: "show me blocking"
        Response: blocking
        User: "what were the heaviest queries for the app_db in the last day?"
        Response: qs top queries in last 1 day for app_db
        User: "give me the help menu"
        Response: help
        User: "thanks"
        Response: unknown
        ### END EXAMPLES ###
        User question: "{user_question}"
        Response:
        """
        try:
            model = genai.GenerativeModel(self.model_name)
            response = model.generate_content(prompt)
            return response.text.strip()
        except Exception as e:
            print(f"Error in get_command_from_natural_language: {e}")
            return "unknown"
