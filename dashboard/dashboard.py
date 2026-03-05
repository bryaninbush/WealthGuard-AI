"""
dashboard.py
------------
FinPlan Agent 控制台
執行方式：python dashboard/dashboard.py
瀏覽器開啟：http://localhost:5000
"""

import json
import os
from pathlib import Path
from datetime import datetime
from flask import Flask, jsonify, request, render_template_string

app = Flask(__name__)

BASE_DIR    = Path(__file__).parent.parent
TASKS_DIR   = BASE_DIR / "workspace" / "tasks"
STATUS_DIR  = BASE_DIR / "workspace" / "status"
LOG_DIR     = BASE_DIR / "workspace" / "logs"
ERRORS_DIR  = LOG_DIR / "errors"
RESULTS_DIR = BASE_DIR / "workspace" / "results"
HUMAN_DIR   = BASE_DIR / "workspace" / "human_input"

for d in [TASKS_DIR, STATUS_DIR, LOG_DIR, ERRORS_DIR, RESULTS_DIR, HUMAN_DIR]:
    d.mkdir(parents=True, exist_ok=True)

# ── HTML ──────────────────────────────────────────────────────────────────────
HTML = """<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>FinPlan Ops</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Space+Mono:ital,wght@0,400;0,700;1,400&family=Noto+Sans+TC:wght@300;400;500&display=swap" rel="stylesheet">
<style>
  :root {
    --bg:       #0a0a0f;
    --surface:  #111118;
    --border:   #1e1e2e;
    --accent:   #7c6af7;
    --accent2:  #4fffb0;
    --warn:     #ff9f43;
    --danger:   #ff5e7e;
    --text:     #e2e2f0;
    --muted:    #5a5a7a;
    --mono:     'Space Mono', monospace;
    --sans:     'Noto Sans TC', sans-serif;
  }
  * { margin:0; padding:0; box-sizing:border-box; }
  body {
    background: var(--bg);
    color: var(--text);
    font-family: var(--sans);
    font-size: 13px;
    line-height: 1.6;
    min-height: 100vh;
  }

  /* ── Header ── */
  header {
    border-bottom: 1px solid var(--border);
    padding: 16px 28px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    position: sticky;
    top: 0;
    background: rgba(10,10,15,0.95);
    backdrop-filter: blur(12px);
    z-index: 100;
  }
  .logo {
    font-family: var(--mono);
    font-size: 14px;
    font-weight: 700;
    letter-spacing: 0.12em;
    color: var(--accent2);
  }
  .logo span { color: var(--muted); font-weight: 400; }
  .header-right {
    display: flex;
    align-items: center;
    gap: 16px;
  }
  .pulse {
    width: 7px; height: 7px;
    border-radius: 50%;
    background: var(--accent2);
    animation: pulse 2s infinite;
  }
  @keyframes pulse {
    0%, 100% { opacity: 1; transform: scale(1); }
    50%       { opacity: 0.4; transform: scale(0.8); }
  }
  .last-update {
    font-family: var(--mono);
    font-size: 11px;
    color: var(--muted);
  }

  /* ── Layout ── */
  main {
    display: grid;
    grid-template-columns: 1fr 1fr;
    grid-template-rows: auto auto auto;
    gap: 1px;
    background: var(--border);
    min-height: calc(100vh - 57px);
  }
  section {
    background: var(--surface);
    padding: 22px 24px;
  }
  .full-width { grid-column: 1 / -1; }

  /* ── Section headers ── */
  .section-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 16px;
  }
  .section-title {
    font-family: var(--mono);
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 0.18em;
    text-transform: uppercase;
    color: var(--muted);
  }
  .count-badge {
    font-family: var(--mono);
    font-size: 10px;
    padding: 2px 8px;
    border-radius: 10px;
    background: var(--border);
    color: var(--muted);
  }
  .count-badge.warn  { background: rgba(255,159,67,0.15); color: var(--warn); }
  .count-badge.danger { background: rgba(255,94,126,0.15); color: var(--danger); }
  .count-badge.ok    { background: rgba(79,255,176,0.12); color: var(--accent2); }

  /* ── Agent status cards ── */
  .agent-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(160px, 1fr));
    gap: 10px;
  }
  .agent-card {
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 12px 14px;
    position: relative;
    overflow: hidden;
  }
  .agent-card::before {
    content: '';
    position: absolute;
    top: 0; left: 0; right: 0;
    height: 2px;
  }
  .agent-card.idle::before   { background: var(--accent2); }
  .agent-card.running::before { background: var(--accent); animation: shimmer 1.5s infinite; }
  .agent-card.error::before  { background: var(--danger); }
  .agent-card.unknown::before { background: var(--muted); }
  .agent-card.stopped::before { background: var(--muted); }
  .agent-status.stopped { color: var(--muted); }
  .stop-btn {
    font-family: var(--mono);
    font-size: 10px;
    padding: 3px 8px;
    border-radius: 3px;
    border: 1px solid var(--border);
    background: transparent;
    color: var(--muted);
    cursor: pointer;
    margin-top: 8px;
    width: 100%;
    transition: all 0.15s;
  }
  .stop-btn:hover:not(:disabled) { border-color: var(--danger); color: var(--danger); }
  .stop-btn:disabled { opacity: 0.5; cursor: not-allowed; }
  .agent-restart-hint {
    font-family: var(--mono);
    font-size: 10px;
    color: var(--muted);
    margin-top: 8px;
    line-height: 1.5;
  }
  @keyframes shimmer {
    0%, 100% { opacity: 1; }
    50% { opacity: 0.4; }
  }
  .agent-name {
    font-family: var(--mono);
    font-size: 11px;
    font-weight: 700;
    color: var(--text);
    margin-bottom: 4px;
  }
  .agent-status {
    font-size: 11px;
    font-weight: 500;
  }
  .agent-status.idle    { color: var(--accent2); }
  .agent-status.running { color: var(--accent); }
  .agent-status.error   { color: var(--danger); }
  .agent-status.unknown { color: var(--muted); }
  .agent-task {
    font-size: 11px;
    color: var(--muted);
    margin-top: 4px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .agent-time {
    font-family: var(--mono);
    font-size: 10px;
    color: var(--muted);
    margin-top: 6px;
  }

  /* ── Task list ── */
  .task-list { display: flex; flex-direction: column; gap: 8px; }
  .task-item {
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 11px 14px;
    display: grid;
    grid-template-columns: auto 1fr auto;
    gap: 10px;
    align-items: start;
  }
  .task-item:hover { border-color: var(--accent); }
  .task-priority {
    font-family: var(--mono);
    font-size: 9px;
    font-weight: 700;
    letter-spacing: 0.1em;
    padding: 2px 6px;
    border-radius: 3px;
    margin-top: 1px;
  }
  .task-priority.high   { background: rgba(255,94,126,0.18); color: var(--danger); }
  .task-priority.medium { background: rgba(124,106,247,0.18); color: var(--accent); }
  .task-priority.low    { background: rgba(90,90,122,0.18); color: var(--muted); }
  .task-notes {
    font-size: 12px;
    color: var(--text);
    line-height: 1.5;
  }
  .task-meta {
    font-family: var(--mono);
    font-size: 10px;
    color: var(--muted);
    white-space: nowrap;
    text-align: right;
  }
  .task-assignee {
    font-size: 11px;
    color: var(--muted);
    margin-top: 3px;
  }
  .task-assignee em {
    font-style: normal;
    color: var(--accent);
    font-family: var(--mono);
  }

  /* ── Error reports ── */
  .error-list { display: flex; flex-direction: column; gap: 8px; }
  .error-item {
    border: 1px solid rgba(255,94,126,0.25);
    border-radius: 6px;
    padding: 11px 14px;
    background: rgba(255,94,126,0.04);
  }
  .error-type {
    font-family: var(--mono);
    font-size: 10px;
    font-weight: 700;
    color: var(--danger);
    letter-spacing: 0.1em;
    margin-bottom: 4px;
  }
  .error-msg {
    font-size: 12px;
    color: var(--text);
    margin-bottom: 6px;
  }
  .error-suggestion {
    font-size: 11px;
    color: var(--warn);
  }
  .error-suggestion::before { content: '→ '; }
  .error-meta {
    font-family: var(--mono);
    font-size: 10px;
    color: var(--muted);
    margin-top: 6px;
    display: flex;
    gap: 12px;
  }

  /* ── Human input ── */
  .input-area-wrapper {
    display: flex;
    flex-direction: column;
    gap: 12px;
  }
  .recipient-row {
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
  }
  .recipient-btn {
    font-family: var(--mono);
    font-size: 11px;
    padding: 5px 12px;
    border-radius: 4px;
    border: 1px solid var(--border);
    background: transparent;
    color: var(--muted);
    cursor: pointer;
    transition: all 0.15s;
  }
  .recipient-btn:hover,
  .recipient-btn.active {
    border-color: var(--accent);
    color: var(--accent);
    background: rgba(124,106,247,0.1);
  }
  .recipient-btn.active-all {
    border-color: var(--accent2);
    color: var(--accent2);
    background: rgba(79,255,176,0.08);
  }
  textarea {
    width: 100%;
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: 6px;
    color: var(--text);
    font-family: var(--sans);
    font-size: 13px;
    padding: 12px 14px;
    resize: vertical;
    min-height: 90px;
    outline: none;
    transition: border-color 0.15s;
  }
  textarea:focus { border-color: var(--accent); }
  textarea::placeholder { color: var(--muted); }
  .send-row {
    display: flex;
    justify-content: space-between;
    align-items: center;
  }
  .input-hint {
    font-size: 11px;
    color: var(--muted);
  }
  .send-btn {
    font-family: var(--mono);
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.1em;
    padding: 8px 20px;
    border-radius: 4px;
    border: none;
    background: var(--accent);
    color: #fff;
    cursor: pointer;
    transition: all 0.15s;
  }
  .send-btn:hover { background: #9585fa; transform: translateY(-1px); }
  .send-btn:active { transform: translateY(0); }

  /* ── Human input history ── */
  .input-history {
    display: flex;
    flex-direction: column;
    gap: 8px;
    max-height: 280px;
    overflow-y: auto;
  }
  .input-history::-webkit-scrollbar { width: 4px; }
  .input-history::-webkit-scrollbar-track { background: transparent; }
  .input-history::-webkit-scrollbar-thumb { background: var(--border); border-radius: 2px; }
  .history-item {
    border-left: 2px solid var(--accent);
    padding: 8px 12px;
    background: rgba(124,106,247,0.05);
    border-radius: 0 4px 4px 0;
  }
  .history-item .h-meta {
    font-family: var(--mono);
    font-size: 10px;
    color: var(--muted);
    margin-bottom: 4px;
  }
  .history-item .h-to {
    color: var(--accent);
  }
  .history-item .h-content {
    font-size: 12px;
    color: var(--text);
    line-height: 1.5;
  }
  .history-item.processed {
    border-left-color: var(--muted);
    opacity: 0.45;
  }
  .mark-done-btn {
    font-family: var(--mono);
    font-size: 10px;
    padding: 2px 8px;
    border-radius: 3px;
    border: 1px solid var(--border);
    background: transparent;
    color: var(--muted);
    cursor: pointer;
    white-space: nowrap;
    flex-shrink: 0;
    transition: all 0.15s;
  }
  .mark-done-btn:hover { border-color: var(--danger); color: var(--danger); }
  .complete-btn {
    font-family: var(--mono);
    font-size: 10px;
    padding: 2px 8px;
    border-radius: 3px;
    border: 1px solid var(--border);
    background: transparent;
    color: var(--muted);
    cursor: pointer;
    white-space: nowrap;
    flex-shrink: 0;
    transition: all 0.15s;
  }
  .complete-btn:hover { border-color: var(--accent2); color: var(--accent2); }

  /* ── Recent results ── */
  .result-list { display: flex; flex-direction: column; gap: 6px; }
  .result-item {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 8px 12px;
    border: 1px solid var(--border);
    border-radius: 5px;
    font-size: 12px;
  }
  .result-name {
    font-family: var(--mono);
    font-size: 11px;
    color: var(--accent2);
  }
  .result-status {
    font-size: 11px;
    padding: 2px 8px;
    border-radius: 10px;
  }
  .result-status.pending { background: rgba(255,159,67,0.15); color: var(--warn); }
  .result-status.done    { background: rgba(79,255,176,0.12); color: var(--accent2); }

  /* ── Empty state ── */
  .empty {
    color: var(--muted);
    font-size: 12px;
    padding: 16px 0;
    text-align: center;
    font-family: var(--mono);
  }

  /* ── Toast ── */
  .toast {
    position: fixed;
    bottom: 24px;
    right: 24px;
    background: var(--accent2);
    color: #0a0f0a;
    font-family: var(--mono);
    font-size: 12px;
    font-weight: 700;
    padding: 10px 18px;
    border-radius: 6px;
    transform: translateY(80px);
    opacity: 0;
    transition: all 0.25s;
    z-index: 999;
  }
  .toast.show { transform: translateY(0); opacity: 1; }
</style>
</head>
<body>

<header>
  <div class="logo">FINPLAN<span>_OPS</span></div>
  <div class="header-right">
    <div class="pulse"></div>
    <div class="last-update" id="lastUpdate">—</div>
  </div>
</header>

<main>

  <!-- Agent Status -->
  <section>
    <div class="section-header">
      <div class="section-title">Agent Status</div>
      <div class="count-badge" id="agentCount">—</div>
    </div>
    <div class="agent-grid" id="agentGrid">
      <div class="empty">載入中...</div>
    </div>
  </section>

  <!-- Recent Results -->
  <section>
    <div class="section-header">
      <div class="section-title">Recent Results</div>
      <div class="count-badge" id="resultCount">—</div>
    </div>
    <div class="result-list" id="resultList">
      <div class="empty">尚無結果</div>
    </div>
  </section>

  <!-- Pending Tasks -->
  <section>
    <div class="section-header">
      <div class="section-title">Pending Tasks</div>
      <div class="count-badge warn" id="taskCount">—</div>
    </div>
    <div class="task-list" id="taskList">
      <div class="empty">沒有待辦任務</div>
    </div>
  </section>

  <!-- Bug Reports -->
  <section>
    <div class="section-header">
      <div class="section-title">Bug Reports</div>
      <div class="count-badge danger" id="errorCount">—</div>
    </div>
    <div class="error-list" id="errorList">
      <div class="empty">沒有錯誤報告</div>
    </div>
  </section>

  <!-- Human Input -->
  <section>
    <div class="section-header">
      <div class="section-title">你的指令 / 意見</div>
      <div class="input-hint" style="font-size:11px;color:var(--muted)">agents 會在下次執行前讀取</div>
    </div>
    <div class="input-area-wrapper">
      <div class="recipient-row" id="recipientRow">
        <button class="recipient-btn active-all" data-to="all" onclick="selectRecipient(this)">@ 全體</button>
        <button class="recipient-btn" data-to="orchestrator" onclick="selectRecipient(this)">@ orchestrator</button>
        <button class="recipient-btn" data-to="data_agent" onclick="selectRecipient(this)">@ data_agent</button>
        <button class="recipient-btn" data-to="pm_agent" onclick="selectRecipient(this)">@ pm_agent</button>
        <button class="recipient-btn" data-to="claude" onclick="selectRecipient(this)">@ claude</button>
      </div>
      <textarea id="humanInput" placeholder="輸入你的意見、問題、或指令...&#10;&#10;例如：&#10;「data_agent 的 INVALID_JSON 錯誤，我懷疑是 Gemini 2.5 的 thinking 輸出沒有被清乾淨，請確認 clean_output() 是否有處理第一個 { 之前的文字」&#10;「請暫停所有任務，等我確認 schema 設計」"></textarea>
      <div class="send-row">
        <span class="input-hint">儲存至 workspace/human_input/，自動帶時間戳記</span>
        <button class="send-btn" onclick="sendInput()">SEND →</button>
      </div>
    </div>
  </section>

  <!-- Human Input History -->
  <section>
    <div class="section-header">
      <div class="section-title">你說過的話</div>
      <div class="count-badge" id="historyCount">—</div>
    </div>
    <div class="input-history" id="inputHistory">
      <div class="empty">尚無記錄</div>
    </div>
  </section>

</main>

<div class="toast" id="toast"></div>

<script>
let selectedRecipient = 'all';

function selectRecipient(btn) {
  document.querySelectorAll('.recipient-btn').forEach(b => {
    b.classList.remove('active', 'active-all');
  });
  selectedRecipient = btn.dataset.to;
  if (selectedRecipient === 'all') {
    btn.classList.add('active-all');
  } else {
    btn.classList.add('active');
  }
}

function showToast(msg, duration = 2500) {
  const t = document.getElementById('toast');
  t.textContent = msg;
  t.classList.add('show');
  setTimeout(() => t.classList.remove('show'), duration);
}

function timeAgo(isoString) {
  if (!isoString) return '—';
  const diff = (Date.now() - new Date(isoString)) / 1000;
  if (diff < 60)  return `${Math.floor(diff)}s ago`;
  if (diff < 3600) return `${Math.floor(diff/60)}m ago`;
  return `${Math.floor(diff/3600)}h ago`;
}

function formatTime(isoString) {
  if (!isoString) return '—';
  return new Date(isoString).toLocaleTimeString('zh-TW', {hour:'2-digit',minute:'2-digit'});
}

// ── Render functions ────────────────────────────────────────────────────────

function renderAgents(agents) {
  const el = document.getElementById('agentGrid');
  document.getElementById('agentCount').textContent = agents.length;
  if (!agents.length) { el.innerHTML = '<div class="empty">尚無 agent 狀態</div>'; return; }
  el.innerHTML = agents.map(a => `
    <div class="agent-card ${a.status}">
      <div class="agent-name">${a.agent}</div>
      <div class="agent-status ${a.status}">${a.status}</div>
      ${a.current_task ? `<div class="agent-task">${a.current_task}</div>` : ''}
      <div class="agent-time">${timeAgo(a.last_update)}</div>
      ${a.status !== 'stopped'
        ? `<button class="stop-btn" id="stop-${a.agent}"
             onclick="stopAgent('${a.agent}')">⏹ 停止</button>`
        : `<div class="agent-restart-hint">▶ 重新啟動：<br>python agents/${a.agent}.py --watch</div>`
      }
    </div>
  `).join('');
}

function renderTasks(tasks) {
  const el = document.getElementById('taskList');
  const badge = document.getElementById('taskCount');
  badge.textContent = tasks.length;
  badge.className = 'count-badge' + (tasks.length ? ' warn' : '');
  if (!tasks.length) { el.innerHTML = '<div class="empty">沒有待辦任務 ✓</div>'; return; }
  el.innerHTML = tasks.map(t => `
    <div class="task-item">
      <div class="task-priority ${t.priority}">${t.priority.toUpperCase()}</div>
      <div>
        <div class="task-notes">${t.notes}</div>
        <div class="task-assignee">→ <em>${t.assigned_to}</em> &nbsp;·&nbsp; ${t.type}</div>
      </div>
      <div class="task-meta">
        ${formatTime(t.created_at)}<br>
        <span style="color:var(--muted)">${t.task_id.slice(-6)}</span>
      </div>
    </div>
  `).join('');
}

function renderErrors(errors) {
  const el = document.getElementById('errorList');
  const badge = document.getElementById('errorCount');
  badge.textContent = errors.length;
  badge.className = 'count-badge' + (errors.length ? ' danger' : '');
  if (!errors.length) { el.innerHTML = '<div class="empty">沒有錯誤報告 ✓</div>'; return; }
  el.innerHTML = errors.map(e => `
    <div class="error-item">
      <div class="error-type">${e.error.error_type}</div>
      <div class="error-msg">${e.error.message}</div>
      <div class="error-suggestion">${e.error.suggestion}</div>
      <div class="error-meta">
        <span>${e.source_file || '—'}</span>
        <span>${e.model_used || '—'}</span>
        <span>${formatTime(e.timestamp)}</span>
        <span style="color:${e.status === 'unresolved' ? 'var(--danger)' : 'var(--accent2)'}">${e.status}</span>
      </div>
    </div>
  `).join('');
}

function renderResults(results) {
  const el = document.getElementById('resultList');
  document.getElementById('resultCount').textContent = results.length;
  if (!results.length) { el.innerHTML = '<div class="empty">尚無結果</div>'; return; }
  // pending_review 排前面
  const sorted = [...results].sort((a, b) =>
    (a.review_status === 'pending_review' ? 0 : 1) -
    (b.review_status === 'pending_review' ? 0 : 1)
  );
  el.innerHTML = sorted.map(r => `
    <div class="result-item">
      <div style="flex:1;min-width:0">
        <div class="result-name">${r.name}</div>
        <div style="color:var(--muted);font-size:11px;margin-top:2px">${r.policy_id || '—'} · ${formatTime(r.processed_at)}</div>
      </div>
      <div style="display:flex;align-items:center;gap:8px;flex-shrink:0">
        <div class="result-status ${r.review_status === 'pending_review' ? 'pending' : 'done'}">
          ${r.review_status === 'pending_review' ? '待審查' : '已完成'}
        </div>
        ${r.review_status === 'pending_review'
          ? `<button class="complete-btn" onclick="markResultDone('${r.name}')">✓ 標記完成</button>`
          : ''
        }
      </div>
    </div>
  `).join('');
}

function renderHistory(history) {
  const el = document.getElementById('inputHistory');
  document.getElementById('historyCount').textContent = history.length;
  if (!history.length) { el.innerHTML = '<div class="empty">尚無記錄</div>'; return; }
  el.innerHTML = [...history].reverse().map(h => `
    <div class="history-item ${h._processed ? 'processed' : ''}" id="hi-${h._filename}">
      <div class="h-meta" style="display:flex;justify-content:space-between;align-items:center;gap:8px">
        <span>
          <span class="h-to">@${h.to}</span>
          &nbsp;·&nbsp; ${formatTime(h.timestamp)}
        </span>
        ${!h._processed
          ? `<button class="mark-done-btn" onclick="markProcessed('${h._filename}')">✕ 標記已處理</button>`
          : `<span style="font-family:var(--mono);font-size:10px;color:var(--muted)">已處理</span>`
        }
      </div>
      <div class="h-content">${h.content}</div>
    </div>
  `).join('');
}

// ── API calls ────────────────────────────────────────────────────────────────

async function fetchAll() {
  try {
    const [agents, tasks, errors, results, history] = await Promise.all([
      fetch('/api/agents').then(r => r.json()),
      fetch('/api/tasks').then(r => r.json()),
      fetch('/api/errors').then(r => r.json()),
      fetch('/api/results').then(r => r.json()),
      fetch('/api/human_input').then(r => r.json()),
    ]);
    renderAgents(agents);
    renderTasks(tasks);
    renderErrors(errors);
    renderResults(results);
    renderHistory(history);
    document.getElementById('lastUpdate').textContent =
      new Date().toLocaleTimeString('zh-TW');
  } catch(e) {
    console.error(e);
  }
}

async function sendInput() {
  const content = document.getElementById('humanInput').value.trim();
  if (!content) { showToast('請輸入內容'); return; }
  const res = await fetch('/api/human_input', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({ to: selectedRecipient, content })
  });
  if (res.ok) {
    document.getElementById('humanInput').value = '';
    showToast('✓ 已送出，agents 下次執行前會讀取');
    fetchAll();
  }
}

async function stopAgent(agentName) {
  const btn = document.getElementById(`stop-${agentName}`);
  if (btn) { btn.disabled = true; btn.textContent = '已發送停止信號'; }
  const res = await fetch(`/api/agents/${agentName}/stop`, { method: 'POST' });
  if (res.ok) {
    showToast(`✓ 已發送停止信號給 ${agentName}`);
  } else {
    showToast('發送失敗，請重試');
    if (btn) { btn.disabled = false; btn.textContent = '⏹ 停止'; }
  }
}

async function markResultDone(filename) {
  const res = await fetch(`/api/results/${filename}`, {
    method: 'PATCH',
    headers: {'Content-Type': 'application/json'}
  });
  if (res.ok) {
    showToast('✓ 已標記完成');
    fetchAll();
  } else {
    showToast('標記失敗，請重試');
  }
}

async function markProcessed(filename) {
  const res = await fetch(`/api/human_input/${filename}`, {
    method: 'PATCH',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({ _processed: true })
  });
  if (res.ok) {
    showToast('✓ 已標記為處理完成');
    fetchAll();
  } else {
    showToast('標記失敗，請重試');
  }
}

// 支援 Cmd/Ctrl + Enter 送出
document.addEventListener('DOMContentLoaded', () => {
  document.getElementById('humanInput').addEventListener('keydown', e => {
    if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') sendInput();
  });
  fetchAll();
  setInterval(fetchAll, 10000); // 每 10 秒自動刷新
});
</script>
</body>
</html>"""

