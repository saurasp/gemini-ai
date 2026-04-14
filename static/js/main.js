// main.js
document.addEventListener('DOMContentLoaded', () => {
    const form         = document.getElementById('input-form');
    const input        = document.getElementById('input-box');
    const outputWindow = document.getElementById('output-window');
    const submitBtn    = document.getElementById('submit-button');
    const clearBtn     = document.getElementById('clearBtn');
    const sidebar      = document.getElementById('sidebar');
    const sidebarToggle= document.getElementById('sidebarToggle');

    // Guard — if critical elements missing, log and stop
    if (!form || !input || !outputWindow || !submitBtn) {
        console.error('SQL-AI: Critical DOM elements missing:', {form, input, outputWindow, submitBtn});
        return;
    }

    // ── Sidebar toggle ──────────────────────────────────────────────
    if (sidebarToggle && sidebar) {
        sidebarToggle.addEventListener('click', () => sidebar.classList.toggle('collapsed'));
    }

    // ── Clear chat ──────────────────────────────────────────────────
    if (clearBtn) {
        clearBtn.addEventListener('click', () => { outputWindow.innerHTML = ''; });
    }

    // ── Scroll helper ───────────────────────────────────────────────
    const scrollToBottom = () => {
        outputWindow.scrollTop = outputWindow.scrollHeight;
    };

    // ── Add message ─────────────────────────────────────────────────
    const addMessage = (html, type, extraClass = '') => {
        const div = document.createElement('div');
        div.classList.add('message', type);
        if (extraClass) div.classList.add(extraClass);
        if (type === 'user-message') {
            div.textContent = html;
        } else {
            div.innerHTML = html;
        }
        outputWindow.appendChild(div);
        scrollToBottom();
        return div;
    };

    // ── Loading indicator ───────────────────────────────────────────
    let loadingEl = null;
    const showLoading = () => {
        submitBtn.disabled = true;
        submitBtn.innerHTML = '<span class="spinner-border spinner-border-sm"></span>';
        loadingEl = document.createElement('div');
        loadingEl.className = 'message loading-bubble';
        loadingEl.innerHTML = `
            <div class="dots">
                <span></span><span></span><span></span>
            </div>
            <span>Gemini is analyzing…</span>`;
        outputWindow.appendChild(loadingEl);
        scrollToBottom();
    };

    const hideLoading = () => {
        submitBtn.disabled = false;
        submitBtn.innerHTML = '<i class="bi bi-send-fill"></i>';
        if (loadingEl) { loadingEl.remove(); loadingEl = null; }
    };

    // ── Wrap table HTML in a scrollable wrapper ──────────────────────
    const wrapTable = (tableHtml) =>
        `<div class="table-wrap">${tableHtml}</div>`;

    // ── Render response ──────────────────────────────────────────────
    const renderResponse = (data) => {
        if (!data || !data.type) {
            addMessage(
                `<div class="message-title">Error</div><p>Invalid response format from server.</p>`,
                'ai-message', 'msg-error'
            );
            return;
        }

        if (data.type === 'error') {
            addMessage(
                `<div class="message-title">Error</div><p>${data.message}</p>`,
                'ai-message', 'msg-error'
            );
            return;
        }

        if (data.type === 'dataframe') {
            let html = `<div class="message-title">${data.title}</div>`;
            html += wrapTable(data.content);
            if (data.usage_msg) {
                html += `<p class="usage-hint"><i class="bi bi-lightbulb"></i> ${data.usage_msg}</p>`;
            }
            if (data.debug) {
                html += `<p class="usage-hint" style="color:var(--text-dim);margin-top:4px;">
                    <i class="bi bi-bug"></i> ${data.debug}</p>`;
            }
            addMessage(html, 'ai-message');
            return;
        }

        if (data.type === 'codeblock') {
            const escaped = data.content
                .replace(/&/g, '&amp;')
                .replace(/</g, '&lt;')
                .replace(/>/g, '&gt;');
            addMessage(
                `<div class="message-title">${data.title}</div>
                 <pre class="codeblock-pre">${escaped}</pre>`,
                'ai-message'
            );
            return;
        }

        if (data.type === 'markdown' || data.type === 'text') {
            const rendered = marked.parse(data.content || '');
            let html = '';
            if (data.title) html += `<div class="message-title">${data.title}</div>`;
            html += `<div class="markdown-content">${rendered}</div>`;
            addMessage(html, 'ai-message');
            return;
        }

        addMessage(
            `<div class="message-title" style="color:var(--amber)">Unhandled Response</div>
             <pre class="codeblock-pre">${JSON.stringify(data, null, 2)}</pre>`,
            'ai-message'
        );
    };

    // ── Submit ───────────────────────────────────────────────────────
    form.addEventListener('submit', async (e) => {
        e.preventDefault();
        const command = input.value.trim();
        if (!command) return;

        addMessage(command, 'user-message');
        input.value = '';
        showLoading();

        try {
            const res = await fetch('/api/command', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ command }),
            });
            const data = await res.json();
            if (!res.ok) throw new Error(data.message || `Server error: ${res.status}`);
            renderResponse(data);
        } catch (err) {
            renderResponse({ type: 'error', message: `Request failed: ${err.message}` });
        } finally {
            hideLoading();
            input.focus();
        }
    });

    // ── Enter key shortcut ───────────────────────────────────────────
    input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            form.dispatchEvent(new Event('submit'));
        }
    });

    // ── Startup KPIs ─────────────────────────────────────────────────
    const fetchStartupKpis = async () => {
        showLoading();
        try {
            const res = await fetch('/api/startup-kpis');
            if (!res.ok) throw new Error(`Server returned ${res.status}`);
            const data = await res.json();

            if (data.kpis?.length) {
                let html = `<div class="message-title">
                    <i class="bi bi-heart-pulse"></i> Server Health Snapshot
                </div><ul class="kpi-list">`;
                data.kpis.forEach(k => {
                    html += `<li class="kpi-item">${k}</li>`;
                });
                html += '</ul>';
                addMessage(html, 'ai-message');
            }

            if (data.jobs_html) {
                addMessage(
                    `<div class="message-title">
                        <i class="bi bi-gear-wide-connected"></i> ${data.jobs_title}
                    </div>${wrapTable(data.jobs_html)}`,
                    'ai-message'
                );
            }

            if (data.help_text) {
                const rendered = marked.parse(data.help_text);
                addMessage(
                    `<div class="message-title">
                        <i class="bi bi-question-circle"></i> Available Commands
                    </div><div class="markdown-content">${rendered}</div>`,
                    'ai-message'
                );
            }
        } catch (err) {
            addMessage(
                `<div class="message-title">Error</div>
                 <p>Could not fetch startup KPIs: ${err.message}</p>`,
                'ai-message', 'msg-error'
            );
        } finally {
            hideLoading();
        }
    };

    console.log('SQL-AI: main.js loaded, calling fetchStartupKpis...');
    fetchStartupKpis();
});