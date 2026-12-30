"""历史故障案例库：SQLite FTS5 + 告警码/关键词混合检索与一键沉淀。"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime
from typing import Any

FTS_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")
SPLIT_RE = re.compile(r"[\s,，;；/|]+")


def _build_fts_query(*parts: str | None) -> str | None:
    """构造 FTS5 MATCH 查询：英文/数字词项与告警码整体短语以 OR 连接。"""
    phrases: list[str] = []
    for part in parts:
        if not part:
            continue
        cleaned = part.strip().replace('"', "")
        if len(cleaned) >= 2:
            phrases.append(f'"{cleaned}"')
        for token in FTS_TOKEN_RE.findall(part.upper()):
            if len(token) >= 2:
                phrases.append(f'"{token}"')
    unique = list(dict.fromkeys(phrases))
    return " OR ".join(unique[:24]) if unique else None


def _expand_keywords(keywords: str) -> list[str]:
    """中文长词额外拆 2 字 bigram，弥补 FTS5 unicode61 对中文不分词的不足。"""
    raw_terms = [t.strip() for t in SPLIT_RE.split(keywords or "") if len(t.strip()) >= 2]
    expanded: list[str] = []
    for term in raw_terms:
        expanded.append(term)
        if len(term) >= 4 and re.search(r"[\u4e00-\u9fff]", term):
            for idx in range(len(term) - 1):
                bigram = term[idx : idx + 2]
                if re.fullmatch(r"[\u4e00-\u9fff]{2}", bigram):
                    expanded.append(bigram)
    return list(dict.fromkeys(expanded))


def _fts_hits(conn: sqlite3.Connection, query: str | None) -> set[int]:
    """执行 FTS5 MATCH；索引语法异常时安全降级为空集合，由 LIKE 兜底。"""
    if not query:
        return set()
    try:
        rows = conn.execute(
            "SELECT rowid FROM fault_cases_fts WHERE fault_cases_fts MATCH ?",
            (query,),
        ).fetchall()
        return {row["rowid"] for row in rows}
    except sqlite3.OperationalError:
        return set()


def search_cases(
    conn: sqlite3.Connection,
    *,
    alarm_code: str | None = None,
    eqp_type: str | None = None,
    keywords: str = "",
    limit: int = 5,
) -> list[dict[str, Any]]:
    """混合检索：FTS5 字面召回 + 告警码精准加权 + 中文关键词子串匹配。"""
    query = _build_fts_query(alarm_code, keywords)
    hits = _fts_hits(conn, query)
    rows = conn.execute("SELECT * FROM fault_cases ORDER BY id DESC").fetchall()

    terms = _expand_keywords(keywords)
    alarm_key = (alarm_code or "").upper()
    alarm_digits = re.search(r"(\d{2,})", alarm_key).group(1) if re.search(r"(\d{2,})", alarm_key) else None
    eqp_key = (eqp_type or "").upper()

    scored: list[dict[str, Any]] = []
    for row in rows:
        case = dict(row)
        score = 0
        reasons: list[str] = []
        code = case["alarm_code"].upper()
        if alarm_key and code == alarm_key:
            score += 100
            reasons.append("告警码精确匹配")
        elif alarm_digits and alarm_digits in code:
            score += 40
            reasons.append("ALID 数字匹配")
        if eqp_key and case["eqp_type"].upper() == eqp_key:
            score += 25
            reasons.append("设备/工序类型匹配")
        if case["id"] in hits:
            score += 20
            reasons.append("FTS5 全文命中")

        blob = " ".join(
            [case["alarm_code"], case["eqp_type"], case["symptom"], case["root_cause"], case["sop_steps"]]
        ).lower()
        for term in terms:
            if term.lower() in blob:
                score += 10
                reasons.append(f"关键词命中:{term}")
                if len(reasons) >= 4:
                    break

        if score > 0:
            case["score"] = score
            case["match_reasons"] = list(dict.fromkeys(reasons))
            scored.append(case)

    scored.sort(key=lambda item: (item["score"], item["id"]), reverse=True)
    if not scored:
        # 无检索条件或零命中时给出最近案例，便于前端冷启动展示
        fallback = [dict(row) for row in rows[:limit]]
        for item in fallback:
            item["score"] = 0
            item["match_reasons"] = ["最近案例兜底"]
        return fallback
    return scored[:limit]


def add_case(
    conn: sqlite3.Connection,
    *,
    alarm_code: str,
    eqp_type: str,
    symptom: str,
    root_cause: str,
    sop_steps: str,
    confirmed_by: str = "现场工程师",
) -> dict[str, Any]:
    """人工确认后一键沉淀新案例；FTS5 触发器自动同步索引，立即生效。"""
    created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cursor = conn.execute(
        """INSERT INTO fault_cases
           (alarm_code, eqp_type, symptom, root_cause, sop_steps, confirmed_by, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (
            alarm_code.strip().upper(),
            eqp_type.strip().upper(),
            symptom.strip(),
            root_cause.strip(),
            sop_steps.strip(),
            confirmed_by.strip(),
            created_at,
        ),
    )
    row = conn.execute("SELECT * FROM fault_cases WHERE id = ?", (cursor.lastrowid,)).fetchone()
    result = dict(row)
    result["score"] = None
    result["match_reasons"] = ["工程师人工确认沉淀"]
    return result


def list_cases(conn: sqlite3.Connection, limit: int = 100) -> list[dict[str, Any]]:
    """按最新优先列出历史故障案例库。"""
    return [dict(row) for row in conn.execute(
        "SELECT * FROM fault_cases ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()]
