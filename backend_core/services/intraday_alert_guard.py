# -*- coding: utf-8 -*-
"""
Batch 5：单云盘中实时预警建议守护（低内存、零自动交易、双云防重推）。

设计红线：
1. 严禁自动下单：所有推送均为“人工决策建议卡”（明确提示“请人工确认，系统不自动下单”）；
2. 双云防重：默认关闭（ENABLE_INTRADAY_ALERT=false），仅在单一主推云环境开启；
3. 交易时段守卫：仅在周一至周五 A 股交易时段（09:25-11:30、13:00-15:00）触发；
4. 冷却期与重试：同 (user_id, code, alert_type) 默认 30 分钟冷却不重推，发送失败最多重试 2 次。
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from datetime import datetime, time as dtime
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

MANUAL_CONFIRM_DISCLAIMER = "（仅作盘中价格提醒，请结合盘口与计划人工确认，系统不自动下单）"


def is_intraday_alert_enabled() -> bool:
    """双云防重开关：默认 false，仅在主推云环境设置 ENABLE_INTRADAY_ALERT=true 开启。"""
    raw = os.getenv("ENABLE_INTRADAY_ALERT", "false").strip().lower()
    return raw in ("1", "true", "yes", "on")


def is_a_share_trading_time(now: Optional[datetime] = None) -> bool:
    """判断当前是否处于中国 A 股盘中连续/集合竞价交易时段（周一至周五 09:25-11:30、13:00-15:00）。"""
    dt = now or datetime.now()
    if dt.weekday() >= 5:
        return False
    t = dt.time()
    morning = dtime(9, 25) <= t <= dtime(11, 30)
    afternoon = dtime(13, 0) <= t <= dtime(15, 0)
    return morning or afternoon


@dataclass(frozen=True)
class AlertItem:
    user_id: int
    code: str
    name: str
    alert_type: str  # "stop_loss" | "take_profit"
    trigger_price: float
    current_price: float
    source: str
    message: str


def _extract_float(d: Optional[Dict[str, Any]], keys: Sequence[str]) -> Optional[float]:
    if not isinstance(d, dict):
        return None
    for k in keys:
        val = d.get(k)
        if val is not None and val != "":
            try:
                fv = float(val)
                if fv > 0:
                    return fv
            except (TypeError, ValueError):
                continue
    return None


def evaluate_price_alerts(
    items: Sequence[Dict[str, Any]],
    quotes_by_code: Dict[str, Dict[str, Any]],
) -> List[AlertItem]:
    """对持仓/观察池标的进行纯函数触价评估，返回待推送的人工建议列表。"""
    alerts: List[AlertItem] = []
    for item in items or []:
        code = str(item.get("code") or "").strip()
        if not code or code not in quotes_by_code:
            continue
        q = quotes_by_code[code]
        try:
            cur_px = float(q.get("current_price") or q.get("close") or q.get("price") or 0.0)
        except (TypeError, ValueError):
            continue
        if cur_px <= 0:
            continue

        snap = item.get("signal_snapshot_json") or item.get("extra_json") or {}
        stop_px = _extract_float(item, ("stop_price", "stop_loss")) or _extract_float(
            snap, ("stop_price", "stop_loss", "defense_price")
        )
        target_px = _extract_float(item, ("target_price", "take_profit")) or _extract_float(
            snap, ("target_price", "take_profit", "tp1_price")
        )
        uid = int(item.get("user_id") or 0)
        name = str(item.get("name") or code)
        source = str(item.get("source") or "trade_desk")

        if stop_px is not None and cur_px <= stop_px:
            msg = (
                f"【盘中止损提醒】{code} {name} 最新价 {cur_px:.2f} 已触及预设止损位 {stop_px:.2f}。"
                f"{MANUAL_CONFIRM_DISCLAIMER}"
            )
            alerts.append(
                AlertItem(
                    user_id=uid,
                    code=code,
                    name=name,
                    alert_type="stop_loss",
                    trigger_price=stop_px,
                    current_price=cur_px,
                    source=source,
                    message=msg,
                )
            )
        elif target_px is not None and cur_px >= target_px:
            msg = (
                f"【盘中止盈提醒】{code} {name} 最新价 {cur_px:.2f} 已触及预设目标位 {target_px:.2f}。"
                f"{MANUAL_CONFIRM_DISCLAIMER}"
            )
            alerts.append(
                AlertItem(
                    user_id=uid,
                    code=code,
                    name=name,
                    alert_type="take_profit",
                    trigger_price=target_px,
                    current_price=cur_px,
                    source=source,
                    message=msg,
                )
            )
    return alerts


class IntradayAlertCooldown:
    """按 (user_id, code, alert_type) 控制推送冷却期，防止盘中震荡反复轰炸企微。"""

    def __init__(self, cooldown_seconds: int = 1800):
        self.cooldown_seconds = max(60, int(cooldown_seconds))
        self._last_sent: Dict[Tuple[int, str, str], float] = {}

    def should_send(self, alert: AlertItem, *, now_ts: Optional[float] = None) -> bool:
        key = (alert.user_id, alert.code, alert.alert_type)
        now = time.monotonic() if now_ts is None else float(now_ts)
        prev = self._last_sent.get(key)
        if prev is not None and (now - prev) < self.cooldown_seconds:
            return False
        self._last_sent[key] = now
        return True


def send_alert_with_retry(
    sender_fn: Callable[[AlertItem], bool],
    alert: AlertItem,
    *,
    max_retries: int = 2,
    retry_delay_sec: float = 1.0,
) -> bool:
    """发送企微/通知预警，失败时最多重试 max_retries 次。"""
    attempts = max(1, int(max_retries) + 1)
    for idx in range(attempts):
        try:
            if sender_fn(alert):
                return True
        except Exception as exc:
            logger.warning("盘中预警发送失败 (%d/%d) %s: %s", idx + 1, attempts, alert.code, exc)
        if idx + 1 < attempts and retry_delay_sec > 0:
            time.sleep(retry_delay_sec)
    return False
