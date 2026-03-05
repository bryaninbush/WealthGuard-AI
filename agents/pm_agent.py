"""
pm_agent.py
-----------
PM Agent：讀取人工輸入 + 錯誤報告，用 Gemini 解讀意圖，
自動分派任務給對應的 agent。

執行方式：
  python agents/pm_agent.py --watch    # 持續監控（推薦）
  python agents/pm_agent.py --once     # 執行一次後退出
"""

import os, json, time, argparse
from pathlib import Path
from datetime import datetime
from dotenv import load_dotenv
from google import genai
from google.genai import types

load_dotenv()

BASE_DIR    = Path(__file__).parent.parent
TASKS_DIR   = BASE_DIR / "workspace" / "tasks"
STATUS_DIR  = BASE_DIR / "workspace" / "status"
LOG_DIR     = BASE_DIR / "workspace" / "logs"
ERRORS_DIR  = LOG_DIR / "errors"
HUMAN_DIR   = BASE_DIR / "workspace" / "human_input"
RESULTS_DIR = BASE_DIR / "workspace" / "results"
PDF_RAW     = BASE_DIR / "pdfs" / "raw"
PDF_PROC    = BASE_DIR / "pdfs" / "processed"

for d in [TASKS_DIR, STATUS_DIR, LOG_DIR, ERRORS_DIR, HUMAN_DIR]:
    d.mkdir(parents=True, exist_ok=True)

client     = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
AGENT_NAME = "pm_agent"
MODEL      = "gemini-2.5-flash"

# ── 已知的自動處理動作 ─────────────────────────────────────────────────────────
# PM Agent 解讀完意圖後，把 action 對應到這裡
# 你可以持續擴充這個表
ACTION_HANDLERS = {
    "retry_last_pdf",        # 重新處理上一個失敗的 PDF
    "retry_all_failed",      # 重新處理所有失敗的 PDF
    "notify_claude",         # 通知 Claude Code 介入
    "update_prompt",         # 修改 data_agent 的 extraction prompt
    "pause_all",             # 暫停所有 agent
    "resume_all",            # 恢復所有 agent
    "summarize_status",      # 產出現況摘要報告
    "mark_error_resolved",   # 把錯誤標記為已解決
}


# ══════════════════════════════════════════════════════════════════════════════
# 核心：讓 Gemini 解讀「你說的話」要做什麼
# ══════════════════════════════════════════════════════════════════════════════

INTERPRET_PROMPT = """
你是一個 AI agent 系統的 PM，負責解讀人工指令並分派任務。

以下是目前系統狀態：
{context}

人工輸入：
  收件人：{to}
  內容：{content}

請分析這個指令，輸出純 JSON（不加任何包裝）：

{{
  "intent": "一句話描述這個人想做什麼",
  "urgency": "high | medium | low",
  "actions": [
    {{
      "action": "動作代碼（見下方）",
      "target_agent": "data_agent | orchestrator | claude | all",
      "params": {{}},
      "reason": "為什麼要做這個動作"
    }}
  ],
  "needs_human_approval": true 或 false,
  "approval_reason": "如果需要人工確認，說明原因（否則填 null）",
  "pm_note": "給團隊的備註"
}}

可用的動作代碼：
  retry_last_pdf      → 重新處理上一個失敗的 PDF
  retry_all_failed    → 重新處理所有失敗的 PDF
  notify_claude       → 建立任務請 Claude Code 介入（複雜問題）
  update_prompt       → 修改 data_agent 的解析 prompt
  pause_all           → 暫停所有 agent
  resume_all          → 恢復所有 agent
  summarize_status    → 產出現況摘要
  mark_error_resolved → 把特定錯誤標記為已解決

判斷原則：
- INVALID_JSON 錯誤 → 通常 retry_last_pdf 可以解決
- 人工說「暫停」或「等一下」→ pause_all
- 人工說「修改 prompt」或「調整輸出」→ update_prompt + notify_claude
- 架構性問題或 schema 變更 → 一定要 notify_claude，且 needs_human_approval = true
- 不確定怎麼做 → notify_claude，讓 Claude Code 判斷
"""


