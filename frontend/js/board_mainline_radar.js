/* 近期主线板块雷达（v2.0 影子观察卡片） */
(function () {
    "use strict";

    var HOST_ID = "boardMainlineRadarCard";
    var API_URL = (window.API_BASE_URL || "") + "/api/board-mainline/daily";

    var STAGE_BADGE = {
        LAUNCH: { text: "🟢 启动期", cls: "bmr-badge-launch" },
        MAIN_UP: { text: "🔵 主升期", cls: "bmr-badge-mainup" },
        OVERHEAT: { text: "🟡 高潮过热(禁追高)", cls: "bmr-badge-overheat" },
        RETREAT: { text: "🔴 退潮期", cls: "bmr-badge-retreat" },
        NEUTRAL: { text: "⚪ 中性观察", cls: "bmr-badge-neutral" }
    };

    function esc(s) {
        return String(s == null ? "" : s)
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;");
    }

    function injectStyles() {
        if (document.getElementById("bmr-inline-style")) return;
        var st = document.createElement("style");
        st.id = "bmr-inline-style";
        st.textContent = [
            ".bmr-card{margin:0 0 14px 0;padding:12px 14px;border-radius:10px;border:1px solid rgba(212,175,55,.28);background:rgba(15,23,42,.72);color:#e2e8f0;}",
            ".bmr-head{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px;margin-bottom:10px;}",
            ".bmr-title{font-size:14px;font-weight:700;color:#f8fafc;display:flex;align-items:center;gap:8px;}",
            ".bmr-tag-shadow{font-size:11px;font-weight:500;padding:2px 7px;border-radius:999px;background:rgba(148,163,184,.18);color:#cbd5e1;}",
            ".bmr-tag-proxy{font-size:11px;font-weight:500;padding:2px 7px;border-radius:999px;background:rgba(245,158,11,.2);color:#fbbf24;}",
            ".bmr-controls{display:flex;align-items:center;gap:8px;font-size:12px;}",
            ".bmr-controls select{background:#0f172a;color:#e2e8f0;border:1px solid rgba(148,163,184,.35);border-radius:6px;padding:3px 8px;font-size:12px;}",
            ".bmr-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(420px,1fr));gap:12px;}",
            ".bmr-col-title{font-size:12px;font-weight:600;color:#94a3b8;margin:0 0 6px 0;}",
            ".bmr-table{width:100%;border-collapse:collapse;font-size:12px;}",
            ".bmr-table th,.bmr-table td{padding:6px 6px;border-bottom:1px solid rgba(148,163,184,.14);text-align:left;white-space:nowrap;}",
            ".bmr-table th{color:#94a3b8;font-weight:600;font-size:11px;}",
            ".bmr-num{text-align:right!important;font-variant-numeric:tabular-nums;}",
            ".bmr-badge{display:inline-block;padding:1px 6px;border-radius:4px;font-size:11px;font-weight:600;}",
            ".bmr-badge-launch{background:rgba(16,185,129,.2);color:#34d399;}",
            ".bmr-badge-mainup{background:rgba(59,130,246,.22);color:#60a5fa;}",
            ".bmr-badge-overheat{background:rgba(245,158,11,.24);color:#fbbf24;}",
            ".bmr-badge-retreat{background:rgba(239,68,68,.22);color:#f87171;}",
            ".bmr-badge-neutral{background:rgba(148,163,184,.16);color:#cbd5e1;}",
            ".bmr-pb{margin-left:4px;font-size:10px;color:#38bdf8;}",
            ".bmr-stock-link{color:#93c5fd;text-decoration:none;cursor:pointer;}",
            ".bmr-stock-link:hover{text-decoration:underline;color:#bfdbfe;}",
            ".bmr-empty{font-size:12px;color:#94a3b8;padding:10px 0;}"
        ].join("");
        document.head.appendChild(st);
    }

    function stockLink(code, name) {
        if (!code || !name) return "-";
        var href = "stock.html?code=" + encodeURIComponent(code);
        return '<a class="bmr-stock-link" href="' + href + '" target="_blank" rel="noopener">' + esc(name) + "</a>";
    }

    function renderTable(title, items) {
        var html = '<div><div class="bmr-col-title">' + esc(title) + "</div>";
        if (!items || !items.length) {
            return html + '<div class="bmr-empty">暂无数据</div></div>';
        }
        html += '<table class="bmr-table"><thead><tr>'
            + '<th>#</th><th>板块</th><th class="bmr-num">综合分</th><th>生命周期阶段</th>'
            + '<th class="bmr-num">拥挤120</th><th class="bmr-num">MA20宽度</th>'
            + '<th>龙头 / 中军</th><th class="bmr-num">可买</th>'
            + "</tr></thead><tbody>";
        for (var i = 0; i < items.length; i++) {
            var it = items[i];
            var st = STAGE_BADGE[it.stage] || { text: it.stage_label || it.stage, cls: "bmr-badge-neutral" };
            var pb = it.entry_flag === "PULLBACK_READY" ? '<span class="bmr-pb">回踩</span>' : "";
            var cr = it.crowd_pct_120 != null ? (Math.round(it.crowd_pct_120) + "%") : "-";
            var br = it.breadth_ma20_pct != null ? (Math.round(it.breadth_ma20_pct) + "%") : "-";
            html += "<tr>"
                + "<td>" + esc(it.rank) + "</td>"
                + "<td><strong>" + esc(it.board_name) + "</strong></td>"
                + '<td class="bmr-num">' + esc(it.total_score) + "</td>"
                + '<td><span class="bmr-badge ' + st.cls + '">' + esc(st.text) + "</span>" + pb + "</td>"
                + '<td class="bmr-num">' + esc(cr) + "</td>"
                + '<td class="bmr-num">' + esc(br) + "</td>"
                + "<td>" + stockLink(it.leader_code, it.leader_name) + " / " + stockLink(it.mid_army_code, it.mid_army_name) + "</td>"
                + '<td class="bmr-num">' + esc(it.tradable_count) + "只</td>"
                + "</tr>";
        }
        html += "</tbody></table></div>";
        return html;
    }

    function loadRadar(tradeDate) {
        var host = document.getElementById(HOST_ID);
        if (!host) return;
        var body = host.querySelector(".bmr-body");
        if (body) body.innerHTML = '<div class="bmr-empty">正在加载近期主线板块雷达…</div>';

        var url = API_URL + "?board_kind=all&limit=5" + (tradeDate ? "&trade_date=" + encodeURIComponent(tradeDate) : "");
        fetch(url, { credentials: "same-origin" })
            .then(function (r) { return r.json(); })
            .then(function (data) {
                if (!data || !data.success) {
                    if (body) body.innerHTML = '<div class="bmr-empty">' + esc((data && data.message) || "加载失败") + "</div>";
                    return;
                }
                var sel = host.querySelector("#bmrDateSelect");
                if (sel && Array.isArray(data.available_dates)) {
                    var curVal = data.trade_date || "";
                    sel.innerHTML = data.available_dates.map(function (d) {
                        return '<option value="' + esc(d) + '"' + (d === curVal ? " selected" : "") + ">" + esc(d) + "</option>";
                    }).join("");
                }
                var proxyBadge = host.querySelector("#bmrProxyBadge");
                if (proxyBadge) {
                    proxyBadge.hidden = (data.is_final !== false);
                }
                if (!data.industry.length && !data.concept.length) {
                    if (body) body.innerHTML = '<div class="bmr-empty">' + esc(data.message || "暂无主线雷达数据") + "</div>";
                    return;
                }
                if (body) {
                    body.innerHTML = '<div class="bmr-grid">'
                        + renderTable("行业主线 Top 5（主验证口径）", data.industry)
                        + renderTable("概念主线 Top 5（参考口径）", data.concept)
                        + "</div>";
                }
            })
            .catch(function (err) {
                if (body) body.innerHTML = '<div class="bmr-empty">主线雷达暂不可用：' + esc(err && err.message ? err.message : err) + "</div>";
            });
    }

    function init() {
        var host = document.getElementById(HOST_ID);
        if (!host) return;
        injectStyles();
        host.innerHTML = ''
            + '<div class="bmr-head">'
            + '  <div class="bmr-title">'
            + '    <span>🎯 近期主线板块雷达</span>'
            + '    <span class="bmr-tag-shadow">v2.0 影子观察 · 过热/退潮避坑</span>'
            + '    <span class="bmr-tag-proxy" id="bmrProxyBadge" hidden>成分股合成临时值</span>'
            + '  </div>'
            + '  <div class="bmr-controls">'
            + '    <label for="bmrDateSelect">交易日</label>'
            + '    <select id="bmrDateSelect"></select>'
            + '    <button type="button" class="btn btn-secondary btn-sm" id="bmrRefreshBtn">刷新</button>'
            + '    <button type="button" class="btn btn-secondary btn-sm" id="bmrToggleBtn">收起</button>'
            + '  </div>'
            + '</div>'
            + '<div class="bmr-body"></div>';

        var sel = host.querySelector("#bmrDateSelect");
        var refreshBtn = host.querySelector("#bmrRefreshBtn");
        var toggleBtn = host.querySelector("#bmrToggleBtn");
        var body = host.querySelector(".bmr-body");

        if (sel) {
            sel.addEventListener("change", function () { loadRadar(sel.value); });
        }
        if (refreshBtn) {
            refreshBtn.addEventListener("click", function () { loadRadar(sel ? sel.value : ""); });
        }
        if (toggleBtn && body) {
            toggleBtn.addEventListener("click", function () {
                var hidden = body.style.display === "none";
                body.style.display = hidden ? "" : "none";
                toggleBtn.textContent = hidden ? "收起" : "展开";
            });
        }
        loadRadar("");
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", init);
    } else {
        init();
    }
})();
