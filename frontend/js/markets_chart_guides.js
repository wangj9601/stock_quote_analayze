/**
 * 行情页三图解读：热力图 / 资金气泡 / 相对轮动
 * - 常驻一行「当前视图摘要」（随数据与筛选即时重算）
 * - 「怎么看」同页折叠说明书（白话 + 术语括号）
 */
(function (global) {
  const QUAD_LABEL = {
    leading: '领先',
    weakening: '转弱',
    lagging: '落后',
    improving: '改善',
    neutral: '中性',
  };

  const GUIDES = {
    heatmap: {
      title: '热力图怎么看',
      paragraphs: [
        '这张图用色块看「今天谁涨谁跌」。一块是一个行业（或概念），里面小格是成分股。',
        '颜色：越红涨得越多，越绿跌得越多，接近灰色则几乎没动。',
        '面积：大块通常对应更大、更有分量的板块（或成分更多），用来感受「市场重量」而不是精确市值排名。',
        '下钻：点板块标题进入该板块看成分股；点「全市场」返回。点个股可进行情页。',
      ],
      tip: '先看大片红色/绿色在哪些行业，再点进去看是少数龙头还是集体上涨。',
    },
    fundBubbles: {
      title: '资金气泡怎么看',
      paragraphs: [
        '每个气泡是一个行业（或概念）。横轴是涨跌幅（%），竖轴是主力净流入（亿元）。',
        '气泡大小：净流入绝对值越大，气泡越大——钱进得多或出得多都会变大。',
        '颜色：红多表示主力净流入，绿多表示主力净流出。',
        '白边：股价在涨，但主力净流出——常见于「价涨钱走」的背离，值得多看一眼，不是买卖指令。',
        '若勾选「叠加轮动象限」：外环颜色对应相对轮动里的领先 / 转弱 / 落后 / 改善（Leading 等），用来对照强弱阶段。',
      ],
      tip: '优先看右上方大气泡（涨且大幅净流入）；白边气泡表示涨跌与资金方向不一致。点击气泡可看板块详情。',
    },
    rotation: {
      title: '相对轮动怎么看',
      paragraphs: [
        '这张图比较各板块相对基准（默认沪深300）的强弱，不是看绝对涨跌幅。',
        '横轴「相对强弱」（RS Ratio）：相对基准更强还是更弱；竖轴「相对动量」（RS Momentum）：强弱是在加速还是减速。十字虚线交于 100。',
        '四个象限：右上领先（Leading）、左上改善（Improving）、左下落后（Lagging）、右下转弱（Weakening）。',
        '拖尾：最近几个交易日的移动轨迹。常见周期往往顺时针：改善 → 领先 → 转弱 → 落后（只是统计习惯，不是必然规律）。',
        '回放：用进度条或「回放」从这段行情起点走到最新收盘，看板块如何换位。',
        '单板块：在工具条「板块」框里输入或选择名称，再点「回放」；点「显示全部」回到全景。',
      ],
      tip: '先看谁刚进入或稳在「领先」。要盯某一个板：选名称 → 回放。',
    },
  };

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function fmtPct(value) {
    const n = Number(value);
    if (!Number.isFinite(n)) return '--';
    const sign = n > 0 ? '+' : '';
    return `${sign}${n.toFixed(2)}%`;
  }

  function fmtYi(yi) {
    const n = Number(yi);
    if (!Number.isFinite(n)) return '--';
    const sign = n > 0 ? '+' : '';
    if (Math.abs(n) >= 1) return `${sign}${n.toFixed(2)}亿`;
    return `${sign}${(n * 10000).toFixed(0)}万`;
  }

  function kindLabel(kind) {
    return String(kind || '').toLowerCase() === 'concept' ? '概念' : '行业';
  }

  function mountGuide(panelId, guideKey) {
    const panel = document.getElementById(panelId);
    if (!panel) return null;
    let root = panel.querySelector(`[data-chart-guide="${guideKey}"]`);
    if (root) return root;

    const guide = GUIDES[guideKey];
    if (!guide) return null;

    root = document.createElement('div');
    root.className = 'chart-guide';
    root.setAttribute('data-chart-guide', guideKey);
    root.innerHTML = `
      <div class="chart-guide-summary-row">
        <p class="chart-guide-summary" id="${guideKey}GuideSummary">加载后显示当前视图解读。</p>
        <button type="button" class="chart-guide-toggle btn btn-secondary" aria-expanded="false">怎么看</button>
      </div>
      <div class="chart-guide-body" id="${guideKey}GuideBody" hidden>
        <h4 class="chart-guide-title">${esc(guide.title)}</h4>
        <ul class="chart-guide-list">
          ${guide.paragraphs.map((p) => `<li>${esc(p)}</li>`).join('')}
        </ul>
        <p class="chart-guide-tip"><strong>怎么用：</strong>${esc(guide.tip)}</p>
      </div>
    `;

    const chart =
      panel.querySelector('.heatmap-chart') ||
      panel.querySelector('[id$="Chart"]');
    const status = panel.querySelector('.heatmap-status');
    if (chart && chart.parentNode === panel) {
      if (status && status.parentNode === panel) {
        panel.insertBefore(root, status);
      } else if (chart.nextSibling) {
        panel.insertBefore(root, chart.nextSibling);
      } else {
        panel.appendChild(root);
      }
    } else {
      panel.appendChild(root);
    }

    const btn = root.querySelector('.chart-guide-toggle');
    const body = root.querySelector('.chart-guide-body');
    if (btn && body) {
      btn.addEventListener('click', () => {
        const open = body.hasAttribute('hidden');
        if (open) body.removeAttribute('hidden');
        else body.setAttribute('hidden', '');
        btn.setAttribute('aria-expanded', open ? 'true' : 'false');
        btn.textContent = open ? '收起说明' : '怎么看';
      });
    }
    return root;
  }

  function setSummary(guideKey, text) {
    const el = document.getElementById(`${guideKey}GuideSummary`);
    if (el) el.textContent = text || '';
  }

  function summarizeHeatmap(ctx) {
    const payload = (ctx && ctx.payload) || {};
    const board = ctx && ctx.board;
    const label = kindLabel(payload.board_kind || (ctx && ctx.boardKind));
    const date = payload.trade_date || '';

    if (board) {
      const stocks = board.stocks || [];
      let up = 0;
      let down = 0;
      stocks.forEach((s) => {
        const p = Number(s.change_percent);
        if (!Number.isFinite(p)) return;
        if (p > 0) up += 1;
        else if (p < 0) down += 1;
      });
      return (
        `${board.board_name}（当前下钻）${date ? ` · ${date}` : ''}：板块约 ${fmtPct(board.change_percent)}，` +
        `成分 ${stocks.length} 只（涨 ${up} / 跌 ${down}）。点个股进行情；点「全市场」返回总览。`
      );
    }

    const boards = (payload.boards || []).slice();
    if (!boards.length) {
      return date
        ? `${date} 暂无${label}热力数据。切换维度或稍后刷新。`
        : `暂无${label}热力数据。打开本页后会加载最新交易日。`;
    }
    boards.sort((a, b) => Number(b.change_percent || 0) - Number(a.change_percent || 0));
    const top = boards
      .slice(0, 3)
      .map((b) => `${b.board_name}${fmtPct(b.change_percent)}`)
      .join('、');
    const downN = boards.filter((b) => Number(b.change_percent || 0) < 0).length;
    const upN = boards.filter((b) => Number(b.change_percent || 0) > 0).length;
    return (
      `${date || '最新交易日'} · ${label}${payload.board_count || boards.length} 个：` +
      `上涨约 ${upN}、下跌约 ${downN}。领涨 ${top || '—'}。` +
      `色块越红涨越多、越绿跌越多；面积大致反映板块分量。点行业/概念标题可下钻。`
    );
  }

  function summarizeFundBubbles(ctx) {
    const payload = (ctx && ctx.payload) || {};
    const items = payload.items || [];
    const label = kindLabel(payload.board_kind);
    const date = payload.trade_date || '最新交易日';
    const overlay = !!(ctx && ctx.overlay);

    if (!items.length) {
      return payload.note || `${date} 暂无${label}资金气泡。收盘后资金流入库才会显示。`;
    }

    const topIn = items
      .filter((i) => Number(i.main_net_yi) > 0)
      .sort((a, b) => Number(b.main_net_yi) - Number(a.main_net_yi))
      .slice(0, 3)
      .map((i) => `${i.board_name}${fmtYi(i.main_net_yi)}`);
    const trap = items.filter(
      (i) => Number(i.change_percent) > 0 && Number(i.main_net_yi) < 0
    ).length;

    let text =
      `${date} · ${label}${payload.board_count || items.length} 个：` +
      `流入 ${payload.in_count || 0}、流出 ${payload.out_count || 0}。` +
      (topIn.length ? `净流入靠前：${topIn.join('、')}。` : '');

    if (overlay) {
      const counts = (payload.flow_rotation && payload.flow_rotation.quadrant_counts) || {};
      text +=
        ` 轮动外环：领先 ${counts.leading || 0}、改善 ${counts.improving || 0}、` +
        `转弱 ${counts.weakening || 0}、落后 ${counts.lagging || 0}。`;
    }
    if (trap > 0) {
      text += ` 另有 ${trap} 个上涨却净流出（白边）。`;
    }
    text += ' 横轴涨跌、纵轴资金；点大气泡看板块详情。';
    return text;
  }

  function summarizeRotation(ctx) {
    const payload = (ctx && ctx.payload) || {};
    const dates = (ctx && ctx.dates) || payload.dates || [];
    const index = Math.min(
      Math.max(Number(ctx && ctx.index) || 0, 0),
      Math.max(dates.length - 1, 0)
    );
    const cursor = dates[index] || payload.asof_date || '';
    const bench = payload.benchmark_name || '沪深300';
    const label = kindLabel(payload.board_kind);
    const visible = (ctx && ctx.visible) || [];

    if (!dates.length || !visible.length) {
      return payload.note || `暂无相对轮动数据。打开后按${label}日 K 相对${bench}计算。`;
    }

    const counts = { leading: 0, weakening: 0, lagging: 0, improving: 0, neutral: 0 };
    const heads = [];
    visible.forEach(({ board, slice }) => {
      if (!slice || !slice.length) return;
      const head = slice[slice.length - 1];
      const q = head.quadrant || 'neutral';
      counts[q] = (counts[q] || 0) + 1;
      heads.push({
        name: board.board_name,
        quadrant: q,
        rs_ratio: Number(head.rs_ratio),
        rs_momentum: Number(head.rs_momentum),
      });
    });

    const leading = heads
      .filter((h) => h.quadrant === 'leading')
      .sort((a, b) => (b.rs_momentum || 0) - (a.rs_momentum || 0))
      .slice(0, 3)
      .map((h) => h.name);

    let text =
      `${cursor} · 相对${bench} · ${visible.length} 个${label}：` +
      `领先 ${counts.leading || 0}、改善 ${counts.improving || 0}、` +
      `转弱 ${counts.weakening || 0}、落后 ${counts.lagging || 0}。`;
    if (leading.length) text += ` 领先靠前：${leading.join('、')}。`;
    text += ' 拖尾看轨迹方向；选「板块」后点「回放」可单独看一个行业/概念。';
    return text;
  }

  function ensureAll() {
    mountGuide('heatmap', 'heatmap');
    mountGuide('fund-bubbles', 'fundBubbles');
    mountGuide('rotation', 'rotation');
  }

  global.MarketsChartGuides = {
    GUIDES,
    QUAD_LABEL,
    ensureAll,
    mountGuide,
    setSummary,
    summarizeHeatmap,
    summarizeFundBubbles,
    summarizeRotation,
    fmtPct,
    fmtYi,
  };
})(typeof window !== 'undefined' ? window : globalThis);
