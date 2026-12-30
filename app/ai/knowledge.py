"""
历史半导体故障案例库：
采用三层混合检索策略（告警码精确加权 + SQLite FTS5 BM25 + 中文 2-gram 子串打分），
彻底解决 FTS5 unicode61 对中文连续词组不分词导致的漏召回问题，并支持工程师一键沉淀新案例。
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field
from app.db import get_connection


class NewFaultCaseRequest(BaseModel):
    alarm_code: str = Field(..., examples=["ALM_WB_5004"])
    eqp_type: str = Field(..., examples=["WIRE_BONDER"])
    symptom: str = Field(..., examples=["焊线机超声键合压力漂移超限"])
    root_cause: str = Field(..., examples=["劈刀磨损达到寿命上限导致超声能量耦合衰减"])
    sop_steps: str = Field(..., examples=["1. 停机核查劈刀使用次数；2. 更换劈刀并执行首件拉力点检；3. 人工复机放行"])
    confirmed_by: str = Field(default="FDE-Engineer")


def _extract_fts_tokens(text: str) -> list[str]:
    tokens = re.findall(r"[A-Za-z0-9_]{2,}|[\u4e00-\u9fff]{2,}", text)
    seen: set[str] = set()
    ordered: list[str] = []
    for t in tokens:
        tl = t.lower()
        if tl not in seen:
            seen.add(tl)
            ordered.append(t)
    return ordered[:10]


def _extract_zh_bigrams(text: str) -> set[str]:
    """提取中文 2-gram 集合，用于解决 SQLite FTS5 对中文不分词时的语义召回兜底。"""
    bigrams: set[str] = set()
    for seg in re.findall(r"[\u4e00-\u9fff]{2,}", text):
        for i in range(len(seg) - 1):
            bigrams.add(seg[i : i + 2])
    return bigrams


def search_fault_cases(
    query_text: str,
    alarm_code: str | None = None,
    top_k: int = 3,
    db_path: Path | None = None,
) -> list[dict[str, Any]]:
    conn = get_connection(db_path)
    try:
        results: list[dict[str, Any]] = []
        seen_ids: set[int] = set()

        # 1. 告警码精确/前缀匹配（工业现场最高优先级）
        if alarm_code and alarm_code.strip():
            code = alarm_code.strip().upper()
            rows = conn.execute(
                """
                SELECT id, alarm_code, eqp_type, symptom, root_cause, sop_steps, confirmed_by, created_at
                FROM fault_cases
                WHERE UPPER(alarm_code) = ? OR UPPER(alarm_code) LIKE ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (code, f"%{code}%", top_k),
            ).fetchall()
            for r in rows:
                item = dict(r)
                item["match_type"] = "EXACT_ALARM_CODE"
                results.append(item)
                seen_ids.add(int(r["id"]))

        # 2. SQLite FTS5 BM25 检索
        if len(results) < top_k:
            tokens = _extract_fts_tokens(f"{alarm_code or ''} {query_text}")
            if tokens:
                fts_query = " OR ".join(f'"{t}"' for t in tokens)
                try:
                    rows = conn.execute(
                        """
                        SELECT c.id, c.alarm_code, c.eqp_type, c.symptom, c.root_cause,
                               c.sop_steps, c.confirmed_by, c.created_at
                        FROM fault_cases_fts f
                        JOIN fault_cases c ON f.rowid = c.id
                        WHERE fault_cases_fts MATCH ?
                        ORDER BY bm25(fault_cases_fts) ASC
                        LIMIT ?
                        """,
                        (fts_query, top_k * 2),
                    ).fetchall()
                    for r in rows:
                        cid = int(r["id"])
                        if cid not in seen_ids:
                            item = dict(r)
                            item["match_type"] = "FTS5_BM25"
                            results.append(item)
                            seen_ids.add(cid)
                        if len(results) >= top_k:
                            break
                except Exception:
                    pass

        # 3. 中文 2-gram 重叠度打分兜底（解决中文长短语未命中 FTS5 的场景）
        if len(results) < top_k and query_text.strip():
            q_bigrams = _extract_zh_bigrams(query_text)
            if q_bigrams:
                all_rows = conn.execute(
                    "SELECT id, alarm_code, eqp_type, symptom, root_cause, sop_steps, confirmed_by, created_at FROM fault_cases"
                ).fetchall()
                scored: list[tuple[int, dict[str, Any]]] = []
                for r in all_rows:
                    cid = int(r["id"])
                    if cid in seen_ids:
                        continue
                    doc_text = f"{r['symptom']} {r['root_cause']} {r['sop_steps']}"
                    overlap = len(q_bigrams & _extract_zh_bigrams(doc_text))
                    if overlap >= 2:
                        item = dict(r)
                        item["match_type"] = f"ZH_BIGRAM(hits={overlap})"
                        scored.append((overlap, item))
                scored.sort(key=lambda x: x[0], reverse=True)
                for _, item in scored:
                    results.append(item)
                    if len(results) >= top_k:
                        break

        return results[:top_k]
    finally:
        conn.close()


def add_fault_case(req: NewFaultCaseRequest, db_path: Path | None = None) -> dict[str, Any]:
    """将工程师人工确认的现场故障案例一键沉淀进知识库（触发器自动同步 FTS5 索引）。"""
    conn = get_connection(db_path)
    try:
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cur = conn.execute(
            """
            INSERT INTO fault_cases (alarm_code, eqp_type, symptom, root_cause, sop_steps, confirmed_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                req.alarm_code.strip().upper(),
                req.eqp_type.strip().upper(),
                req.symptom.strip(),
                req.root_cause.strip(),
                req.sop_steps.strip(),
                req.confirmed_by.strip(),
                now_str,
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM fault_cases WHERE id = ?", (cur.lastrowid,)).fetchone()
        return dict(row)
    finally:
        conn.close()


def list_fault_cases(limit: int = 50, db_path: Path | None = None) -> list[dict[str, Any]]:
    conn = get_connection(db_path)
    try:
        rows = conn.execute("SELECT * FROM fault_cases ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()
