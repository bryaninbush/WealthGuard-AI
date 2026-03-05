CREATE TABLE IF NOT EXISTS Policy_Master (
    policy_id TEXT PRIMARY KEY,
    policy_name TEXT NOT NULL,
    currency TEXT,
    premium_type TEXT,
    tax_tag TEXT,
    product_type TEXT,
    insurer TEXT,
    assumed_rate_3yr TEXT,
    assumed_rate_7yr TEXT,
    notes TEXT,
    created_at TEXT DEFAULT (datetime('now')),
    updated_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS Policy_Rules (
    rule_id TEXT PRIMARY KEY,
    policy_id TEXT NOT NULL,
    rule_type TEXT,
    condition_expr TEXT,
    effect_expr TEXT,
    lookup_ref TEXT,
    source_article TEXT,
    FOREIGN KEY (policy_id) REFERENCES Policy_Master(policy_id)
);

CREATE TABLE IF NOT EXISTS Rate_History (
    rate_id INTEGER PRIMARY KEY AUTOINCREMENT,
    policy_id TEXT NOT NULL,
    effective_date TEXT NOT NULL,
    declared_rate REAL,
    source TEXT,
    FOREIGN KEY (policy_id) REFERENCES Policy_Master(policy_id)
);

CREATE TABLE IF NOT EXISTS Event_Log (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    policy_id TEXT NOT NULL,
    event_date TEXT NOT NULL,
    event_type TEXT,
    triggered_rules TEXT,
    input_values TEXT,
    output_values TEXT,
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS Data_Quality_Notes (
    note_id INTEGER PRIMARY KEY AUTOINCREMENT,
    policy_id TEXT,
    item TEXT,
    issue TEXT,
    recommendation TEXT,
    status TEXT DEFAULT '⚠️ 待確認',
    created_at TEXT DEFAULT (datetime('now'))
);