# ── API routes ────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    return render_template_string(HTML)

@app.route("/api/agents")
def api_agents():
    agents = []
    for f in STATUS_DIR.glob("*.json"):
        try:
            agents.append(json.loads(f.read_text()))
        except Exception:
            pass
    return jsonify(agents)

@app.route("/api/tasks")
def api_tasks():
    tasks = []
    for f in TASKS_DIR.glob("*.json"):
        try:
            t = json.loads(f.read_text())
            if t.get("status") == "pending":
                tasks.append(t)
        except Exception:
            pass
    tasks.sort(key=lambda x: (
        {"high": 0, "medium": 1, "low": 2}.get(x.get("priority", "low"), 2),
        x.get("created_at", "")
    ))
    return jsonify(tasks)

@app.route("/api/errors")
def api_errors():
    errors = []
    if not ERRORS_DIR.exists():
        return jsonify(errors)
    for f in sorted(ERRORS_DIR.glob("*.json"), reverse=True)[:10]:
        try:
            errors.append(json.loads(f.read_text()))
        except Exception:
            pass
    return jsonify(errors)

@app.route("/api/results")
def api_results():
    results = []
    for f in sorted(RESULTS_DIR.glob("*.json"), reverse=True):
        if "_summary" in f.name:
            continue
        try:
            data = json.loads(f.read_text())
            meta = data.get("_meta", {})
            pm   = data.get("policy_master", {})
            results.append({
                "name":         f.name,
                "policy_id":    pm.get("policy_id"),
                "processed_at": meta.get("processed_at"),
                "review_status": meta.get("review_status", "unknown"),
                "validation_passed": meta.get("validation_passed"),
            })
        except Exception:
            pass
    # pending_review 排前面，再取前 8 筆
    results.sort(key=lambda x: (0 if x["review_status"] == "pending_review" else 1))
    return jsonify(results[:8])

