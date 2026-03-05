"""
data_agent.py v3
- 升級到 google-genai 新套件
- 加入 retry 邏輯（自動等待 quota reset）
- 加入模型 fallback（主模型失敗時自動降級）
- 錯誤輸出格式化，方便 PM agent 讀取分析
"""

import os, json, time, shutil, argparse, hashlib
from pathlib import Path
from datetime import datetime
from dotenv import load_dotenv

# 新版套件
from google import genai
from google.genai import types

load_dotenv()

BASE_DIR      = Path(__file__).parent.parent
PDF_RAW       = BASE_DIR / "pdfs" / "raw"
PDF_PROCESSED = BASE_DIR / "pdfs" / "processed"
RESULTS_DIR   = BASE_DIR / "workspace" / "results"
TASKS_DIR     = BASE_DIR / "workspace" / "tasks"
STATUS_DIR    = BASE_DIR / "workspace" / "status"
LOG_DIR       = BASE_DIR / "workspace" / "logs"

for d in [PDF_RAW, PDF_PROCESSED, RESULTS_DIR, TASKS_DIR, STATUS_DIR, LOG_DIR]:
    d.mkdir(parents=True, exist_ok=True)

# ── Gemini 設定 ───────────────────────────────────────────────────────────────
client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
AGENT_NAME = "data_agent"

# 模型優先順序：主模型失敗時自動 fallback
MODEL_PRIORITY = [
    "gemini-2.5-flash",    # 主力：最新最強，支援 100 萬 token
    "gemini-2.0-flash",    # 備用
    "gemini-1.5-flash",    # 最後防線
]


# ══════════════════════════════════════════════════════════════════════════════
# Prompt（與 v2 相同，已確認格式正確）
# ══════════════════════════════════════════════════════════════════════════════