def get_system_context() -> str:
    """收集目前系統狀態，作為 Gemini 的背景資訊"""
    lines = []

    # Agent 狀態
    lines.append("=== Agent 狀態 ===")
    for f in STATUS_DIR.glob("*.json"):
        try:
            s = json.loads(f.read_text())
            lines.append(f"  {s['agent']}: {s['status']}"
                         + (f" | 錯誤：{s['last_error']}" if s.get('last_error') else ""))
        except Exception:
            pass

    # 最近的錯誤
    lines.append("\n=== 最近錯誤（最新 3 個）===")
    errors = sorted(ERRORS_DIR.glob("*.json"), reverse=True)[:3]
    for f in errors:
        try:
            e = json.loads(f.read_text())
            lines.append(f"  [{e['error']['error_type']}] {e['source_file']} - {e['error']['message']}")
        except Exception:
            pass
    if not errors:
        lines.append("  （無）")

    # Pending 任務數量
    pending = [f for f in TASKS_DIR.glob("*.json")
               if json.loads(f.read_text()).get("status") == "pending"]
    lines.append(f"\n=== Pending 任務：{len(pending)} 個 ===")

    # 上一個失敗的 PDF
    lines.append("\n=== 上一個失敗的 PDF ===")
    failed_errors = sorted(ERRORS_DIR.glob("*.json"), reverse=True)
    if failed_errors:
        try:
            last = json.loads(failed_errors[0].read_text())
            lines.append(f"  {last.get('source_file', '不明')} "
                         f"({last['error']['error_type']})")
        except Exception:
            lines.append("  （無法讀取）")
    else:
        lines.append("  （無）")

    return "\n".join(lines)


def interpret_input(human_msg: dict) -> dict | None:
    """用 Gemini 解讀人工輸入，回傳行動計畫"""
    context = get_system_context()
    prompt = INTERPRET_PROMPT.format(
        context=context,
        to=human_msg.get("to", "all"),
        content=human_msg.get("content", "")
    )

    try:
        response = client.models.generate_content(
            model=MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.2,
                max_output_tokens=1024
            )
        )
        raw = response.text.strip()
        # 清理可能的 markdown 包裝
        if raw.startswith("```"):
            raw = "\n".join(raw.split("\n")[1:-1])
        start = raw.find("{")
        end   = raw.rfind("}")
        if start != -1 and end != -1:
            raw = raw[start:end+1]
        return json.loads(raw)
    except Exception as e:
        log(f"❌ Gemini 解讀失敗：{e}")
        return None


# ══════════════════════════════════════════════════════════════════════════════
# 動作執行器
# ══════════════════════════════════════════════════════════════════════════════

def execute_action(action: dict, original_msg: dict) -> bool:
    """根據解讀出的動作，實際執行對應邏輯"""
    code   = action.get("action")
    target = action.get("target_agent", "all")
    params = action.get("params", {})

    log(f"⚙️  執行動作：{code} → {target}")

    if code == "retry_last_pdf":
        return action_retry_last_pdf()

    elif code == "retry_all_failed":
        return action_retry_all_failed()

    elif code == "notify_claude":
        return action_notify_claude(action, original_msg)

    elif code == "update_prompt":
        return action_update_prompt(action, original_msg)

    elif code == "pause_all":
        return action_set_flag("paused", True)

    elif code == "resume_all":
        return action_set_flag("paused", False)

    elif code == "summarize_status":
        return action_summarize()

    elif code == "mark_error_resolved":
        return action_mark_resolved(params)

    else:
        log(f"⚠️  未知動作：{code}，升級給 Claude Code")
        action_notify_claude(action, original_msg)
        return False


