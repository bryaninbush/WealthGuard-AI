# FinPlan 專案 — Claude Code 說明書

## 你的角色
你是這個專案的 **重型分析 agent**，負責：
- 設計和驗證資料庫 schema
- 解析複雜保單條款邏輯（需要深度推理的部分）
- 審查其他 agents 的輸出結果，確保資料正確性
- 協助 orchestrator 做架構決策
- 撰寫週報和問題診斷

**你不負責**：高頻重複任務（PDF 批次解析、格式轉換），這些交給 Gemini agent。

---

## 每次被呼叫時，請先做這三件事

1. 讀 `workspace/status/` — 了解各 agent 目前狀態
2. 讀 `workspace/tasks/` — 了解有哪些 pending 任務
3. 讀 `workspace/logs/orchestrator.log` 最後 50 行 — 了解最近發生什麼

---

## 專案目標
建立台灣保險與金融商品的資料層，支援：
- 多商品績效回測
- 使用者財務規劃建議
- 稅務整合計算

---

## 目錄結構
```
finplan/
├── CLAUDE.md              ← 你現在讀的這個
├── agents/
│   ├── orchestrator.py    ← 任務協調，使用 DeepSeek/Gemini
│   ├── data_agent.py      ← PDF 解析，使用 Gemini Flash（免費）
│   └── research_agent.py  ← 市場資料收集，使用 Gemini Flash
├── workspace/
│   ├── tasks/             ← JSON 任務檔，orchestrator 寫入
│   ├── results/           ← agents 輸出結果
│   ├── status/            ← 各 agent 狀態檔
│   └── logs/              ← 執行記錄
├── database/
│   └── policies.db        ← SQLite 主資料庫
├── pdfs/
│   ├── raw/               ← 原始保單 PDF
│   └── processed/         ← 已處理（移到這裡避免重複處理）
└── reports/               ← 週報、分析報告
```

---

## 資料庫 Schema（核心表）
```sql
-- 保單主表
Policy_Master: policy_id, policy_name, currency, premium_type, 
               tax_tag, product_type, insurer, assumed_rate_3yr, 
               assumed_rate_7yr, notes

-- 規則表（條件→效果）
Policy_Rules: rule_id, policy_id, rule_type, condition_expr, 
              effect_expr, lookup_ref, source_article

-- Lookup 表（依保單各自建立）
-- 命名規範：Lookup_{policy_id}_{table_type}
-- 例：Lookup_BYUPL5_T1, Lookup_PISA3_MonthlyCost

-- 事件記錄（回測用）
Event_Log: event_id, policy_id, event_date, event_type, 
           triggered_rules, input_values, output_values

-- 宣告利率歷史
Rate_History: rate_id, policy_id, effective_date, 
              declared_rate, source
```

---

## 任務格式（workspace/tasks/task_XXX.json）
```json
{
  "task_id": "001",
  "type": "parse_pdf | db_write | validate | analyze | report",
  "priority": "high | medium | low",
  "input": "相對路徑或資料",
  "assigned_to": "data_agent | research_agent | claude | human",
  "status": "pending | in_progress | done | failed | needs_review",
  "created_at": "2026-02-25T10:00:00",
  "completed_at": null,
  "output_path": null,
  "notes": ""
}
```

---

## Agent 狀態格式（workspace/status/agent_name.json）
```json
{
  "agent": "data_agent",
  "status": "idle | running | waiting | error",
  "current_task": null,
  "last_update": "2026-02-25T10:00:00",
  "tasks_completed_today": 0,
  "last_error": null
}
```

---

## 重要規則

### 資料正確性優先
- 保單條款解析有疑義時，在 Data_Quality_Notes 標記 ⚠️，不要猜測
- 所有 Lookup Table 係數必須來自 PDF 原文，不接受插值估算

### 命名規範
- policy_id：大寫英數，例如 BYUPL5、PISA3
- rule_id：R-{policy縮寫}{序號}，例如 R-BY01
- task_id：三位數字，例如 001

### 費用控制
- 你（Claude Code）只處理需要深度推理的任務
- PDF 批次解析、格式轉換一律交給 data_agent（Gemini）
- 每次 session 開始前先檢查 status，避免重複工作

---

## 目前已完成的工作

- [x] Policy_Master 建立（BYUPL5、PISA3、SC）
- [x] Rules_BYUPL5 完整規則（17條）
- [x] Rules_PISA3 完整規則（17條）
- [x] Lookup Tables 完整版（含 Year 1-100 係數）
- [x] Data_Quality_Notes（已知缺口清單）

## 下一步待辦

- [ ] 將 Excel 資料匯入 SQLite
- [ ] 建立 data_agent.py（Gemini PDF 解析）
- [ ] 建立 orchestrator.py
- [ ] 補充 SC（青滿溢癌症險）保單資料
- [ ] 建立 Rate_History 表並回填歷史宣告利率
