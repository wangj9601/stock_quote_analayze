/**
 * 策略推荐页：日/周/月简报
 */
(function () {
  const API_BASE = (typeof Config !== "undefined" && Config.getApiBaseUrl)
    ? Config.getApiBaseUrl()
    : "";
  const OBSERVE_PERM = "channel.analyze.tab.recommend.btn.observe";

  const state = {
    _inited: false,
    source: "strategy",
    horizon: "daily",
    asof: null,
    brief: null,
    items: [],
    seq: 0,
    horizonSeq: 0,
    observed: new Set(),
    listNotice: "",
  };

  const HORIZON_WITHHELD = {
    week_not_closed: "本周尚未收盘，周推荐暂不出数（周五休市则在最后一个交易日出数）",
    month_not_closed: "本月尚未到月末交易日，月推荐暂不出数",
  };

  function fetchFn(url, options) {
    const opts = Object.assign({ skipRedirect: true }, options || {});
    if (typeof authFetch === "function") return authFetch(url, opts);
    if (typeof smartFetch === "function") return smartFetch(url, opts);
    return fetch(url, opts);
  }

  function esc(v) {
    return String(v == null ? "" : v)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function toast(msg, type) {
    if (window.CommonUtils && typeof CommonUtils.showToast === "function") {
      CommonUtils.showToast(msg, type || "info");
    } else {
      alert(msg);
    }
  }

  async function readError(res, fallback) {
    const json = await res.json().catch(() => null);
    const detail = json && (json.detail || json.message);
    if (typeof detail === "string" && detail) return detail;
    if (Array.isArray(detail) && detail.length) return detail.map((d) => d.msg || String(d)).join("；");
    return `${fallback}（HTTP ${res.status}）`;
  }

  function setBusy(btn, busy, busyText) {
    if (!btn) return;
    if (busy) {
      if (!btn.dataset.idleText) btn.dataset.idleText = btn.textContent;
      btn.disabled = true;
      btn.setAttribute("aria-busy", "true");
      if (busyText) btn.textContent = busyText;
    } else {
      btn.disabled = false;
      btn.removeAttribute("aria-busy");
      if (btn.dataset.idleText) btn.textContent = btn.dataset.idleText;
    }
  }

  function showTableMessage(msg, isError) {
    const tbody = document.getElementById("recommendTbody");
    if (tbody) {
      tbody.innerHTML = `<tr><td colspan="13" class="empty${isError ? " empty--error" : ""}">${esc(msg)}</td></tr>`;
    }
    renderMeta(null);
  }

  function collapseItems(items) {
    if (typeof StructureList === "undefined" || typeof StructureList.collapseStructureItems !== "function") {
      return items || [];
    }
    return StructureList.collapseStructureItems(items || []);
  }

  function structureTotal() {
    const idea = (document.getElementById("filterIdea") || {}).value || "";
    if (idea) return state.items.filter((it) => (it.idea_key || "") === idea).length;
    return collapseItems(state.items).length;
  }

  function renderMeta(shown) {
    const el = document.getElementById("recommendMeta");
    if (!el) return;
    const total = state.source === "structure" ? structureTotal() : state.items.length;
    if (shown == null || !total) {
      el.textContent = "";
      return;
    }
    el.textContent = shown === total ? `共 ${total} 条` : `筛选 ${shown} / ${total} 条`;
  }

  function authErrorMessage(status) {
    if (status === 401) return "未登录或登录已过期，请重新登录后再打开策略推荐";
    if (status === 403) return "无策略推荐权限，请联系管理员开通 channel.analyze.tab.recommend";
    return "加载失败（HTTP " + status + "）";
  }

  function scoreDetailLines(it) {
    const d = it && it.score_detail;
    if (!d || typeof d !== "object") return [];
    const lines = [];
    const n = Array.isArray(d.strategies) ? d.strategies.length : null;
    lines.push({
      k: "共振",
      v: d.resonance != null ? d.resonance : "-",
      tip: d.resonance_note || (n != null ? `策略数 ${n} × 10` : "命中策略数 × 10"),
    });
    lines.push({
      k: "质量",
      v: d.quality != null ? d.quality : "-",
      tip: d.quality_note || "归一化质量 min(分,100)×0.3",
    });
    lines.push({
      k: "立场",
      v: d.action_bonus != null ? d.action_bonus : "-",
      tip: d.action_note || "买入+15 / 观察+5 / 回避+0",
    });
    lines.push({
      k: "角色",
      v: d.role_bonus != null ? d.role_bonus : "-",
      tip: d.role_note || "龙头/中军小加分；板弱/E地板不加分",
    });
    if (d.theme_bonus != null && Number(d.theme_bonus) !== 0) {
      lines.push({
        k: "主题",
        v: d.theme_bonus,
        tip: d.theme_note || "月/周主题对齐加成",
      });
    }
    if (d.flow_bonus != null && Number(d.flow_bonus) !== 0) {
      lines.push({
        k: "资金轮动",
        v: d.flow_bonus,
        tip: d.flow_note || "主升确认或改善承接",
      });
    }
    if (d.s_base != null) {
      lines.push({
        k: "S_base",
        v: d.s_base,
        tip: "共振+质量+立场+角色(+主题)",
      });
    }
    if (d.s_sr != null) {
      lines.push({
        k: "S_sr",
        v: d.s_sr,
        tip: d.s_sr_note || "筹码峰价位贴合 0～100",
      });
    }
    if (d.e_slope != null) {
      lines.push({
        k: "E斜率",
        v: d.e_slope,
        tip: d.e_slope_note || "大盘/板斜率环境乘数",
      });
    }
    if (d.note) lines.push({ k: "备注", v: "", tip: d.note });
    return lines;
  }

  function scoreDetailText(it) {
    return scoreDetailLines(it)
      .map((x) => (x.v !== "" && x.v != null ? `${x.k}${x.v}（${x.tip}）` : `${x.k}：${x.tip}`))
      .join("；");
  }

  function renderScoreCell(it) {
    const score = it.recommend_score != null ? it.recommend_score : "-";
    const lines = scoreDetailLines(it);
    if (!lines.length) {
      return `<span class="score-total">${esc(score)}</span>`;
    }
    const tip = esc(scoreDetailText(it));
    const body = lines
      .map((x) => {
        const val = x.v === "" || x.v == null ? "<b></b>" : `<b>${esc(x.v)}</b>`;
        return `<div class="score-line" title="${esc(x.tip)}">
          <span class="score-k">${esc(x.k)}</span>${val}
          <span class="score-tip">${esc(x.tip)}</span>
        </div>`;
      })
      .join("");
    return `<details class="score-more">
        <summary title="${tip}" aria-label="推荐分 ${esc(score)}，得分明细"><span class="score-total">${esc(score)}</span><span class="score-toggle" aria-hidden="true"></span></summary>
        <div class="score-detail">${body}</div>
      </details>`;
  }

  const EVENT_ZH = {
    choch_bullish: "看涨性质转换（CHOCH）",
    choch_bearish: "看跌性质转换（CHOCH）",
    bos_bullish: "看涨结构突破（BOS）",
    bos_bearish: "看跌结构跌破（BOS）",
    structure_shift_unconfirmed: "结构转换未确认",
  };
  const FLOW_ZH = {
    main_uptrend: "主升确认",
    reversal_alert: "反转预警",
    weak_inflow: "弱势流入",
    ebb_exit: "退潮离场",
    left_ambush: "左侧潜伏",
    bleeding: "持续失血",
    improve_bid: "改善承接",
    improve_hollow: "改善中空",
  };
  const REASON_ZH = {
    rs_missing: "相对强度评级缺失，只列入观察",
    left_ambush: "落后但资金回流，轨迹未进入改善前只观察",
    away_from_zone: "现价不在看涨订单块或未回补缺口内",
    limit_up: "涨停，不作为可执行",
    stock_smc_bear: "个股当日结构事件看跌",
    board_gate_avoid: "板块短线闸门为回避，买入改为观察",
    board_gate_watch: "板块短线闸门为观望，买入改为观察",
    flow_rotation_risk: "行业资金×轮动交叉信号为风险",
    style_index_bear: "对应风格指数立场走弱",
    style_smc_bear: "对应风格指数当日结构看跌",
    below_bull_ob: "收盘跌破看涨订单块下沿",
    stock_flow_out: "个股主力净流入为负",
    midlong_avoid_medium: "中长线闸门回避，中线思路改为观察",
    late_upper_shadow: "尾盘长上影，降为观察",
    late_false_break: "尾盘假突破，降为观察",
    out_of_weekly_pool: "不在周观察池内",
    market_bear: "大盘立场走弱",
    board_weak: "板块短窗斜率过弱",
    e_slope_floor: "环境乘数触及地板",
    theme_board_cap: "同一主题板块名额已满",
    volume_quiet: "截至日量能未放大到 1.5 倍均量",
    volume_heavy: "回踩日放量且收盘低于开盘",
    volume_chase: "没有结构事件却放量，视为追高",
    room_tight: "现价距离此前 20 日高点不足 5%",
    csb_lps_below_ob: "回踩收盘未守住看涨订单块",
  };
  const ZONE_ZH = {
    smc_ob: "看涨订单块（OB）",
    smc_fvg: "看涨未回补缺口（FVG）",
    smc_level: "突破位到收盘的价带",
    smc_swing: "被突破摆动高点下方",
  };
  const STANCE_ZH = { bull: "走强", bear: "走弱", neutral: "中性" };

  function pushDetail(rows, group, en, zh, value, param) {
    if (value == null || value === "") return;
    rows.push({ group: group, en: en, zh: zh, value: String(value), param: param || "" });
  }

  function moneyText(value) {
    const num = Number(value);
    if (!Number.isFinite(num)) return "";
    const sign = num < 0 ? "-" : "";
    const abs = Math.abs(num);
    if (abs >= 1e8) return `${sign}${(abs / 1e8).toFixed(2)} 亿元`;
    if (abs >= 1e4) return `${sign}${(abs / 1e4).toFixed(2)} 万元`;
    return `${sign}${abs.toFixed(0)} 元`;
  }

  function zoneSpan(zone) {
    if (!zone || typeof zone !== "object") return "";
    if (zone.low != null && zone.high != null) return `${zone.low} ~ ${zone.high}`;
    if (zone.price != null) return String(zone.price);
    return "";
  }

  function strategyDetailRows(it) {
    const rows = [];
    const strategies = Array.isArray(it.strategies) ? it.strategies : [];
    pushDetail(rows, "策略", "primary_strategy", "主策略", it.primary_strategy, strategies.join("、"));
    if (strategies.length) pushDetail(rows, "策略", "strategies", "共振策略", strategies.join("、"), "命中策略数 × 10 进入共振分");
    const d = it.score_detail && typeof it.score_detail === "object" ? it.score_detail : {};
    [
      ["resonance", "共振分", d.resonance_note],
      ["quality", "质量分", d.quality_note],
      ["action_bonus", "立场加分", d.action_note],
      ["role_bonus", "角色加分", d.role_note],
      ["theme_bonus", "主题加分", d.theme_note],
      ["flow_bonus", "资金轮动加分", d.flow_note],
      ["s_base", "基础分", "共振 + 质量 + 立场 + 角色 + 主题 + 资金轮动"],
      ["s_sr", "筹码峰贴合", d.s_sr_note],
      ["e_slope", "环境乘数", d.e_slope_note],
    ].forEach(([key, zh, param]) => {
      if (d[key] == null) return;
      const en = key === "s_base" ? "S_base" : key === "s_sr" ? "S_sr" : key === "e_slope" ? "E_slope" : key;
      pushDetail(rows, "得分", en, zh, d[key], param);
    });
    pushDetail(rows, "得分", "S_total", "推荐分", it.recommend_score, "max(0, (0.7×S_base + 0.3×S_sr) × E_slope)");
    const evidence = it.evidence && typeof it.evidence === "object" ? it.evidence : {};
    const eInfo = evidence.e_slope && typeof evidence.e_slope === "object" ? evidence.e_slope : {};
    pushDetail(rows, "环境", "E_market", "大盘环境乘数", eInfo.e_market, "沪深300近20日斜率映射");
    pushDetail(rows, "环境", "E_board", "板块环境乘数", eInfo.e_board, "与大盘取较小值");
    pushDetail(rows, "环境", "board_slope_20", "板块20日斜率", eInfo.board_slope_20, eInfo.floor != null ? `地板 ${eInfo.floor}` : "");
    if ("floor_hit" in eInfo) pushDetail(rows, "环境", "floor_hit", "环境乘数触及地板", eInfo.floor_hit ? "是" : "否", "");
    pushDetail(rows, "环境", "regime", "场景", it.regime || evidence.regime, "");
    pushDetail(rows, "环境", "market_stance", "大盘立场", STANCE_ZH[evidence.market_stance] || evidence.market_stance, "");
    const boardEnv = it.board_env && typeof it.board_env === "object" ? it.board_env : {};
    const slopes = boardEnv.slopes && typeof boardEnv.slopes === "object" ? boardEnv.slopes : {};
    Object.keys(slopes).forEach((window) => {
      const payload = slopes[window];
      const slope = payload && typeof payload === "object" ? payload.sector_slope : payload;
      pushDetail(rows, "板块", `sector_slope_${window}`, `板块${window}日斜率`, slope, "");
    });
    const fund = boardEnv.fund_flow && typeof boardEnv.fund_flow === "object" ? boardEnv.fund_flow : {};
    pushDetail(rows, "板块", "board_main_net_inflow", "行业主力净流入", moneyText(fund.main_net_inflow), fund.trade_date || "");
    const ctx = evidence.context && typeof evidence.context === "object" ? evidence.context : {};
    const style = ctx.style_index && typeof ctx.style_index === "object" ? ctx.style_index : {};
    pushDetail(rows, "环境", style.ts_code || "style_index", "风格指数", style.name || style.ts_code, STANCE_ZH[ctx.style_stance] || ctx.style_stance || "");
    pushDetail(rows, "环境", "gate_short", "短线闸门", ctx.gate_short, "");
    pushDetail(rows, "环境", "gate_mid", "中长线闸门", ctx.gate_mid, "");
    if (ctx.signal_key || ctx.signal_label) {
      pushDetail(rows, "环境", ctx.signal_key || "flow_signal", FLOW_ZH[ctx.signal_key] || "行业资金×轮动", ctx.signal_key || ctx.signal_label, ctx.signal_label || "");
    }
    if ("stock_smc_bear" in ctx) pushDetail(rows, "环境", "stock_smc_bear", "个股结构看跌", ctx.stock_smc_bear ? "是" : "否", "");
    if ("below_bull_ob" in ctx) pushDetail(rows, "环境", "below_bull_ob", "收盘在看涨订单块下方", ctx.below_bull_ob ? "是" : "否", "");
    if (ctx.stock_flow != null || "stock_flow_out" in ctx) {
      pushDetail(rows, "环境", "main_net_inflow", "主力净流入", moneyText(ctx.stock_flow) || (ctx.stock_flow_out ? "流出" : "未流出"), "小于 0 记为 stock_flow_out");
    }
    const quote = it.quote && typeof it.quote === "object" ? it.quote : {};
    pushDetail(rows, "价位", "close", "收盘", quote.close, "");
    if (quote.pct_chg != null) pushDetail(rows, "价位", "pct_chg", "涨跌幅", `${quote.pct_chg}%`, "");
    if (quote.n_day_gain_pct != null) pushDetail(rows, "价位", "n_day_gain", "近端涨幅", `${quote.n_day_gain_pct}%`, "防追高用");
    if ("is_limit_up" in quote) pushDetail(rows, "价位", "limit_up", "涨停", quote.is_limit_up ? "是" : "否", "");
    if (it.buy_zone) pushDetail(rows, "价位", (it.buy_zone && it.buy_zone.source) || "buy_zone", ZONE_ZH[(it.buy_zone || {}).source] || "买区", zoneSpan(it.buy_zone), ZONE_ZH[(it.buy_zone || {}).source] || "");
    if (it.stop_zone) pushDetail(rows, "价位", "stop", "止损", zoneSpan(it.stop_zone) || it.stop_zone.price, (it.stop_zone || {}).source || "");
    pushDetail(rows, "结论", "position_hint", "仓位提示", it.position_hint, "");
    const gmsSt = evidence.gms_structure && typeof evidence.gms_structure === "object" ? evidence.gms_structure : {};
    const gmsTagZh = {
      right_resonance: "右侧共振",
      left_ob_hold: "看涨订单块承接",
      weekly_hold: "周线承接",
      weekly_bear: "周线看跌，右侧仅短线",
      urt_bos: "趋势延续",
      urt_choch: "结构转多",
      csb_probe_ob: "订单块承接",
      csb_breakout: "突破共振",
      csb_swing_open: "摆动高点未破",
      csb_lps_ob: "回踩订单块",
      sbbr_turn: "箱体内结构转多",
      sbbr_ob: "订单块与防守区重合",
      sbbr_scale_out: "看跌结构先减仓",
      sbbr_box_confirm: "结构确认箱体上沿",
    }[gmsSt.tag] || "";
    if (gmsTagZh) {
      pushDetail(rows, "结构", "gms_tag", "结构价位", gmsTagZh, EVENT_ZH[gmsSt.recent_bull_key] || EVENT_ZH[gmsSt.weekly_event_key] || "");
    }
    if (gmsSt.weekly_event_key) {
      pushDetail(rows, "结构", "weekly_event_key", "周线结构", EVENT_ZH[gmsSt.weekly_event_key] || gmsSt.weekly_event_key, "");
    }
    if (gmsSt.gms_left_same_direction) {
      pushDetail(rows, "结构", "gms_left_same_direction", "与GMS左侧", "同向", "");
    }
    (it.constraint_reasons || []).forEach((reason) => {
      pushDetail(rows, "降级", reason, REASON_ZH[reason] || "约束", "触发", REASON_ZH[reason] || "");
    });
    return rows;
  }

  function structureDetailRows(it) {
    if (Array.isArray(it.indicators) && it.indicators.length) return it.indicators;
    const rows = [];
    pushDetail(rows, "思路", "idea", "思路", it.idea_name, it.idea_key || "");
    pushDetail(rows, "行业", it.signal_key || "flow_signal", FLOW_ZH[it.signal_key] || "行业资金×相对轮动", it.signal_key || it.signal_label, it.signal_label || "");
    pushDetail(rows, "行业", "role", "板块角色", it.role_label || it.role, it.role || "");
    pushDetail(rows, "强度", "RS Rating", "相对强度评级", it.rs_rating != null ? it.rs_rating : "缺失", "轮动修复低于 50 剔除；主升回踩可执行需 ≥ 80");
    const quote = it.quote && typeof it.quote === "object" ? it.quote : {};
    pushDetail(rows, "价位", "close", "收盘", quote.close, "");
    if (it.buy_zone) pushDetail(rows, "价位", (it.buy_zone || {}).source || "buy_zone", ZONE_ZH[(it.buy_zone || {}).source] || "买区", zoneSpan(it.buy_zone), "");
    if (it.stop_zone) pushDetail(rows, "价位", "stop", "失效位", it.stop_zone.price, "下沿 × 0.99");
    pushDetail(rows, "结论", "position_hint", "仓位提示", it.position_hint, it.strategy_overlap ? "同时有策略买点" : "");
    (it.constraint_reasons || []).forEach((reason) => {
      const zh = REASON_ZH[reason] || EVENT_ZH[reason] || reason;
      pushDetail(rows, "降级", reason, zh, "触发", REASON_ZH[reason] || "");
    });
    return rows;
  }

  function detailRowsFor(it) {
    if (Array.isArray(it.indicators) && it.indicators.length) return it.indicators;
    return state.source === "structure" ? structureDetailRows(it) : strategyDetailRows(it);
  }

  function formatFactValue(row) {
    const en = String(row.en || "");
    const zh = String(row.zh || "");
    let value = String(row.value == null ? "" : row.value);
    if (!value || value === "触发") return "";
    if (value === en && zh) return zh;
    const num = Number(value);
    if (Number.isFinite(num) && value.includes(".") && (Math.abs(num) < 0.01 || value.split(".")[1].length > 4)) {
      const abs = Math.abs(num);
      if (abs !== 0 && abs < 0.0001) return num.toExponential(2);
      return String(Number(num.toPrecision(4)));
    }
    return value;
  }

  function factValueTone(row, shown) {
    const en = String(row.en || "");
    const text = String(shown || "").trim();
    if (en === "volume_judge" || en === "space_judge") {
      return text === "通过" ? "is-pass" : "";
    }
    if (en === "action" || en === "stance" || text === "可执行" || text === "买入") {
      if (text === "可执行" || text === "买入") return "is-buy";
      if (text === "观察") return "is-watch";
      if (text === "回避") return "is-avoid";
    }
    if (text === "可执行") return "is-buy";
    if (text === "观察") return "is-watch";
    if (text === "回避") return "is-avoid";
    if (text === "通过") return "is-pass";
    return "";
  }

  function stanceChipClass(action) {
    if (action === "buy") return "is-buy";
    if (action === "avoid") return "is-avoid";
    return "is-watch";
  }

  function factHint(row, shown) {
    const param = String(row.param || "").trim();
    const zh = String(row.zh || "").trim();
    const en = String(row.en || "");
    if (!param || param === shown || param === zh || param === en) return "";
    if (en.indexOf("sector_slope") === 0 || en === "board_slope_20") {
      return `${param ? param + "。" : ""}正数表示这段价格整体向上，越接近 0 越接近走平。`;
    }
    return param;
  }

  function reasonSentences(it, rows) {
    const seen = new Set();
    const out = [];
    const push = (text) => {
      const line = String(text || "").trim();
      if (!line || seen.has(line)) return;
      seen.add(line);
      out.push(line);
    };
    (it.constraint_reasons || []).forEach((key) => push(REASON_ZH[key] || key));
    rows.forEach((row) => {
      if (row.group === "降级" || row.value === "触发") push(REASON_ZH[row.en] || row.zh || row.param);
    });
    return out;
  }

  function leadParagraph(it, rows) {
    const name = it.name || it.code || "这只股票";
    const source = state.source === "structure" ? (it.idea_name || "结构资金") : "策略买点";
    const stance = it.stance || (it.action === "buy" ? "买入" : it.action === "avoid" ? "回避" : "观察");
    const reasons = reasonSentences(it, rows);
    let text = `${name}在「${source}」里的立场是${stance}。`;
    if (reasons.length) {
      text += stance === "买入" ? "同时记下这些约束：" : "没有做成可执行，是因为：";
      text += reasons.join("；") + "。";
    } else if (it.action === "buy" || stance === "买入") {
      text += "当时的闸门、结构和价位都允许按规则执行。";
    }
    if (it.position_hint && it.position_hint !== "可执行" && it.position_hint !== "观察" && it.position_hint !== stance) {
      text += `仓位提示是「${it.position_hint}」。`;
    }
    return text;
  }

  function scoreSentence(rows) {
    const find = (en) => rows.find((row) => row.en === en);
    const total = find("S_total");
    if (!total) return "";
    const base = find("S_base");
    const sr = find("S_sr");
    const e = find("E_slope");
    const bits = [`推荐分是 ${total.value}`];
    if (base && sr && e) {
      bits.push(`由基础分 ${base.value}、筹码贴合 ${sr.value}、环境乘数 ${e.value} 合成：max(0, (0.7×基础分 + 0.3×筹码贴合) × 环境乘数)`);
    }
    return bits.join("。") + "。";
  }

  const DETAIL_GROUP_ORDER = ["思路", "策略", "得分", "行业", "强度", "结构", "价位", "量能", "空间", "周期", "环境", "板块", "结论"];

  function renderDetailBody(it, rows) {
    const visible = rows.filter((row) => {
      if (row.group === "降级" || row.value === "触发") return false;
      if (row.en === "position_hint") return false;
      const shown = formatFactValue(row);
      return Boolean(shown);
    });
    const groups = [];
    visible.forEach((row) => {
      const name = row.group || "其他";
      let bucket = groups.find((g) => g.name === name);
      if (!bucket) {
        bucket = { name, rows: [] };
        groups.push(bucket);
      }
      bucket.rows.push(row);
    });
    groups.sort((a, b) => {
      const ia = DETAIL_GROUP_ORDER.indexOf(a.name);
      const ib = DETAIL_GROUP_ORDER.indexOf(b.name);
      return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib);
    });
    const lead = leadParagraph(it, rows);
    const score = scoreSentence(rows);
    const sections = groups.map((group) => {
      const facts = group.rows.map((row) => {
        const shown = formatFactValue(row);
        const hint = factHint(row, shown);
        const en = String(row.en || "");
        const showEn = en && en !== shown && en !== row.zh;
        const tone = factValueTone(row, shown);
        return `<div class="detail-fact">
          <div class="detail-fact-name">${esc(row.zh || en)}${showEn ? `<code>${esc(en)}</code>` : ""}</div>
          <div class="detail-fact-value${tone ? ` ${tone}` : ""}">${esc(shown)}</div>
          ${hint ? `<p>${esc(hint)}</p>` : ""}
        </div>`;
      }).join("");
      return `<section class="detail-group"><h4>${esc(group.name)}</h4>${facts}</section>`;
    }).join("");
    return `<p class="detail-lead">${esc(lead)}</p>${score ? `<p class="detail-score">${esc(score)}</p>` : ""}${sections}`;
  }

  function openDetail(code) {
    const visible = filteredItems();
    const it = visible.find((row) => String(row.code) === String(code))
      || state.items.find((row) => String(row.code) === String(code));
    const dialog = document.getElementById("recommendDetail");
    const title = document.getElementById("recommendDetailTitle");
    const sub = document.getElementById("recommendDetailSub");
    const meta = document.getElementById("recommendDetailMeta");
    const body = document.getElementById("recommendDetailBody");
    if (!it || !dialog || !body) return;
    if (title) title.textContent = `${it.name || ""} ${it.code || ""}`.trim() || "推导明细";
    if (sub) {
      const bits = [state.source === "structure" ? (it.idea_name || "结构资金") : "策略买点"];
      if (it.industry || it.board_name) bits.push(it.industry || it.board_name);
      if (it.role_label) bits.push(it.role_label);
      sub.textContent = bits.join(" · ");
    }
    if (meta) {
      const chips = [];
      const stance = it.stance || (it.action === "buy" ? "买入" : it.action === "avoid" ? "回避" : "观察");
      chips.push(`<span class="recommend-detail-chip ${stanceChipClass(it.action)}">${esc(stance)}</span>`);
      if (it.position_hint && it.position_hint !== stance) {
        chips.push(`<span class="recommend-detail-chip">${esc(it.position_hint)}</span>`);
      }
      meta.innerHTML = chips.join("");
      meta.hidden = chips.length === 0;
    }
    body.innerHTML = renderDetailBody(it, detailRowsFor(it));
    if (typeof dialog.showModal === "function" && !dialog.open) dialog.showModal();
    try {
      body.focus({ preventScroll: true });
    } catch (_) {
      /* ignore */
    }
  }

  function zoneText(z) {
    if (!z || typeof z !== "object") return "-";
    const bits = [];
    if (z.low != null) bits.push(z.low);
    if (z.price != null) bits.push(z.price);
    if (z.high != null) bits.push(z.high);
    return esc(bits.length ? bits.join("~") : (z.label || "-"));
  }

  function stanceTag(action, stance) {
    const a = action || "watch";
    const cls = a === "buy" ? "tag-buy" : a === "avoid" ? "tag-avoid" : "tag-watch";
    return `<span class="tag ${cls}">${esc(stance || a)}</span>`;
  }

  function roleTag(role, label) {
    const r = role || "normal";
    const cls = r === "leader" ? "tag-leader" : r === "mid" ? "tag-mid" : "tag-normal";
    return `<span class="tag ${cls}">${esc(label || r)}</span>`;
  }

  function nearestAsof(picked) {
    const dates = state.asofDates || [];
    if (!dates.length) return null;
    if (!picked) return dates[0];
    if (dates.indexOf(picked) >= 0) return picked;
    const older = dates.find((day) => day <= picked);
    return older || dates[dates.length - 1];
  }

  function setAsofHint(picked, snapped) {
    const hint = document.getElementById("asofHint");
    if (!hint) return;
    if (picked && snapped && picked !== snapped) {
      hint.textContent = `所选日没有清单，已改到 ${snapped}`;
    } else {
      hint.textContent = "";
    }
  }

  async function loadAsofDates() {
    try {
      const path = state.source === "structure"
        ? "/api/recommend/structure-ideas/asof-dates?limit=2000"
        : `/api/recommend/asof-dates?horizon=${encodeURIComponent(state.horizon)}&limit=2000`;
      const res = await fetchFn(`${API_BASE}${path}`);
      if (res.status === 401 || res.status === 403) {
        showTableMessage(authErrorMessage(res.status), true);
        return;
      }
      const json = await res.json().catch(() => ({}));
      const dates = (json && json.data) || [];
      const input = document.getElementById("asofSelect");
      if (!input) return;
      state.asofDates = dates;
      if (!dates.length) {
        input.value = "";
        input.disabled = true;
        state.asof = null;
        setAsofHint("", "");
        return;
      }
      input.disabled = false;
      input.min = dates[dates.length - 1];
      input.max = dates[0];
      const keep = state.asof && dates.indexOf(state.asof) >= 0 ? state.asof : dates[0];
      input.value = keep;
      state.asof = keep;
      setAsofHint("", keep);
    } catch (err) {
      console.error("[recommend] loadAsofDates", err);
      showTableMessage("加载日期列表失败，请检查后端是否已启动", true);
    }
  }

  async function loadBrief() {
    const seq = ++state.seq;
    const btnRefresh = document.getElementById("btnRefresh");
    setBusy(btnRefresh, true, "加载中…");
    showTableMessage("加载中…");
    state.listNotice = "";
    let url = `${API_BASE}/api/recommend/brief?horizon=${encodeURIComponent(state.horizon)}`;
    if (state.asof) url += `&asof_date=${encodeURIComponent(state.asof)}`;
    try {
      const res = await fetchFn(url);
      if (seq !== state.seq) return;
      if (res.status === 401 || res.status === 403) {
        state.brief = null;
        state.items = [];
        renderSummary();
        renderRisk();
        showTableMessage(authErrorMessage(res.status), true);
        return;
      }
      if (res.status === 404) {
        state.brief = null;
        state.items = [];
        render();
        showTableMessage("暂无该日期简报，请等待日终生成或联系管理员重跑");
        return;
      }
      const json = await res.json().catch(() => ({}));
      if (seq !== state.seq) return;
      if (!res.ok || !json.success) {
        const detail = json && (json.detail || json.message);
        showTableMessage(typeof detail === "string" && detail ? detail : authErrorMessage(res.status), true);
        return;
      }
      state.brief = json.data;
      state.asof = state.brief.asof_date || state.asof;
      state.items = Array.isArray(state.brief.items) ? state.brief.items : [];
      render();
    } catch (err) {
      if (seq !== state.seq) return;
      console.error("[recommend] loadBrief", err);
      showTableMessage("加载简报失败，请检查网络或后端服务", true);
    } finally {
      if (seq === state.seq) setBusy(btnRefresh, false);
    }
  }

  function filteredItems() {
    const action = (document.getElementById("filterAction") || {}).value || "";
    const role = (document.getElementById("filterRole") || {}).value || "";
    const idea = (document.getElementById("filterIdea") || {}).value || "";
    const matched = state.items.filter((it) => {
      if (action && (it.action || "") !== action) return false;
      if (role && (it.role || "normal") !== role) return false;
      if (state.source === "structure" && idea && (it.idea_key || "") !== idea) return false;
      return true;
    });
    if (state.source === "structure" && !idea) return collapseItems(matched);
    return matched;
  }

  function renderSummary() {
    const b = state.brief || {};
    const summary = b.summary || {};
    const counts = summary.counts || {};
    const market = (summary.market && summary.market.stance) || b.market_stance || "-";
    const regimeObj = summary.regime || {};
    const regime =
      (typeof regimeObj === "object" ? regimeObj.regime : regimeObj) ||
      b.regime ||
      "-";
    const el = (id, v) => {
      const n = document.getElementById(id);
      if (n) n.textContent = v == null ? "-" : String(v);
    };
    el("sumMarket", market);
    el("sumRegime", regime);
    el("sumExec", counts.executable != null ? counts.executable : state.items.filter((x) => x.action === "buy").length);
    el("sumWatch", counts.watch != null ? counts.watch : state.items.filter((x) => x.action !== "buy").length);
    el("sumPlan", b.plan_for || "-");
    const windowBits = [];
    if (summary.publish_window) windowBits.push(summary.publish_window);
    if (b.late_run || summary.late_run) windowBits.push("尾盘确认");
    if (summary.config && summary.config.defense_mode) windowBits.push("弱势压缩Top");
    const breadth = summary.context && summary.context.flow_breadth;
    if (breadth && breadth.defense) windowBits.push("资金广度转弱");
    el("sumWindow", windowBits.join(" · ") || "-");
    el("sumNote", summary.disclaimer || "-");
  }

  function renderTable() {
    const tbody = document.getElementById("recommendTbody");
    if (!tbody) return;
    const rows = filteredItems();
    renderMeta(rows.length);
    if (!rows.length) {
      const filtered = state.items.length > 0;
      let msg = "该简报没有推荐条目";
      if (state.listNotice && !filtered) {
        msg = state.listNotice;
      } else if (filtered) {
        msg = state.source === "structure"
          ? "当前思路 / 立场 / 角色筛选下无条目，可放宽筛选条件"
          : "当前立场 / 角色筛选下无条目，可放宽筛选条件";
      } else if (state.source === "structure") {
        msg = "该日结构资金清单为空，可点「重新计算」生成";
      }
      tbody.innerHTML = `<tr><td colspan="13" class="empty">${msg}</td></tr>`;
      return;
    }
    const allowObserve = canObserve();
    tbody.innerHTML = rows
      .map((it) => {
        const code = it.code || "";
        const name = it.name || "";
        const strategies = (it.strategies || []).join(",") || "-";
        const industry = it.industry || it.board_name || it.board_code || "-";
        const ctx = (it.evidence && it.evidence.context) || {};
        const signalLabel = ctx.signal_label || "";
        const regime = it.regime || ((it.evidence || {}).regime) || "-";
        const summary = String(it.summary || "");
        const summaryShort = summary.length > 80 ? `${summary.slice(0, 80)}…` : summary;
        let opBtn = `<button type="button" class="rsa-op" data-act="detail" data-code="${esc(code)}">明细</button>`;
        if (state.observed.has(code)) {
          opBtn += `<button type="button" class="rsa-op is-added" disabled>已加入</button>`;
        } else if (allowObserve) {
          opBtn += `<button type="button" class="rsa-op rsa-op--primary" data-act="observe" data-code="${esc(code)}" data-name="${esc(name)}" aria-label="将 ${esc(name || code)} 加入交易观察">加入观察</button>`;
        }
        return `<tr>
          <td class="code-cell"><span class="recommend-code">${esc(code)}</span></td>
          <td class="name-cell">${esc(name || "-")}${state.source === "structure" && it.idea_name ? `<div class="recommend-signal">${esc(it.idea_name)}${it.strategy_overlap ? " · 同时有策略买点" : ""}</div>` : ""}${it.position_hint && it.position_hint !== "可执行" && it.position_hint !== "观察" ? `<div class="recommend-signal">${esc(it.position_hint)}</div>` : ""}</td>
          <td>${stanceTag(it.action, it.stance)}</td>
          <td>${roleTag(it.role, it.role_label)}</td>
          <td>${esc(it.primary_strategy || "-")}</td>
          <td>${esc(strategies)}</td>
          <td>${esc(regime)}</td>
          <td>${esc(industry)}${signalLabel ? `<div class="recommend-signal">${esc(signalLabel)}</div>` : ""}</td>
          <td class="score-cell">${renderScoreCell(it)}</td>
          <td class="num">${zoneText(it.buy_zone)}</td>
          <td class="num">${zoneText(it.stop_zone)}</td>
          <td class="summary-cell"${summary.length > 80 ? ` title="${esc(summary)}"` : ""}>${esc(summaryShort || "-")}</td>
          <td class="col-ops">${opBtn}</td>
        </tr>`;
      })
      .join("");
  }

  function renderRisk() {
    const section = document.getElementById("riskSection");
    const list = document.getElementById("riskList");
    const risks = (state.brief && state.brief.risk_observe) || [];
    if (!section || !list) return;
    if (!risks.length) {
      section.hidden = true;
      list.innerHTML = "";
      return;
    }
    section.hidden = false;
    list.innerHTML = risks
      .map((r) => `<li><span class="risk-stock">${esc(r.name || "")}<span class="risk-code">${esc(r.code || "")}</span></span>${esc(r.note || r.kind || "")}</li>`)
      .join("");
  }

  function render() {
    renderSummary();
    renderTable();
    renderRisk();
  }

  function canObserve() {
    const pe = window.PermissionEngine;
    if (!pe || typeof pe.has !== "function") return true;
    if (!pe.permissions || pe.permissions.size === 0) return true;
    return pe.has(OBSERVE_PERM);
  }

  async function addObserve(btn) {
    const code = btn.getAttribute("data-code");
    const name = btn.getAttribute("data-name");
    setBusy(btn, true, "加入中…");
    try {
      const res = await fetchFn(`${API_BASE}/api/recommend/add-observe`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          code,
          name,
          asof_date: state.asof,
          horizon: state.horizon,
        }),
      });
      if (!res.ok) {
        toast(await readError(res, "加入观察失败"), "error");
        setBusy(btn, false);
        return;
      }
      const json = await res.json().catch(() => ({}));
      if (json.success === false) {
        toast(json.detail || json.message || "加入观察失败", "error");
        setBusy(btn, false);
        return;
      }
      state.observed.add(code);
      btn.removeAttribute("data-act");
      btn.removeAttribute("aria-busy");
      btn.classList.remove("rsa-op--primary");
      btn.classList.add("is-added");
      btn.textContent = "已加入";
      toast(`已将 ${name || code} 加入交易观察`, "success");
    } catch (err) {
      console.error("[recommend] addObserve", err);
      toast("加入观察失败，请检查网络或后端服务", "error");
      setBusy(btn, false);
    }
  }

  function exportUrl(kind) {
    let url = `${API_BASE}/api/recommend/export/${kind}?horizon=${encodeURIComponent(state.horizon)}`;
    if (state.asof) url += `&asof_date=${encodeURIComponent(state.asof)}`;
    return url;
  }

  async function downloadExport(kind, btn) {
    if (!state.brief) {
      toast("当前没有可导出的简报", "warning");
      return;
    }
    setBusy(btn, true, "导出中…");
    try {
      const res = await fetchFn(exportUrl(kind));
      if (!res.ok) {
        toast(await readError(res, "导出失败"), "error");
        return;
      }
      const blob = await res.blob();
      const a = document.createElement("a");
      const cd = res.headers.get("Content-Disposition") || "";
      const m = /filename=\"?([^\";]+)\"?/.exec(cd);
      a.href = URL.createObjectURL(blob);
      a.download = m ? m[1] : `recommend_${state.horizon}.${kind === "pdf" ? "pdf" : "xlsx"}`;
      a.click();
      URL.revokeObjectURL(a.href);
    } catch (err) {
      console.error("[recommend] export", err);
      toast("导出失败，请检查网络或后端服务", "error");
    } finally {
      setBusy(btn, false);
    }
  }

  function horizonLabel(hz) {
    if (hz === "weekly") return "每周推荐";
    if (hz === "monthly") return "每月推荐";
    return "每日推荐";
  }

  async function recomputeStructure() {
    const btn = document.getElementById("btnRecomputeStructure");
    const btnRefresh = document.getElementById("btnRefresh");
    if (btn && btn.disabled) return;
    const asof = state.asof || "";
    const hz = state.horizon || "daily";
    const dayText = asof || "最近交易日";
    const closeHint = hz === "daily"
      ? ""
      : `${horizonLabel(hz)}未到收盘日时，重算后仍按规则暂不出数。`;
    const ok = window.confirm(
      `将按截至日 ${dayText} 重新计算结构资金清单，并覆盖该日已有结果。每日、每周、每月读取同一份截至日清单。${closeHint}是否继续？`
    );
    if (!ok) return;
    setBusy(btn, true, "计算中…");
    if (btnRefresh) btnRefresh.disabled = true;
    showTableMessage("正在重新计算结构资金清单…");
    try {
      const res = await fetchFn(`${API_BASE}/api/recommend/structure-ideas/recompute`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          asof_date: asof || null,
          horizon: hz,
        }),
      });
      if (res.status === 401 || res.status === 403) {
        showTableMessage(authErrorMessage(res.status), true);
        return;
      }
      const json = await res.json().catch(() => ({}));
      if (!res.ok || !json.success) {
        const detail = json && (json.detail || json.message);
        const msg = typeof detail === "string" && detail ? detail : `重新计算失败（HTTP ${res.status}）`;
        toast(msg, "error");
        showTableMessage(msg, true);
        return;
      }
      const data = json.data || {};
      if (data.asof_date) state.asof = data.asof_date;
      await loadAsofDates();
      await loadStructure();
      const withheldMsg = HORIZON_WITHHELD[data.withheld] || "";
      if (withheldMsg) {
        toast(`已重新计算 ${data.asof_date || dayText} 的结构资金清单。${withheldMsg}`, "info");
      } else {
        toast(`已重新计算 ${data.asof_date || dayText} 的结构资金清单`, "success");
      }
    } catch (err) {
      console.error("[recommend] recomputeStructure", err);
      toast("重新计算失败，请检查网络或后端服务", "error");
      showTableMessage("结构资金重新计算失败，请检查网络或后端服务", true);
    } finally {
      setBusy(btn, false);
      if (btnRefresh) btnRefresh.disabled = false;
    }
  }

  async function loadStructure() {
    const seq = ++state.seq;
    const btnRefresh = document.getElementById("btnRefresh");
    setBusy(btnRefresh, true, "加载中…");
    showTableMessage("加载中…");
    state.listNotice = "";
    let url = `${API_BASE}/api/recommend/structure-ideas?horizon=${encodeURIComponent(state.horizon || "daily")}`;
    if (state.asof) url += `&asof_date=${encodeURIComponent(state.asof)}`;
    try {
      const res = await fetchFn(url);
      if (seq !== state.seq) return;
      if (res.status === 401 || res.status === 403) {
        state.brief = null;
        state.items = [];
        renderSummary();
        renderRisk();
        showTableMessage(authErrorMessage(res.status), true);
        return;
      }
      if (res.status === 404) {
        state.brief = null;
        state.items = [];
        render();
        showTableMessage("暂无该日期结构资金清单，可点「重新计算」生成");
        return;
      }
      const json = await res.json().catch(() => ({}));
      if (seq !== state.seq) return;
      const data = json.data || {};
      const withheldMsg = HORIZON_WITHHELD[data.withheld] || "";
      if (withheldMsg) {
        state.asof = data.asof_date || state.asof;
        state.items = [];
        state.listNotice = withheldMsg;
        state.brief = {
          asof_date: state.asof,
          summary: {
            disclaimer: withheldMsg,
            counts: { executable: 0, watch: 0 },
          },
        };
        render();
        return;
      }
      const ideas = Array.isArray(data.ideas) ? data.ideas : [];
      const items = [];
      ideas.forEach((idea) => {
        (idea.items || []).forEach((it) => items.push(it));
      });
      const collapsed = collapseItems(items);
      state.asof = data.asof_date || state.asof;
      state.items = items;
      state.brief = {
        asof_date: state.asof,
        summary: {
          disclaimer: "规则合成参考，非投资建议",
          counts: {
            executable: collapsed.filter((it) => it.action === "buy").length,
            watch: collapsed.filter((it) => it.action !== "buy").length,
          },
        },
      };
      render();
    } catch (err) {
      if (seq !== state.seq) return;
      console.error("[recommend] loadStructure", err);
      showTableMessage("加载结构资金清单失败，请检查网络或后端服务", true);
    } finally {
      if (seq === state.seq) setBusy(btnRefresh, false);
    }
  }

  function applySourceChrome() {
    const structure = state.source === "structure";
    const formula = document.getElementById("recommendFormula");
    const desc = document.getElementById("recommendDesc");
    const ideaWrap = document.getElementById("filterIdeaWrap");
    if (formula) formula.hidden = structure;
    if (ideaWrap) ideaWrap.hidden = !structure;
    if (desc) {
      desc.textContent = structure
        ? "四条结构资金思路与策略买点并列，不合成一个分数。全部思路里同一只股票只占一行，命中的思路写在名称下。每条最多 8 只可执行、8 只观察。规则合成参考，非投资建议"
        : "沪深300定仓位，风格指数与板块闸门、资金轮动、SMC 决定能不能做；策略买点仍是入口。规则合成参考，非投资建议";
    }
    ["btnExportXlsx", "btnExportPdf"].forEach((id) => {
      const btn = document.getElementById(id);
      if (btn) btn.hidden = structure;
    });
    const btnRecompute = document.getElementById("btnRecomputeStructure");
    if (btnRecompute) btnRecompute.hidden = !structure;
    document.querySelectorAll("[data-source]").forEach((btn) => {
      const on = btn.getAttribute("data-source") === state.source;
      btn.classList.toggle("active", on);
      btn.setAttribute("aria-selected", on ? "true" : "false");
    });
  }

  async function switchSource(source) {
    const token = ++state.horizonSeq;
    state.source = source === "structure" ? "structure" : "strategy";
    applySourceChrome();
    await loadAsofDates();
    if (token !== state.horizonSeq) return;
    if (state.source === "structure") await loadStructure();
    else await loadBrief();
  }

  async function switchHorizon(hz) {
    const token = ++state.horizonSeq;
    state.horizon = hz;
    document.querySelectorAll("#recommendHorizonTabs .horizon-tab").forEach((btn) => {
      const on = btn.getAttribute("data-horizon") === hz;
      btn.classList.toggle("active", on);
      btn.setAttribute("aria-selected", on ? "true" : "false");
    });
    await loadAsofDates();
    if (token !== state.horizonSeq) return;
    if (state.source === "structure") await loadStructure();
    else await loadBrief();
  }

  async function init() {
    if (state._inited) {
      if (state.source === "structure") await loadStructure();
      else await loadBrief();
      return;
    }
    state._inited = true;
    document.querySelectorAll(".horizon-tab").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (btn.disabled) return;
        if (btn.hasAttribute("data-source")) {
          switchSource(btn.getAttribute("data-source"));
          return;
        }
        switchHorizon(btn.getAttribute("data-horizon"));
      });
    });
    const asofSel = document.getElementById("asofSelect");
    if (asofSel) {
      asofSel.addEventListener("change", async () => {
        const snapped = nearestAsof(asofSel.value);
        setAsofHint(asofSel.value, snapped);
        if (snapped) asofSel.value = snapped;
        state.asof = snapped;
        if (state.source === "structure") await loadStructure();
        else await loadBrief();
      });
    }
    ["filterAction", "filterRole", "filterIdea"].forEach((id) => {
      const el = document.getElementById(id);
      if (el) el.addEventListener("change", renderTable);
    });
    const tbody = document.getElementById("recommendTbody");
    if (tbody) {
      tbody.addEventListener("click", (ev) => {
        const detailBtn = ev.target.closest("[data-act=detail]");
        if (detailBtn) {
          openDetail(detailBtn.getAttribute("data-code"));
          return;
        }
        const btn = ev.target.closest("[data-act=observe]");
        if (!btn || btn.disabled) return;
        addObserve(btn);
      });
    }
    const btnRefresh = document.getElementById("btnRefresh");
    if (btnRefresh) {
      btnRefresh.addEventListener("click", () => {
        if (state.source === "structure") loadStructure();
        else loadBrief();
      });
    }
    const btnRecompute = document.getElementById("btnRecomputeStructure");
    if (btnRecompute) {
      btnRecompute.addEventListener("click", () => {
        if (state.source !== "structure") return;
        recomputeStructure();
      });
    }
    const btnX = document.getElementById("btnExportXlsx");
    if (btnX) btnX.addEventListener("click", () => downloadExport("xlsx", btnX));
    const btnP = document.getElementById("btnExportPdf");
    if (btnP) btnP.addEventListener("click", () => downloadExport("pdf", btnP));

    await switchHorizon("daily");
  }

  window.RecommendPage = {
    get _inited() { return state._inited; },
    init,
    reload: () => (state.source === "structure" ? loadStructure() : loadBrief()),
    refresh: () => (state.source === "structure" ? loadStructure() : loadBrief()),
  };
})();