def action_retry_last_pdf() -> bool:
    """把上一個失敗的 PDF 從 processed 移回 raw，重新排隊"""
    errors = sorted(ERRORS_DIR.glob("*.json"), reverse=True)
    if not errors:
        log("⚠️  沒有失敗記錄，無法 retry")
        return False

    try:
        last_err = json.loads(errors[0].read_text())
        pdf_name = last_err.get("source_file")
        if not pdf_name:
            log("⚠️  錯誤報告沒有 source_file")
            return False

        # 找 PDF（可能在 processed 或 raw）
        src = PDF_PROC / pdf_name
        if src.exists():
            import shutil
            shutil.move(str(src), str(PDF_RAW / pdf_name))
            log(f"🔄 已將 {pdf_name} 移回 pdfs/raw/，等待 data_agent 重新處理")
        elif (PDF_RAW / pdf_name).exists():
            log(f"ℹ️  {pdf_name} 已在 pdfs/raw/，data_agent 會自動處理")
        else:
            log(f"❌ 找不到 {pdf_name}，請手動確認 PDF 位置")
            return False

        # 把錯誤標記為 retrying
        last_err["status"] = "retrying"
        errors[0].write_text(json.dumps(last_err, ensure_ascii=False, indent=2))
        return True

    except Exception as e:
        log(f"❌ retry_last_pdf 失敗：{e}")
        return False


def action_retry_all_failed() -> bool:
    """重新處理所有失敗的 PDF"""
    errors = list(ERRORS_DIR.glob("*.json"))
    count  = 0
    for f in errors:
        try:
            err = json.loads(f.read_text())
            if err.get("status") == "unresolved":
                pdf_name = err.get("source_file")
                if pdf_name:
                    src = PDF_PROC / pdf_name
                    if src.exists():
                        import shutil
                        shutil.move(str(src), str(PDF_RAW / pdf_name))
                        err["status"] = "retrying"
                        f.write_text(json.dumps(err, ensure_ascii=False, indent=2))
                        count += 1
        except Exception:
            pass
    log(f"🔄 已將 {count} 個失敗 PDF 移回 raw/ 等待重試")
    return True


def action_notify_claude(action: dict, original_msg: dict) -> bool:
    """建立任務通知 Claude Code 需要人工介入"""
    task_id = f"task_{int(time.time())}_pm_escalate"
    task = {
        "task_id": task_id,
        "type": "escalate",
        "priority": "high",
        "input": json.dumps(original_msg, ensure_ascii=False),
        "assigned_to": "claude",
        "status": "pending",
        "created_at": datetime.now().isoformat(),
        "completed_at": None,
        "output_path": None,
        "notes": (
            f"PM Agent 升級：{action.get('reason', '需要人工判斷')}\n"
            f"原始指令：{original_msg.get('content', '')}"
        )
    }
    (TASKS_DIR / f"{task_id}.json").write_text(
        json.dumps(task, ensure_ascii=False, indent=2)
    )
    log(f"📋 已建立 Claude Code 任務：{task_id}")
    return True


def action_update_prompt(action: dict, original_msg: dict) -> bool:
    """
    修改 prompt 是高風險動作，PM Agent 不自己改，
    而是把分析結果整理好，建立任務給 Claude Code 執行
    """
    task_id = f"task_{int(time.time())}_update_prompt"
    task = {
        "task_id": task_id,
        "type": "update_prompt",
        "priority": "high",
        "input": json.dumps({
            "human_input": original_msg.get("content"),
            "pm_analysis": action.get("reason"),
            "target_file": "agents/data_agent.py",
            "target_function": "EXTRACTION_PROMPT 或 clean_output()"
        }, ensure_ascii=False),
        "assigned_to": "claude",
        "status": "pending",
        "created_at": datetime.now().isoformat(),
        "completed_at": None,
        "output_path": None,
        "notes": (
            f"PM Agent 建議修改 prompt：{action.get('reason', '')}\n"
            f"請在 Claude Code 裡審查並修改 agents/data_agent.py"
        )
    }
    (TASKS_DIR / f"{task_id}.json").write_text(
        json.dumps(task, ensure_ascii=False, indent=2)
    )
    log(f"📋 已建立 prompt 修改任務：{task_id}（等待 Claude Code 執行）")
    return True