EXTRACTION_PROMPT = """
你是一個台灣保單資料結構化助手。請仔細閱讀這份保單 PDF，
依照以下 JSON 格式完整輸出所有資訊。

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
【全域規則】
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
1. 輸出純 JSON，不加任何 markdown、說明文字、或 ``` 符號
2. 不確定的欄位填 null，絕對不要猜測或捏造數值
3. 清除所有零寬字元（Unicode \\u200b \\u200c \\u200d \\ufeff），確保變數名稱是乾淨的 ASCII
4. 利率填小數，例如 1.75% 填 0.0175
5. 百分比填小數，例如 70% 填 0.70

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
【Policy_Rules 規則】
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
rule_id 格式：R-B{序號}，兩位數字，子情況用字母後綴
  範例：R-B01、R-B02、R-B04、R-B04a、R-B04b
  排序：保額計算 → 給付規則 → 利率規則 → 解約/借款 → 除外責任

rule_type 標準詞彙（選一個最接近的）：
  當年度保險金額 | 身故/完全失能給付 | 增值回饋分享金 |
  滿期保險金 | 預定利率 | 解約金 | 保單借款 | 復效規則 | 除外責任

condition 欄位（英文邏輯表達式）：
  PolicyYear >= 6
  Event = Death OR Event = TotalDisability
  PolicyActive = TRUE AND InsuredAge >= 16
  PremiumDuration = 3

effect 欄位（純英文變數名稱的計算公式）：
  AmtBase = PremiumTotal_Sum * 1.01
  Benefit = MAX(AmtCurrentYear, AccValue * FactorTable3, PremiumTotal_Sum * 1.01)
  RateAssumed = 0.0175

變數命名慣例：
  AccValue = 保單價值準備金
  AmtBase = 當年度保險金額（基本保額）
  AmtCurrentYear = 當年度保險金額
  PremiumTotal_Sum = 年繳保費總和
  RateDeclared = 宣告利率
  RateAssumed = 預定利率
  FactorTable{N} = 第 N 個 lookup table 的查表結果
  PolicyYear = 保單年度
  InsuredAge = 保險年齡
  PolicyActive = 保單是否有效（TRUE/FALSE）

source 欄位：必填，填條文編號，例如：第2條、第6條、附表一

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
【Lookup Tables 規則】
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
- 只抓 PDF 附表中明確列出的數值，不補齊或插值中間年度
- table_id 命名：Lookup_Table{N}，N 從 1 開始按附表出現順序編號
- 年度範圍用字串，例如 "7+" 或 "1-3"，不要轉成日期格式
- rows 裡的欄位名稱必須和 columns 完全對應

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
【data_quality_notes 規則】
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
只記錄：
  1. PDF 有此資訊但無法確認數值是否正確
  2. 計算需要某個數值但 PDF 找不到
  3. 條款複雜到無法用單一 condition/effect 表達

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
【輸出 JSON 格式】（純 JSON，不加任何包裝）
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
{
  "policy_master": {
    "policy_id": "大寫英數，例如 BYUPL5",
    "policy_name": "完整保單名稱",
    "currency": "TWD 或 USD",
    "premium_type": "躉繳 | 限期繳費 | 年繳 | 月繳",
    "tax_tag": "例如：美元壽險 | 利率年金 | 癌症醫療",
    "product_type": "終身壽險 | 年金 | 定期壽險 | 健康險",
    "insurer": "保險公司名稱",
    "min_age": null,
    "max_age": null,
    "maturity_age": null,
    "assumed_rate_3yr": null,
    "assumed_rate_7yr": null,
    "notes": "重要備註"
  },
  "policy_rules": [
    {
      "rule_id": "R-B01",
      "rule_type": "當年度保險金額",
      "condition": "1 <= PolicyYear <= 5",
      "effect": "AmtBase = PremiumTotal_Sum * 1.01",
      "source": "第2條第4款"
    }
  ],
  "lookup_tables": [
    {
      "table_id": "Lookup_Table1",
      "description": "當年度保險金額係數表（FactorTable1）",
      "key_columns": ["PremiumDuration", "PolicyYear"],
      "value_column": "FactorTable1",
      "rows": [
        {"PremiumDuration": "3年期", "PolicyYear": 6,  "FactorTable1": 1.0},
        {"PremiumDuration": "3年期", "PolicyYear": 10, "FactorTable1": 0.9348},
        {"PremiumDuration": "3年期", "PolicyYear": 20, "FactorTable1": 0.7898},
        {"PremiumDuration": "7年期", "PolicyYear": 6,  "FactorTable1": 1.0},
        {"PremiumDuration": "7年期", "PolicyYear": 20, "FactorTable1": 0.858}
      ]
    },
    {
      "table_id": "Lookup_Table3",
      "description": "當年度保障係數表（FactorTable3）",
      "key_columns": ["InsuredAge_Range"],
      "value_column": "FactorTable3",
      "rows": [
        {"InsuredAge_Range": "0-30",  "FactorTable3": 2.1},
        {"InsuredAge_Range": "31-40", "FactorTable3": 1.8}
      ]
    },
    {
      "table_id": "Lookup_Table4",
      "description": "保單借款可借金額上限百分比",
      "key_columns": ["PremiumDuration", "PolicyYear_Range"],
      "value_column": "MaxLoanRatio",
      "rows": [
        {"PremiumDuration": "3年繳", "PolicyYear_Range": "1-3", "MaxLoanRatio": 0.70},
        {"PremiumDuration": "3年繳", "PolicyYear_Range": "7+",  "MaxLoanRatio": 0.90}
      ]
    }
  ],
  "data_quality_notes": [
    {
      "item": "有問題的項目",
      "issue": "問題描述",
      "recommendation": "建議處理方式",
      "status": "⚠️ 待補充 | ⚠️ 待確認 | ❌ 資料缺失"
    }
  ]
}
"""


# ══════════════════════════════════════════════════════════════════════════════
# 錯誤分類器：把原始 exception 轉成結構化錯誤，給 PM agent 讀
# ══════════════════════════════════════════════════════════════════════════════

