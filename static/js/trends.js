// trends.js
document.addEventListener('DOMContentLoaded', function () {
    const trendData   = JSON.parse(document.getElementById('trend-data').textContent);
    const dbTab       = document.getElementById('dbTab');
    const dbTabContent= document.getElementById('dbTabContent');
    const dbNames     = Object.keys(trendData);
    const analysisCache = {};

    // Chart colors (match CSS vars)
    const CYAN   = '#38c9d8';
    const GRID   = 'rgba(255,255,255,0.06)';
    const TICK   = '#6a6f8a';

    // ── Sidebar toggle ───────────────────────────────────────────────
    const sidebar = document.getElementById('sidebar');
    const toggle  = document.getElementById('sidebarToggle');
    if (toggle && sidebar) {
        toggle.addEventListener('click', () => sidebar.classList.toggle('collapsed'));
    }

    // ── Empty state ──────────────────────────────────────────────────
    if (dbNames.length === 0) {
        if (!document.querySelector('.alert')) {
            dbTabContent.innerHTML =
                '<div class="placeholder-msg"><i class="bi bi-bar-chart" style="font-size:1.5rem;display:block;margin-bottom:.5rem;"></i>' +
                'No queries found that consistently averaged over 5 seconds in the last 7 days.</div>';
        }
        return;
    }

    // ── Build tabs ───────────────────────────────────────────────────
    dbNames.forEach((db, idx) => {
        const active = idx === 0;

        // Tab pill
        const li = document.createElement('li');
        li.className = 'nav-item';
        li.innerHTML = `<a class="nav-link${active ? ' active' : ''}" id="tab-${db}"
            data-bs-toggle="tab" href="#pane-${db}" role="tab">${db}</a>`;
        dbTab.appendChild(li);

        // Tab pane
        const pane = document.createElement('div');
        pane.className = `tab-pane fade${active ? ' show active' : ''}`;
        pane.id = `pane-${db}`;
        pane.role = 'tabpanel';
        pane.innerHTML = buildPaneHTML();
        dbTabContent.appendChild(pane);
    });

    function buildPaneHTML() {
        return `
        <div class="trend-card">
            <div class="trend-card-header">
                <h5>Query <span class="q-index">1</span> of <span class="q-total">0</span></h5>
                <div style="display:flex;gap:6px;">
                    <button class="trend-nav-btn prev-query" disabled>
                        <i class="bi bi-chevron-left"></i> Prev
                    </button>
                    <button class="trend-nav-btn next-query">
                        Next <i class="bi bi-chevron-right"></i>
                    </button>
                </div>
            </div>
            <div class="trend-card-body">

                <div style="margin-bottom:1rem;">
                    <div style="font-size:.7rem;text-transform:uppercase;letter-spacing:.05em;color:var(--text-muted);margin-bottom:.3rem;">SQL Text</div>
                    <pre class="sql-pre q-sql-text"></pre>
                </div>

                <div style="display:grid;grid-template-columns:1fr 280px;gap:1.25rem;align-items:start;">

                    <div>
                        <div style="font-size:.7rem;text-transform:uppercase;letter-spacing:.05em;color:var(--text-muted);margin-bottom:.5rem;">
                            Avg Execution Time Trend (seconds)
                        </div>
                        <div style="position:relative;height:220px;">
                            <canvas class="q-chart"></canvas>
                        </div>
                    </div>

                    <div>
                        <div style="font-size:.7rem;text-transform:uppercase;letter-spacing:.05em;color:var(--text-muted);margin-bottom:.5rem;">
                            Procedure
                        </div>
                        <div class="q-proc-name" style="margin-bottom:.75rem;"></div>
                        <div style="font-size:.7rem;text-transform:uppercase;letter-spacing:.05em;color:var(--text-muted);margin-bottom:.5rem;">
                            Statistics
                        </div>
                        <ul class="stats-list q-stats"></ul>
                        <button class="btn-analyze analyze-btn">
                            <i class="bi bi-robot"></i> Analyze with Gemini AI
                        </button>
                    </div>
                </div>

            </div>
        </div>
        <div class="analysis-container"></div>`;
    }

    // ── Render helpers ───────────────────────────────────────────────
    function showLoading(container) {
        container.innerHTML = `
            <div class="analysis-box">
                <div class="analysis-box-header">Gemini AI Analysis</div>
                <div class="analysis-box-body" style="display:flex;align-items:center;gap:10px;color:var(--text-muted);font-size:.875rem;">
                    <div class="dots"><span></span><span></span><span></span></div>
                    Analyzing with Gemini…
                </div>
            </div>`;
    }

    function renderAnalysis(container, html, title) {
        container.innerHTML = `
            <div class="analysis-box">
                <div class="analysis-box-header">${title}</div>
                <div class="analysis-box-body markdown-content">${html}</div>
            </div>`;
    }

    // ── Update query view ────────────────────────────────────────────
    function updateQueryView(db, idx) {
        const pane      = document.getElementById(`pane-${db}`);
        const queries   = trendData[db];
        const q         = queries[idx];
        const cacheKey  = `${db}-${idx}`;

        pane.querySelector('.q-index').textContent = idx + 1;
        pane.querySelector('.q-total').textContent = queries.length;
        pane.querySelector('.q-sql-text').textContent = q.query_sql_text;

        // Procedure name
        const procEl = pane.querySelector('.q-proc-name');
        if (q.procedure_name) {
            procEl.innerHTML = `<span style="
                display:inline-block;
                background:rgba(124,106,247,0.15);
                color:#a89cf7;
                border:1px solid rgba(124,106,247,0.3);
                border-radius:6px;
                padding:3px 10px;
                font-size:.82rem;
                font-weight:600;
                font-family:'Fira Code','Consolas',monospace;
            "><i class="bi bi-braces" style="margin-right:5px;"></i>${q.procedure_name}</span>`;
        } else {
            procEl.innerHTML = `<span style="
                display:inline-block;
                background:rgba(255,255,255,0.04);
                color:var(--text-muted);
                border:1px solid var(--border);
                border-radius:6px;
                padding:3px 10px;
                font-size:.82rem;
            ">Ad-hoc query</span>`;
        }

        // Stats
        const avgSec = (q.avg_duration_microseconds / 1e6).toFixed(3);
        const cpuSec = (q.avg_cpu_time_microseconds  / 1e6).toFixed(3);
        pane.querySelector('.q-stats').innerHTML = `
            <li><span class="stat-label">Total Executions</span><span class="stat-val">${q.total_executions}</span></li>
            <li><span class="stat-label">Avg Duration</span><span class="stat-val">${avgSec} s</span></li>
            <li><span class="stat-label">Avg CPU Time</span><span class="stat-val">${cpuSec} s</span></li>
            <li><span class="stat-label">Avg Logical Reads</span><span class="stat-val">${Math.round(q.avg_logical_reads).toLocaleString()}</span></li>
            <li><span class="stat-label">Avg Max Memory</span><span class="stat-val">${Math.round(q.avg_max_memory_kb).toLocaleString()} KB</span></li>`;

        // Nav buttons
        pane.querySelector('.prev-query').disabled = idx === 0;
        pane.querySelector('.next-query').disabled = idx >= queries.length - 1;

        // Analyze button data
        const analyzeBtn = pane.querySelector('.analyze-btn');
        analyzeBtn.dataset.sql      = q.query_sql_text;
        analyzeBtn.dataset.cacheKey = cacheKey;

        // Analysis cache
        const analysisContainer = pane.querySelector('.analysis-container');
        if (analysisCache[cacheKey]) {
            renderAnalysis(analysisContainer, analysisCache[cacheKey].html, analysisCache[cacheKey].title);
        } else {
            analysisContainer.innerHTML = `
                <div class="placeholder-msg">
                    Click "Analyze with Gemini AI" to get AI-powered insights on this query.
                </div>`;
        }

        // Chart
        const chartData = q.chart_data.data.map(d => parseFloat((d / 1e6).toFixed(3)));
        const ctx = pane.querySelector('.q-chart').getContext('2d');
        if (pane._chart) pane._chart.destroy();

        pane._chart = new Chart(ctx, {
            type: 'line',
            data: {
                labels: q.chart_data.labels,
                datasets: [{
                    label: 'Avg Duration (s)',
                    data: chartData,
                    borderColor: CYAN,
                    backgroundColor: 'rgba(56,201,216,0.1)',
                    borderWidth: 2,
                    pointRadius: 4,
                    pointBackgroundColor: CYAN,
                    fill: true,
                    tension: 0.3,
                }]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                plugins: {
                    legend: { labels: { color: TICK, font: { size: 11 } } }
                },
                scales: {
                    y: {
                        beginAtZero: true,
                        ticks:  { color: TICK, font: { size: 11 } },
                        grid:   { color: GRID }
                    },
                    x: {
                        ticks: { color: TICK, font: { size: 11 } },
                        grid:  { color: GRID }
                    }
                }
            }
        });
    }

    // ── Wire up events per pane ──────────────────────────────────────
    dbNames.forEach(db => {
        const pane = document.getElementById(`pane-${db}`);
        let currentIdx = 0;

        // Analyze button
        pane.querySelector('.analyze-btn').addEventListener('click', function () {
            const sql       = this.dataset.sql;
            const cacheKey  = this.dataset.cacheKey;
            const container = pane.querySelector('.analysis-container');

            if (analysisCache[cacheKey]) {
                renderAnalysis(container, analysisCache[cacheKey].html, analysisCache[cacheKey].title);
                return;
            }

            showLoading(container);

            $.ajax({
                url: '/api/analyze_from_trends',
                type: 'POST',
                data: { sql_query: sql },
                success(response) {
                    if (response.type === 'markdown' || response.type === 'text') {
                        const html = marked.parse(response.content || '');
                        analysisCache[cacheKey] = { html, title: response.title };
                        renderAnalysis(container, html, response.title);
                    } else {
                        const errHtml = `<div class="alert alert-danger">${response.message || 'Unknown error.'}</div>`;
                        renderAnalysis(container, errHtml, 'Analysis Failed');
                    }
                },
                error() {
                    renderAnalysis(
                        container,
                        '<div class="alert alert-danger">Network error — check server logs.</div>',
                        'Network Error'
                    );
                }
            });
        });

        // Navigation
        pane.querySelector('.next-query').addEventListener('click', () => {
            if (currentIdx < trendData[db].length - 1) {
                currentIdx++;
                updateQueryView(db, currentIdx);
            }
        });

        pane.querySelector('.prev-query').addEventListener('click', () => {
            if (currentIdx > 0) {
                currentIdx--;
                updateQueryView(db, currentIdx);
            }
        });

        // Initial render
        if (trendData[db]?.length > 0) {
            updateQueryView(db, 0);
        } else {
            pane.innerHTML = '<div class="placeholder-msg">No queries met the criteria for this database.</div>';
        }
    });

    // ── Resize charts on tab switch ──────────────────────────────────
    document.querySelectorAll('[data-bs-toggle="tab"]').forEach(el => {
        el.addEventListener('shown.bs.tab', () => {
            document.querySelectorAll('.tab-pane.active canvas').forEach(c => {
                const chart = Chart.getChart(c);
                if (chart) chart.resize();
            });
        });
    });
});