@app.route("/api/results/<filename>", methods=["PATCH"])
def api_results_patch(filename):
    target = (RESULTS_DIR / filename).resolve()
    # 防止路徑遍歷攻擊
    if not str(target).startswith(str(RESULTS_DIR.resolve())):
        return jsonify({"error": "invalid path"}), 400
    if not target.exists():
        return jsonify({"error": "not found"}), 404
    try:
        data = json.loads(target.read_text())
        data.setdefault("_meta", {})
        data["_meta"]["review_status"] = "done"
        data["_meta"]["completed_at"]  = datetime.now().isoformat()
        target.write_text(json.dumps(data, ensure_ascii=False, indent=2))
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/human_input", methods=["GET", "POST"])
def api_human_input():
    if request.method == "POST":
        data = request.json
        entry = {
            "timestamp": datetime.now().isoformat(),
            "to":        data.get("to", "all"),
            "content":   data.get("content", "").strip(),
        }
        fname = f"input_{int(datetime.now().timestamp())}.json"
        (HUMAN_DIR / fname).write_text(json.dumps(entry, ensure_ascii=False, indent=2))
        return jsonify({"ok": True})

    history = []
    for f in sorted(HUMAN_DIR.glob("*.json")):
        try:
            item = json.loads(f.read_text())
            item["_filename"] = f.name
            history.append(item)
        except Exception:
            pass
    return jsonify(history[-20:])

@app.route("/api/agents/<agent_name>/stop", methods=["POST"])
def api_agent_stop(agent_name):
    allowed = {"data_agent", "pm_agent", "orchestrator", "research_agent"}
    if agent_name not in allowed:
        return jsonify({"error": "unknown agent"}), 400
    stop_file = STATUS_DIR / f"{agent_name}.stop"
    stop_file.write_text(datetime.now().isoformat())
    return jsonify({"ok": True})


@app.route("/api/human_input/<filename>", methods=["PATCH"])
def api_human_input_patch(filename):
    target = (HUMAN_DIR / filename).resolve()
    # 防止路徑遍歷攻擊：確保目標在 HUMAN_DIR 內
    if not str(target).startswith(str(HUMAN_DIR.resolve())):
        return jsonify({"error": "invalid path"}), 400
    if not target.exists():
        return jsonify({"error": "not found"}), 404
    try:
        data = json.loads(target.read_text())
        data["_processed"]    = True
        data["_processed_at"] = datetime.now().isoformat()
        target.write_text(json.dumps(data, ensure_ascii=False, indent=2))
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


if __name__ == "__main__":
    print("\n🚀 FinPlan Ops Dashboard")
    print("   http://localhost:5000\n")
    app.run(debug=False, port=5000)