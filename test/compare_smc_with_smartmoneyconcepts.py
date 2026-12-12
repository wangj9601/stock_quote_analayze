# -*- coding: utf-8 -*-
"""对照验算：自研 SMC vs 第三方 smartmoneyconcepts（只读，不改生产逻辑）。

用途
----
在本地/实验环境对比 BOS·CHOCH、FVG、OB 的触发日与方向，帮助理解口径差异。
**禁止**把第三方结果写回 `smc_structure_events` 或替换 `smc_engine`。

安装（可选，仅本脚本）::

    pip install smartmoneyconcepts pandas

用法::

    # 合成行情自检
    python test/compare_smc_with_smartmoneyconcepts.py

    # 指定股票（读本地库 historical_quotes，需 DATABASE_URL）
    python test/compare_smc_with_smartmoneyconcepts.py --code 600519 --bars 180

    # 只比最近 N 个自研事件
    python test/compare_smc_with_smartmoneyconcepts.py --code 300021 --swing-length 5
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _require_third_party():
    try:
        from smartmoneyconcepts import smc  # noqa: F401
        import pandas as pd  # noqa: F401
    except ImportError as e:
        raise SystemExit(
            "缺少可选依赖。请先执行：pip install smartmoneyconcepts pandas\n"
            f"原始错误: {e}"
        ) from e


def _synthetic_bars(n: int = 120) -> List[Dict[str, Any]]:
    """构造先跌后涨的日线，便于两边都可能出现 CHOCH/BOS。"""
    base = date(2024, 1, 2)
    bars: List[Dict[str, Any]] = []
    price = 20.0
    for i in range(n):
        d = base + timedelta(days=i)
        # 跳过周末感：仍用连续日历日，仅作算法样本
        if i < n * 0.55:
            price -= 0.08 + (0.02 if i % 7 == 0 else 0)
        else:
            price += 0.18 + (0.05 if i % 5 == 0 else 0)
        o = price + 0.05
        h = price + 0.25
        l = price - 0.22
        c = price
        # 偶发缺口 / 阴阳线，方便 FVG、OB
        if i == int(n * 0.6):
            l = price - 0.05
            h = price + 0.55
            c = price + 0.4
            o = price - 0.02
        if i == int(n * 0.62):
            o = c + 0.15
            c = c - 0.2
            h = o + 0.05
            l = c - 0.1
        bars.append(
            {
                "date": d.isoformat(),
                "open": round(o, 4),
                "high": round(h, 4),
                "low": round(l, 4),
                "close": round(c, 4),
                "volume": float(1000 + i * 10),
            }
        )
    return bars


def _load_bars_from_db(code: str, bars: int) -> List[Dict[str, Any]]:
    from sqlalchemy import text

    from backend_core.database.db import SessionLocal

    code = str(code or "").strip().zfill(6)
    db = SessionLocal()
    try:
        rows = db.execute(
            text(
                """
                SELECT CAST(date AS TEXT) AS d, open, high, low, close, volume
                FROM historical_quotes
                WHERE code = :code
                  AND open IS NOT NULL AND high IS NOT NULL
                  AND low IS NOT NULL AND close IS NOT NULL
                ORDER BY CAST(date AS TEXT) DESC
                LIMIT :lim
                """
            ),
            {"code": code, "lim": max(60, int(bars))},
        ).fetchall()
    finally:
        db.close()
    if not rows:
        raise SystemExit(f"库内无行情: code={code}")
    out: List[Dict[str, Any]] = []
    for r in reversed(rows):
        out.append(
            {
                "date": str(r[0])[:10],
                "open": float(r[1]),
                "high": float(r[2]),
                "low": float(r[3]),
                "close": float(r[4]),
                "volume": float(r[5] or 0),
            }
        )
    return out


def _run_ours(bars: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    from backend_core.analysis.market_structure import analyze_market_structure

    return analyze_market_structure(list(bars), max_bars=max(180, len(bars)))


def _bars_to_df(bars: Sequence[Dict[str, Any]]):
    import pandas as pd

    df = pd.DataFrame(
        [
            {
                "open": float(b["open"]),
                "high": float(b["high"]),
                "low": float(b["low"]),
                "close": float(b["close"]),
                "volume": float(b.get("volume") or 0),
            }
            for b in bars
        ]
    )
    df.index = pd.to_datetime([str(b["date"])[:10] for b in bars])
    return df


def _run_third_party(bars: Sequence[Dict[str, Any]], *, swing_length: int) -> Dict[str, Any]:
    from smartmoneyconcepts import smc

    ohlc = _bars_to_df(bars)
    dates = [str(b["date"])[:10] for b in bars]
    swing = smc.swing_highs_lows(ohlc, swing_length=int(swing_length))
    bos_choch = smc.bos_choch(ohlc, swing, close_break=True)
    try:
        ob = smc.ob(ohlc, swing, close_mitigation=False)
    except Exception as e:  # noqa: BLE001 — 对照脚本容忍第三方异常
        ob = None
        ob_err = str(e)
    else:
        ob_err = None
    fvg = smc.fvg(ohlc, join_consecutive=False)

    events: List[Dict[str, Any]] = []
    for i in range(len(ohlc)):
        bos_v = bos_choch["BOS"].iloc[i] if "BOS" in bos_choch.columns else None
        choch_v = bos_choch["CHOCH"].iloc[i] if "CHOCH" in bos_choch.columns else None
        level = bos_choch["Level"].iloc[i] if "Level" in bos_choch.columns else None
        if _is_num(bos_v) and float(bos_v) != 0:
            direction = "bullish" if float(bos_v) > 0 else "bearish"
            events.append(
                {
                    "index": i,
                    "date": dates[i],
                    "type": "bos",
                    "direction": direction,
                    "level": _num(level),
                    "source": "smartmoneyconcepts",
                }
            )
        if _is_num(choch_v) and float(choch_v) != 0:
            direction = "bullish" if float(choch_v) > 0 else "bearish"
            events.append(
                {
                    "index": i,
                    "date": dates[i],
                    "type": "choch",
                    "direction": direction,
                    "level": _num(level),
                    "source": "smartmoneyconcepts",
                }
            )

    fvgs: List[Dict[str, Any]] = []
    for i in range(len(ohlc)):
        v = fvg["FVG"].iloc[i] if "FVG" in fvg.columns else None
        if not _is_num(v) or float(v) == 0:
            continue
        fvgs.append(
            {
                "index": i,
                "date": dates[i],
                "direction": "bullish" if float(v) > 0 else "bearish",
                "top": _num(fvg["Top"].iloc[i]) if "Top" in fvg.columns else None,
                "bottom": _num(fvg["Bottom"].iloc[i]) if "Bottom" in fvg.columns else None,
                "source": "smartmoneyconcepts",
            }
        )

    obs: List[Dict[str, Any]] = []
    if ob is not None:
        for i in range(len(ohlc)):
            v = ob["OB"].iloc[i] if "OB" in ob.columns else None
            if not _is_num(v) or float(v) == 0:
                continue
            obs.append(
                {
                    "index": i,
                    "date": dates[i],
                    "direction": "bullish" if float(v) > 0 else "bearish",
                    "top": _num(ob["Top"].iloc[i]) if "Top" in ob.columns else None,
                    "bottom": _num(ob["Bottom"].iloc[i]) if "Bottom" in ob.columns else None,
                    "source": "smartmoneyconcepts",
                }
            )

    return {
        "ok": True,
        "swing_length": int(swing_length),
        "events": events,
        "fvgs": fvgs,
        "order_blocks": obs,
        "ob_error": ob_err,
        "swing_count": int((swing["HighLow"].fillna(0) != 0).sum()) if "HighLow" in swing.columns else 0,
    }


def _is_num(v: Any) -> bool:
    try:
        if v is None:
            return False
        import math

        f = float(v)
        return not math.isnan(f)
    except (TypeError, ValueError):
        return False


def _num(v: Any) -> Optional[float]:
    if not _is_num(v):
        return None
    return round(float(v), 4)


def _ours_events(smc: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for e in (smc or {}).get("events") or []:
        out.append(
            {
                "date": str(e.get("bar_date") or e.get("date") or "")[:10],
                "type": str(e.get("type") or "").lower(),
                "direction": str(e.get("direction") or "").lower(),
                "level": _num(e.get("level")),
                "event_key": e.get("event_key"),
                "source": "ours",
            }
        )
    return out


def _key(e: Dict[str, Any]) -> Tuple[str, str, str]:
    return (e.get("date") or "", e.get("type") or "", e.get("direction") or "")


def _compare_events(
    ours: Sequence[Dict[str, Any]], theirs: Sequence[Dict[str, Any]]
) -> Dict[str, Any]:
    o_map = {_key(e): e for e in ours if e.get("date")}
    t_map = {_key(e): e for e in theirs if e.get("date")}
    both = sorted(set(o_map) & set(t_map))
    only_ours = sorted(set(o_map) - set(t_map))
    only_theirs = sorted(set(t_map) - set(o_map))
    level_diffs: List[Dict[str, Any]] = []
    for k in both:
        ol = o_map[k].get("level")
        tl = t_map[k].get("level")
        if ol is None or tl is None:
            continue
        if abs(float(ol) - float(tl)) / max(abs(float(ol)), 1e-9) > 0.005:
            level_diffs.append({"key": k, "ours": ol, "theirs": tl})
    return {
        "ours_count": len(ours),
        "theirs_count": len(theirs),
        "same_day_type_dir": len(both),
        "only_ours": only_ours,
        "only_theirs": only_theirs,
        "level_diffs": level_diffs,
    }


def _summarize_fvg_ob(ours_smc: Dict[str, Any], third: Dict[str, Any]) -> Dict[str, Any]:
    o_fvg = ours_smc.get("fvgs") or []
    o_ob = ours_smc.get("order_blocks") or []
    return {
        "fvg": {
            "ours": len(o_fvg),
            "theirs": len(third.get("fvgs") or []),
            "ours_sample": [
                {
                    "dir": x.get("direction"),
                    "low": x.get("low"),
                    "high": x.get("high"),
                    "status": x.get("status"),
                }
                for x in o_fvg[:5]
            ],
            "theirs_sample": (third.get("fvgs") or [])[:5],
        },
        "ob": {
            "ours": len(o_ob),
            "theirs": len(third.get("order_blocks") or []),
            "ours_sample": [
                {
                    "dir": x.get("direction"),
                    "low": x.get("low"),
                    "high": x.get("high"),
                    "status": x.get("status"),
                }
                for x in o_ob[:5]
            ],
            "theirs_sample": (third.get("order_blocks") or [])[:5],
            "theirs_error": third.get("ob_error"),
        },
    }


def build_report(
    bars: Sequence[Dict[str, Any]],
    *,
    swing_length: int,
    label: str,
) -> Dict[str, Any]:
    ours_full = _run_ours(bars)
    ours_smc = ours_full.get("smc") or {}
    third = _run_third_party(bars, swing_length=swing_length)
    ours_ev = _ours_events(ours_smc if isinstance(ours_smc, dict) else {})
    theirs_ev = third.get("events") or []
    return {
        "label": label,
        "bars": len(bars),
        "asof": bars[-1]["date"] if bars else None,
        "caveat": (
            "两边摆动点定义不同：自研=分形 ZigZag+ATR 破位缓冲；"
            "第三方=swing_length 窗口高低点 + close_break。"
            "事件日不完全一致是预期现象，本报告只做对照，不判定对错。"
        ),
        "ours": {
            "ok": bool(ours_full.get("ok")),
            "trend": ours_full.get("trend"),
            "structure_bias": (ours_smc or {}).get("structure_bias"),
            "last_event": (ours_smc or {}).get("last_event"),
            "events": ours_ev,
            "summary": (ours_smc or {}).get("summary"),
        },
        "smartmoneyconcepts": {
            "swing_length": swing_length,
            "swing_count": third.get("swing_count"),
            "events": theirs_ev,
            "last_event": theirs_ev[-1] if theirs_ev else None,
        },
        "event_compare": _compare_events(ours_ev, theirs_ev),
        "zones": _summarize_fvg_ob(ours_smc if isinstance(ours_smc, dict) else {}, third),
    }


def _print_report(rep: Dict[str, Any]) -> None:
    print("=" * 72)
    print(f"SMC 对照：{rep.get('label')}  bars={rep.get('bars')}  asof={rep.get('asof')}")
    print(rep.get("caveat"))
    print("-" * 72)
    ours = rep["ours"]
    print(
        f"[自研] ok={ours.get('ok')} trend={ours.get('trend')} "
        f"bias={ours.get('structure_bias')} events={len(ours.get('events') or [])}"
    )
    le = ours.get("last_event") or {}
    if le:
        print(
            f"  last_event: {le.get('type')}/{le.get('direction')} "
            f"key={le.get('event_key')} date={le.get('bar_date')} level={le.get('level')}"
        )
    print(f"  summary: {ours.get('summary')}")
    thr = rep["smartmoneyconcepts"]
    print(
        f"[第三方] swing_length={thr.get('swing_length')} "
        f"swings={thr.get('swing_count')} events={len(thr.get('events') or [])}"
    )
    tle = thr.get("last_event") or {}
    if tle:
        print(
            f"  last_event: {tle.get('type')}/{tle.get('direction')} "
            f"date={tle.get('date')} level={tle.get('level')}"
        )
    cmp_ = rep["event_compare"]
    print("-" * 72)
    print(
        f"事件交集(同日+类型+方向)={cmp_['same_day_type_dir']}  "
        f"仅自研={len(cmp_['only_ours'])}  仅第三方={len(cmp_['only_theirs'])}"
    )
    if cmp_["only_ours"][:8]:
        print("  仅自研:", ", ".join(str(x) for x in cmp_["only_ours"][:8]))
    if cmp_["only_theirs"][:8]:
        print("  仅第三方:", ", ".join(str(x) for x in cmp_["only_theirs"][:8]))
    if cmp_["level_diffs"][:5]:
        print("  价位差>0.5%:", cmp_["level_diffs"][:5])
    zones = rep["zones"]
    print(
        f"FVG 数量 自研={zones['fvg']['ours']} 第三方={zones['fvg']['theirs']} | "
        f"OB 数量 自研={zones['ob']['ours']} 第三方={zones['ob']['theirs']}"
    )
    if zones["ob"].get("theirs_error"):
        print("  第三方 OB 异常:", zones["ob"]["theirs_error"])
    print("=" * 72)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="自研 SMC vs smartmoneyconcepts 对照（只读）")
    parser.add_argument("--code", help="股票代码；省略则用合成行情")
    parser.add_argument("--bars", type=int, default=180, help="拉取/合成 K 线根数")
    parser.add_argument(
        "--swing-length",
        type=int,
        default=5,
        help="第三方 swing_highs_lows 窗口（默认 5，可试 2~50）",
    )
    parser.add_argument("--json-out", help="把完整报告写入 JSON 文件")
    args = parser.parse_args(list(argv) if argv is not None else None)

    _require_third_party()

    if args.code:
        bars = _load_bars_from_db(args.code, args.bars)
        label = f"code={str(args.code).zfill(6)}"
    else:
        bars = _synthetic_bars(max(80, int(args.bars)))
        label = "synthetic"

    rep = build_report(bars, swing_length=int(args.swing_length), label=label)
    _print_report(rep)
    if args.json_out:
        path = Path(args.json_out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(rep, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        print(f"已写入 {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