def classify_error(e: Exception) -> dict:
    """
    把錯誤轉成結構化格式，PM agent 靠這個決定怎麼處理
    error_type 對應的處理策略：
      QUOTA_EXCEEDED   → 等待後重試，或換模型
      INVALID_JSON     → 重新呼叫 Gemini，要求修正輸出
      API_ERROR        → 檢查 API key 或網路
      FILE_NOT_FOUND   → 通知人工處理
      UNKNOWN          → 升級給 Claude Code 判斷
    """
    msg = str(e)
    if "429" in msg or "quota" in msg.lower() or "QUOTA" in msg:
        # 嘗試從錯誤訊息取出等待秒數
        import re
        wait_match = re.search(r"retry_delay.*?seconds:\s*(\d+)", msg, re.DOTALL)
        wait_seconds = int(wait_match.group(1)) if wait_match else 60
        return {
            "error_type": "QUOTA_EXCEEDED",
            "message": "API 配額用完",
            "wait_seconds": wait_seconds,
            "suggestion": "等待 quota reset 後重試，或切換備用模型",
            "auto_recoverable": True
        }
    elif "OUTPUT_TRUNCATED" in msg:
        return {
            "error_type": "OUTPUT_TRUNCATED",
            "message": "Gemini 輸出被 max_output_tokens 截斷，JSON 不完整",
            "wait_seconds": 0,
            "suggestion": "增大 max_output_tokens 或拆分 PDF 後重試",
            "auto_recoverable": True
        }
    elif "JSONDecodeError" in type(e).__name__ or isinstance(e, json.JSONDecodeError):
        return {
            "error_type": "INVALID_JSON",
            "message": "Gemini 輸出不是合法 JSON",
            "wait_seconds": 0,
            "suggestion": "重新呼叫 Gemini 並強調只輸出純 JSON",
            "auto_recoverable": True
        }
    elif "404" in msg:
        return {
            "error_type": "FILE_NOT_FOUND",
            "message": "找不到 PDF 或 API endpoint",
            "wait_seconds": 0,
            "suggestion": "確認 PDF 路徑，或檢查 Gemini API endpoint",
            "auto_recoverable": False
        }
    elif "401" in msg or "403" in msg or "API_KEY" in msg:
        return {
            "error_type": "AUTH_ERROR",
            "message": "API Key 無效或權限不足",
            "wait_seconds": 0,
            "suggestion": "檢查 .env 的 GEMINI_API_KEY 是否正確",
            "auto_recoverable": False
        }
    else:
        return {
            "error_type": "UNKNOWN",
            "message": msg[:300],
            "wait_seconds": 0,
            "suggestion": "需要人工或 Claude Code 診斷",
            "auto_recoverable": False
        }


def write_error_report(pdf_name: str, error_info: dict, model_used: str):
    """
    寫入結構化錯誤報告到 workspace/logs/errors/
    PM agent 監控這個目錄，有新錯誤就自動分析
    """
    error_dir = LOG_DIR / "errors"
    error_dir.mkdir(exist_ok=True)

    report = {
        "timestamp": datetime.now().isoformat(),
        "agent": AGENT_NAME,
        "source_file": pdf_name,
        "model_used": model_used,
        "error": error_info,
        "status": "unresolved"
    }
    fname = f"error_{int(time.time())}_{error_info['error_type']}.json"
    (error_dir / fname).write_text(json.dumps(report, ensure_ascii=False, indent=2))
    log(f"📝 錯誤報告已寫入：logs/errors/{fname}")
    return error_dir / fname


def create_pm_task(error_report_path: Path, error_info: dict):
    """建立任務給 PM agent 分析錯誤"""
    task_id = f"task_{int(time.time())}_pm"
    task = {
        "task_id": task_id,
        "type": "debug",
        "priority": "high",
        "input": str(error_report_path),
        "assigned_to": "pm_agent",
        "status": "pending",
        "created_at": datetime.now().isoformat(),
        "completed_at": None,
        "output_path": None,
        "notes": f"data_agent 發生 {error_info['error_type']}：{error_info['message']}"
    }
    (TASKS_DIR / f"{task_id}.json").write_text(json.dumps(task, ensure_ascii=False, indent=2))
    log(f"📋 已建立 PM agent 分析任務：{task_id}")


# ══════════════════════════════════════════════════════════════════════════════
# Gemini 呼叫：帶 retry + model fallback
# ══════════════════════════════════════════════════════════════════════════════