def action_set_flag(flag: str, value: bool) -> bool:
    """設定全域旗標（暫停/恢復）"""
    flag_path = BASE_DIR / "workspace" / f"{flag}.flag"
    if value:
        flag_path.write_text(datetime.now().isoformat())
        log(f"🚫 已設定 {flag} 旗標，agents 下次執行前會檢查")
    else:
        if flag_path.exists():
            flag_path.unlink()
        log(f"✅ 已移除 {flag} 旗標，agents 可以繼續執行")
    return True


def action_summarize() -> bool:
    """產出現況摘要，存到 workspace/reports/"""
    reports_dir = BASE_DIR / "workspace" / "reports"
    reports_dir.mkdir(exist_ok=True)

    context = get_system_context()
    fname = f"status_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
    (reports_dir / fname).write_text(
        f"FinPlan 系統狀態報告\n"
        f"產出時間：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
        f"{'='*50}\n\n"
        f"{context}",
        encoding="utf-8"
    )
    log(f"📄 狀態報告已產出：workspace/reports/{fname}")
    return True


def action_mark_resolved(params: dict) -> bool:
    """把錯誤標記為已解決"""
    for f in ERRORS_DIR.glob("*.json"):
        try:
            err = json.loads(f.read_text())
            if err.get("status") == "unresolved":
                err["status"] = "resolved"
                err["resolved_at"] = datetime.now().isoformat()
                f.write_text(json.dumps(err, ensure_ascii=False, indent=2))
        except Exception:
            pass
    log("✅ 所有未解決錯誤已標記為 resolved")
    return True


# ══════════════════════════════════════════════════════════════════════════════
# 主循環：監控 human_input + error reports
# ══════════════════════════════════════════════════════════════════════════════

def update_status(status, note=None):
    state = {
        "agent": AGENT_NAME,
        "status": status,
        "current_task": note,
        "last_update": datetime.now().isoformat(),
        "last_error": None
    }
    (STATUS_DIR / f"{AGENT_NAME}.json").write_text(
        json.dumps(state, ensure_ascii=False, indent=2)
    )


def log(msg):
    ts   = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] [PM] {msg}"
    print(line)
    with open(LOG_DIR / f"{AGENT_NAME}.log", "a", encoding="utf-8") as f:
        f.write(line + "\n")


def process_human_input(msg_file: Path) -> bool:
    """處理一條人工輸入"""
    try:
        msg = json.loads(msg_file.read_text())

        # 跳過已處理的
        if msg.get("_processed"):
            return True

        to      = msg.get("to", "all")
        content = msg.get("content", "").strip()

        # 只處理寄給自己、orchestrator、或全體的
        if to not in ("all", "pm_agent", "orchestrator"):
            return True

        log(f"📨 收到人工指令 @{to}：{content[:60]}...")
        update_status("running", f"解讀指令：{content[:40]}")

        # 用 Gemini 解讀
        plan = interpret_input(msg)
        if not plan:
            log("❌ 無法解讀指令，建立任務給 Claude Code")
            action_notify_claude({"reason": "PM Agent 無法解讀此指令"}, msg)
            msg["_processed"]    = True
            msg["_processed_at"] = datetime.now().isoformat()
            msg["_error"]        = "無法解讀"
            msg_file.write_text(json.dumps(msg, ensure_ascii=False, indent=2))
            update_status("idle")
            return False

        log(f"💡 解讀結果：{plan.get('intent')}")
        log(f"   緊急度：{plan.get('urgency')} | 動作數：{len(plan.get('actions', []))}")

        # 需要人工確認的動作，不自動執行
        if plan.get("needs_human_approval"):
            log(f"⏸️  需要人工確認：{plan.get('approval_reason')}")
            action_notify_claude({
                "reason": f"PM Agent 需要你確認：{plan.get('approval_reason')}",
                "plan": plan
            }, msg)
        else:
            # 直接執行
            for action in plan.get("actions", []):
                execute_action(action, msg)

        # 標記為已處理
        msg["_processed"]    = True
        msg["_processed_at"] = datetime.now().isoformat()
        msg["_pm_plan"]      = plan
        msg_file.write_text(json.dumps(msg, ensure_ascii=False, indent=2))

        update_status("idle")
        return True

    except Exception as e:
        log(f"❌ 處理人工輸入失敗：{e}")
        update_status("error", str(e))
        return False