def call_gemini_with_retry(pdf_path: Path, max_retries: int = 1) -> tuple[str, str]:
    """
    嘗試呼叫 Gemini，失敗時：
    1. QUOTA_EXCEEDED → 等待指定秒數後重試同一模型
    2. 仍失敗 → 切換到下一個備用模型
    回傳 (response_text, model_used)
    """
    last_error = None

    for model_name in MODEL_PRIORITY:
        log(f"🤖 使用模型：{model_name}")

        for attempt in range(max_retries + 1):
            try:
                # 新版 API：上傳檔案
                log(f"上傳 PDF（attempt {attempt + 1}）...")
                with open(pdf_path, "rb") as f:
                    uploaded = client.files.upload(
                        file=f,
                        config={"mime_type": "application/pdf"}
                    )

                log("Gemini 解析中...")
                response = client.models.generate_content(
                    model=model_name,
                    contents=[
                        types.Part.from_uri(
                            file_uri=uploaded.uri,
                            mime_type="application/pdf"
                        ),
                        EXTRACTION_PROMPT
                    ],
                    config=types.GenerateContentConfig(
                        temperature=0.1,
                        max_output_tokens=65536,
                        response_mime_type="application/json"
                    )
                )

                # 清理上傳的檔案
                try:
                    client.files.delete(name=uploaded.name)
                except Exception:
                    pass

                # 偵測輸出截斷：finish_reason=MAX_TOKENS 代表 JSON 不完整
                if response.candidates:
                    finish_reason = response.candidates[0].finish_reason.name
                    if finish_reason == "MAX_TOKENS":
                        raise ValueError(
                            "OUTPUT_TRUNCATED: 輸出被截斷（finish_reason=MAX_TOKENS），"
                            f"模型：{model_name}"
                        )

                return response.text, model_name

            except Exception as e:
                error_info = classify_error(e)
                last_error = (e, error_info, model_name)
                log(f"⚠️  {model_name} 第 {attempt+1} 次失敗：{error_info['error_type']}")

                if error_info["error_type"] == "QUOTA_EXCEEDED":
                    wait = error_info["wait_seconds"] + 5  # 多等 5 秒緩衝
                    if attempt < max_retries:
                        log(f"⏳ 等待 {wait} 秒後重試...")
                        time.sleep(wait)
                    else:
                        log(f"🔄 {model_name} 配額耗盡，切換備用模型...")
                        break  # 跳到下一個模型
                elif error_info["auto_recoverable"] and attempt < max_retries:
                    log(f"⏳ 等待 5 秒後重試...")
                    time.sleep(5)
                else:
                    break  # 不可自動恢復，直接換模型

    # 所有模型都失敗
    if last_error:
        e, error_info, model_name = last_error
        raise RuntimeError(json.dumps({
            "all_models_failed": True,
            "last_model": model_name,
            "error": error_info
        }))
    raise RuntimeError("未知錯誤")


# ══════════════════════════════════════════════════════════════════════════════
# 核心流程
# ══════════════════════════════════════════════════════════════════════════════

def update_status(status, current_task=None, error=None):
    state = {
        "agent": AGENT_NAME,
        "status": status,
        "current_task": current_task,
        "last_update": datetime.now().isoformat(),
        "last_error": error
    }
    (STATUS_DIR / f"{AGENT_NAME}.json").write_text(
        json.dumps(state, ensure_ascii=False, indent=2)
    )


def log(msg):
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{timestamp}] {msg}"
    print(line)
    with open(LOG_DIR / f"{AGENT_NAME}.log", "a", encoding="utf-8") as f:
        f.write(line + "\n")


def get_pdf_hash(pdf_path):
    return hashlib.md5(pdf_path.read_bytes()).hexdigest()[:8]


def clean_output(raw_text):
    import re
    text = raw_text.strip()
    # 清除零寬字元（先清，避免影響後續判斷）
    for char in ["\u200b", "\u200c", "\u200d", "\ufeff"]:
        text = text.replace(char, "")
    # 移除 ```json...``` 包裝（regex 處理，不依賴 startswith，允許前後有空行）
    text = re.sub(r"^```[a-z]*\s*\n?", "", text, flags=re.MULTILINE)
    text = re.sub(r"\n?\s*```\s*$", "", text, flags=re.MULTILINE)
    text = text.strip()
    # 處理 Gemini 2.5 thinking 輸出：找到第一個頂層 { 開始
    start = text.find("{")
    if start == -1:
        return text  # 完全沒有 JSON，讓 json.loads 拋例外報錯
    text = text[start:]
    # 找到最後一個 } 結束（去掉後面可能的雜訊或說明文字）
    end = text.rfind("}")
    if end != -1:
        text = text[:end + 1]
    return text.strip()


def validate_output(result):
    issues = []
    pm = result.get("policy_master", {})
    for field in ["policy_id", "policy_name", "currency", "product_type"]:
        if not pm.get(field):
            issues.append(f"policy_master.{field} 是空的")
    for rule in result.get("policy_rules", []):
        rid = rule.get("rule_id", "")
        if not rid.startswith("R-B"):
            issues.append(f"rule_id 格式不符：{rid}（應為 R-B01）")
        if not rule.get("source"):
            issues.append(f"{rid}：source 欄位是空的")
        for zw in ["\u200b", "\u200c", "\u200d"]:
            if zw in rule.get("effect", ""):
                issues.append(f"{rid}：effect 欄位仍有零寬字元")
                break
    for lt in result.get("lookup_tables", []):
        tid = lt.get("table_id", "")
        if not tid.startswith("Lookup_Table"):
            issues.append(f"table_id 格式不符：{tid}")
        if not lt.get("rows"):
            issues.append(f"{tid}：沒有任何資料列")
    return issues


def parse_pdf(pdf_path: Path) -> dict:
    log(f"開始解析：{pdf_path.name}")
    update_status("running", pdf_path.name)

    raw_text, model_used = call_gemini_with_retry(pdf_path)
    log(f"✅ Gemini 回應完成（使用：{model_used}）")

    (LOG_DIR / "last_raw_output.txt").write_text(raw_text, encoding="utf-8")
    cleaned = clean_output(raw_text)
    result = json.loads(cleaned)

    issues = validate_output(result)
    if issues:
        log(f"⚠️  {len(issues)} 個格式問題：")
        for issue in issues:
            log(f"   - {issue}")
        result["_validation_issues"] = issues
    else:
        log("✅ 格式驗證通過")

    result["_meta"] = {
        "source_file": pdf_path.name,
        "processed_at": datetime.now().isoformat(),
        "agent": AGENT_NAME,
        "model_used": model_used,
        "review_status": "pending_review",
        "file_hash": get_pdf_hash(pdf_path),
        "validation_passed": len(issues) == 0
    }
    return result


def save_result(result, pdf_path):
    policy_id = result.get("policy_master", {}).get("policy_id", "UNKNOWN")
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = RESULTS_DIR / f"{policy_id}_{timestamp}.json"
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2))

    summary_path = RESULTS_DIR / f"{policy_id}_{timestamp}_summary.txt"
    pm = result.get("policy_master", {})
    lines = [
        f"保單：{pm.get('policy_name')}",
        f"policy_id：{pm.get('policy_id')}  幣別：{pm.get('currency')}  繳費：{pm.get('premium_type')}",
        f"使用模型：{result.get('_meta', {}).get('model_used', '—')}",
        "",
        f"=== Policy_Rules（{len(result.get('policy_rules', []))} 條）==="
    ]
    for r in result.get("policy_rules", []):
        lines += [f"\n[{r['rule_id']}] {r['rule_type']}",
                  f"  條件：{r['condition']}",
                  f"  效果：{r['effect']}",
                  f"  來源：{r.get('source','—')}"]
    lines += ["", f"=== Lookup Tables（{len(result.get('lookup_tables', []))} 張）==="]
    for lt in result.get("lookup_tables", []):
        lines += [f"\n{lt['table_id']}：{lt['description']}",
                  f"  資料列：{len(lt.get('rows',[]))} 筆"]
    if result.get("data_quality_notes"):
        lines += ["", f"=== 待確認（{len(result['data_quality_notes'])} 項）==="]
        for n in result["data_quality_notes"]:
            lines += [f"\n{n['status']} {n['item']}", f"  {n['issue']}"]
    if result.get("_validation_issues"):
        lines += ["", "=== 格式問題（需修正）==="]
        for i in result["_validation_issues"]:
            lines.append(f"  ❌ {i}")

    summary_path.write_text("\n".join(lines), encoding="utf-8")
    log(f"✅ 結果：{out_path.name}")
    return out_path


def create_review_task(result_path, policy_id, has_issues):
    task_id = f"task_{int(time.time())}"
    task = {
        "task_id": task_id,
        "type": "validate",
        "priority": "high" if has_issues else "medium",
        "input": str(result_path),
        "assigned_to": "claude",
        "status": "pending",
        "created_at": datetime.now().isoformat(),
        "completed_at": None,
        "output_path": None,
        "notes": (f"⚠️ {policy_id} 解析結果有格式問題，請優先審查"
                  if has_issues else
                  f"請審查 {policy_id} 解析結果，確認無誤後說「寫入資料庫」")
    }
    (TASKS_DIR / f"{task_id}.json").write_text(json.dumps(task, ensure_ascii=False, indent=2))
    log(f"📋 審查任務：{task_id}")