def process_error_reports():
    """自動處理可自動恢復的錯誤（不需要人工指令）"""
    for f in sorted(ERRORS_DIR.glob("*.json"), reverse=True):
        try:
            err = json.loads(f.read_text())
            if err.get("status") != "unresolved":
                continue

            error_type = err.get("error", {}).get("error_type")

            # QUOTA_EXCEEDED：自動重試（之前 data_agent 已有 retry 邏輯，
            # 這裡只是確認狀態）
            if error_type == "QUOTA_EXCEEDED":
                log(f"ℹ️  QUOTA_EXCEEDED 由 data_agent 自動處理，跳過")
                continue

            elif error_type == "INVALID_JSON":
                # 不自動 retry，建立任務讓你決定
                log(f"ℹ️  INVALID_JSON 需要人工確認再 retry，已建立任務")
                action_notify_claude(
                    {"reason": f"INVALID_JSON：{err.get('source_file')}，請確認 clean_output() 後再手動 retry"},
                    {"to": "claude", "content": "INVALID_JSON 需要審查"}
                )
                err["status"] = "waiting_human"
                f.write_text(json.dumps(err, ensure_ascii=False, indent=2))

        except Exception:
            pass


def run_once():
    """執行一輪檢查"""
    update_status("running")

    # 1. 處理人工輸入
    new_msgs = [f for f in sorted(HUMAN_DIR.glob("*.json"))
                if not json.loads(f.read_text()).get("_processed")]
    if new_msgs:
        log(f"📬 發現 {len(new_msgs)} 條新指令")
        for msg_file in new_msgs:
            process_human_input(msg_file)
    
    # 2. 自動處理可恢復的錯誤
    process_error_reports()

    update_status("idle")


def watch_mode(interval: int = 60):
    """持續監控，每 60 秒檢查一次"""
    log(f"👀 PM Agent 啟動，每 {interval} 秒檢查一次")
    log(f"   監控：workspace/human_input/ + workspace/logs/errors/")
    update_status("idle")

    processed_ids = set()  # in-memory 去重：本 session 已處理過的檔名，無論成功失敗都不再重試

    while True:
        # 檢查停止旗標
        stop_flag = STATUS_DIR / f"{AGENT_NAME}.stop"
        if stop_flag.exists():
            log("🛑 收到停止信號，正在停止...")
            stop_flag.unlink()
            update_status("stopped")
            break

        update_status("running")

        # 雙重過濾：磁碟的 _processed 欄位（跨 session）+ in-memory set（本 session 防線）
        new_msgs = [
            f for f in sorted(HUMAN_DIR.glob("*.json"))
            if f.name not in processed_ids
            and not json.loads(f.read_text()).get("_processed")
        ]
        if new_msgs:
            log(f"📬 發現 {len(new_msgs)} 條新指令")
            for msg_file in new_msgs:
                process_human_input(msg_file)
                processed_ids.add(msg_file.name)  # 無論成功或失敗，本 session 不重試

        process_error_reports()
        update_status("idle")
        print(f"\r⏳ PM Agent 待機中... ({datetime.now().strftime('%H:%M:%S')})",
              end="", flush=True)
        time.sleep(interval)


# ══════════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="PM Agent：解讀人工指令，分派任務")
    g = parser.add_mutually_exclusive_group(required=True)
    g.add_argument("--watch", action="store_true", help="持續監控模式")
    g.add_argument("--once",  action="store_true", help="執行一次後退出")
    args = parser.parse_args()

    if args.watch:
        watch_mode()
    elif args.once:
        run_once()