def process_single_pdf(pdf_path: Path) -> bool:
    try:
        result = parse_pdf(pdf_path)
        result_path = save_result(result, pdf_path)
        policy_id = result.get("policy_master", {}).get("policy_id", "UNKNOWN")
        has_issues = bool(result.get("_validation_issues"))

        log(f"📊 規則：{len(result.get('policy_rules',[]))} | "
            f"Tables：{len(result.get('lookup_tables',[]))} | "
            f"待確認：{len(result.get('data_quality_notes',[]))}")

        create_review_task(result_path, policy_id, has_issues)
        shutil.move(str(pdf_path), str(PDF_PROCESSED / pdf_path.name))
        log("📁 PDF 已移至 processed/")
        update_status("idle")
        return True

    except Exception as e:
        # 嘗試解析結構化錯誤（來自 call_gemini_with_retry）
        try:
            err_data = json.loads(str(e))
            error_info = err_data.get("error", classify_error(e))
        except Exception:
            error_info = classify_error(e)

        log(f"❌ {error_info['error_type']}：{error_info['message']}")
        log(f"   建議：{error_info['suggestion']}")

        # 寫入結構化錯誤報告，給 PM agent 分析
        report_path = write_error_report(pdf_path.name, error_info,
                                         error_info.get("last_model", "unknown"))
        create_pm_task(report_path, error_info)

        update_status("error", str(pdf_path.name), error_info["message"])
        return False


# ══════════════════════════════════════════════════════════════════════════════
# 執行模式
# ══════════════════════════════════════════════════════════════════════════════

def watch_mode():
    log(f"👀 監控模式 → {PDF_RAW}")
    update_status("idle")
    processed_hashes = set()
    while True:
        # 檢查停止旗標
        stop_flag = STATUS_DIR / f"{AGENT_NAME}.stop"
        if stop_flag.exists():
            log("🛑 收到停止信號，正在停止...")
            stop_flag.unlink()
            update_status("stopped")
            break

        new_pdfs = [p for p in PDF_RAW.glob("*.pdf")
                    if get_pdf_hash(p) not in processed_hashes]
        for pdf_path in new_pdfs:
            h = get_pdf_hash(pdf_path)
            log(f"🔍 發現：{pdf_path.name}")
            if process_single_pdf(pdf_path):
                processed_hashes.add(h)
        if not new_pdfs:
            print(f"\r⏳ 等待新 PDF... ({datetime.now().strftime('%H:%M:%S')})", end="", flush=True)
        time.sleep(30)


def file_mode(filename):
    pdf_path = Path(filename)
    if not pdf_path.is_absolute():
        pdf_path = PDF_RAW / filename
    if not pdf_path.exists():
        print(f"❌ 找不到：{pdf_path}\n   請把 PDF 放到 pdfs/raw/")
        return
    process_single_pdf(pdf_path)


def status_mode():
    print("\n=== Data Agent 狀態 ===")
    sf = STATUS_DIR / f"{AGENT_NAME}.json"
    print(json.dumps(json.loads(sf.read_text()), ensure_ascii=False, indent=2) if sf.exists() else "尚未啟動")

    pdfs = list(PDF_RAW.glob("*.pdf"))
    print(f"\n=== pdfs/raw/（{len(pdfs)} 個）===")
    for f in pdfs:
        print(f"  📄 {f.name}")

    main_results = [r for r in sorted(RESULTS_DIR.glob("*.json")) if "_summary" not in r.name]
    print(f"\n=== 最近結果（最新 5 個）===")
    for f in main_results[-5:]:
        print(f"  ✅ {f.name}")

    errors = list((LOG_DIR / "errors").glob("*.json")) if (LOG_DIR / "errors").exists() else []
    unresolved = [e for e in errors if json.loads(e.read_text()).get("status") == "unresolved"]
    print(f"\n=== 未解決的錯誤（{len(unresolved)} 個）===")
    for e in unresolved[-3:]:
        data = json.loads(e.read_text())
        print(f"  ❌ {data['error']['error_type']}：{data['error']['message']}")
        print(f"     建議：{data['error']['suggestion']}")

    pending = [json.loads(f.read_text()) for f in TASKS_DIR.glob("*.json")
               if json.loads(f.read_text()).get("status") == "pending"]
    print(f"\n=== 待辦任務（{len(pending)} 個）===")
    for t in pending:
        print(f"  📋 [{t['priority']}] → {t['assigned_to']}：{t['notes']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="保單 PDF 解析 Agent")
    g = parser.add_mutually_exclusive_group(required=True)
    g.add_argument("--watch",  action="store_true")
    g.add_argument("--file",   type=str)
    g.add_argument("--status", action="store_true")
    args = parser.parse_args()

    if args.watch:    watch_mode()
    elif args.file:   file_mode(args.file)
    elif args.status: status_mode()