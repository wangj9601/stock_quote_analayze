// 自选股页面功能模块
const WatchlistPage = {
    // 全局API前缀
    //API_BASE_URL: '',
    initialized: false,

    // 修改获取用户ID的方法
    async getUserId() {
        try {
            const res = await authFetch(`${API_BASE_URL}/api/auth/status`);
            const result = await res.json();
            console.log('获取用户ID结果:', result);
            // 兼容 result.user 和 result.data
            let user = result.user || result.data;
            if (result.success && user && typeof user.id !== 'undefined' && user.id !== null) {
                const userId = user.id;
                console.log('获取到当前用户ID:', userId);
                return userId;
            }
            console.log('未获取到用户ID');
            return null;
        } catch (e) {
            console.error('获取用户ID失败:', e);
            return null;
        }
    },

    // 模拟数据
    // stocksData: [
    //  { code: '000001', name: '平安银行', price: 12.34, change: 0.56, percent: 4.76, group: 'bank', open: 11.89, high: 12.45, low: 11.85, volume: '1.2亿' },
    // { code: '600036', name: '招商银行', price: 45.67, change: 1.23, percent: 2.77, group: 'bank', open: 44.50, high: 45.89, low: 44.23, volume: '3.5亿' },
    // { code: '600519', name: '贵州茅台', price: 1865.00, change: -12.50, percent: -0.67, group: 'consumption', open: 1875.00, high: 1890.00, low: 1860.00, volume: '0.8亿' },
    // { code: '000858', name: '五粮液', price: 156.78, change: 3.45, percent: 2.25, group: 'consumption', open: 154.20, high: 158.90, low: 153.10, volume: '2.1亿' },
    // { code: '002415', name: '海康威视', price: 32.45, change: 1.56, percent: 5.05, group: 'tech', open: 31.20, high: 32.67, low: 30.95, volume: '4.2亿' },
    // { code: '300750', name: '宁德时代', price: 187.50, change: 8.90, percent: 4.99, group: 'tech', open: 180.00, high: 189.90, low: 178.20, volume: '6.8亿' }
    // ],

    // 分组数据
    groups: ['default', 'bank', 'tech', 'consumption'],
    selectedGroup: 'default',

    currentView: 'grid',
    searchResults: [],
    activeSuggestionIndex: -1,

    // 修改 loadWatchlist 方法：主行情先渲染，旁证并行异步补齐，避免首屏长时间白屏/阻塞
    async loadWatchlist(knownUserId) {
        try {
            const user_id = knownUserId || await this.getUserId();
            if (!user_id) {
                console.log('未获取到用户ID，无法加载自选股');
                return;
            }
            console.log('加载自选股数据，用户ID:', user_id);
            const res = await authFetch(`${API_BASE_URL}/api/watchlist?user_id=${user_id}`);
            const result = await res.json();
            console.log('后端返回数据:', result);
            if (result.success && result.data && result.data.length > 0) {
                this.stocksData = result.data.map(item => ({
                    code: item.code,
                    name: item.name,
                    price: item.current_price,
                    change: item.change_amount,
                    percent: item.change_percent,
                    group: item.group_name || 'default',
                    open: item.open,
                    high: item.high,
                    low: item.low,
                    pre_close: item.pre_close,
                    volume: item.volume
                }));
                // Fallback calculation for change amount if missing
                this.stocksData.forEach(stock => {
                    if ((stock.change === null || stock.change === undefined) &&
                        stock.price !== null && stock.price !== undefined &&
                        stock.percent !== null && stock.percent !== undefined) {
                        stock.change = stock.price * stock.percent / 100 / (1 + stock.percent / 100);
                    }
                });
                // 先渲染主列表，让用户立即看到自选股与行情
                this.updateStockCount();
                this.renderStocks();
                this.refreshNoticeBar();

                // 并行拉取两融与 RS/SMC 旁证，完成后回填刷新
                const snapshot = this.stocksData;
                Promise.all([
                    this.enrichMarginSignals(),
                    this.enrichCardContext()
                ]).then(() => {
                    if (this.stocksData === snapshot) {
                        this.renderStocks();
                    }
                }).catch(() => {});
                return;
            } else {
                this.stocksData = [];
            }
            this.updateStockCount();
            this.renderStocks();
            this.refreshNoticeBar();
        } catch (e) {
            console.error('加载自选股数据异常:', e);
            this.stocksData = [];
            this.updateStockCount();
            this.renderStocks();
            this.refreshNoticeBar();
        }
    },

    refreshNoticeBar() {
        if (typeof window.refreshOpsNoticeBar === 'function') {
            window.refreshOpsNoticeBar();
        } else if (typeof window.resumeOpsNoticeMarquee === 'function') {
            window.resumeOpsNoticeMarquee();
        }
    },

    async enrichMarginSignals() {
        if (!Array.isArray(this.stocksData) || !this.stocksData.length) return;
        if (typeof MarginUI === 'undefined') return;
        try {
            const codes = this.stocksData.map((s) => s.code).filter(Boolean);
            const res = await MarginUI.loadSignalsBatch(API_BASE_URL, codes);
            const map = (res.payload && res.payload.data) || {};
            this.stocksData.forEach((s) => {
                const key = String(s.code || '').padStart(6, '0');
                s.margin_signal = map[s.code] || map[key] || null;
            });
        } catch (e) {
            console.warn('自选股两融旁证加载失败', e);
        }
    },

    marginBadgeHtml(stock) {
        if (typeof MarginUI === 'undefined') return '';
        return MarginUI.badgeHtml(stock && stock.margin_signal, { hideEmpty: true });
    },

    async enrichCardContext() {
        if (!Array.isArray(this.stocksData) || !this.stocksData.length) return;
        try {
            const res = await authFetch(`${API_BASE_URL}/api/watchlist/card-context`);
            const result = await res.json();
            const map = (result && result.success && result.data) || {};
            this.stocksData.forEach((s) => {
                const ctx = this.lookupCardContext(map, s.code);
                s.rs_rating = ctx && ctx.rs_rating != null ? ctx.rs_rating : null;
                s.rs_date = ctx && ctx.rs_date ? ctx.rs_date : null;
                s.strength_label = ctx && ctx.strength_label ? ctx.strength_label : null;
                s.smc_event = ctx && ctx.smc_event ? ctx.smc_event : null;
            });
        } catch (e) {
            console.warn('自选股 RS / SMC 旁证加载失败', e);
        }
    },

    lookupCardContext(map, code) {
        if (!map || code == null) return null;
        if (map[code]) return map[code];
        const raw = String(code).trim();
        if (map[raw]) return map[raw];
        if (/^\d{1,6}$/.test(raw)) {
            const cn = raw.padStart(6, '0');
            if (map[cn]) return map[cn];
            if (raw.length <= 5) {
                const hk = raw.padStart(5, '0');
                if (map[hk]) return map[hk];
            }
        }
        return null;
    },

    escapeHtml(value) {
        return String(value == null ? '' : value)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;');
    },

    rsToneClass(stock) {
        const rating = stock && stock.rs_rating;
        if (rating != null && rating !== '' && !Number.isNaN(Number(rating))) {
            const r = Number(rating);
            if (r >= 90) return 'is-very-strong';
            if (r >= 70) return 'is-strong';
            if (r >= 50) return 'is-neutral';
            if (r >= 30) return 'is-weak';
            return 'is-very-weak';
        }
        const label = String((stock && stock.strength_label) || '');
        if (label.includes('很强')) return 'is-very-strong';
        if (label.includes('偏强')) return 'is-strong';
        if (label.includes('中性')) return 'is-neutral';
        if (label.includes('偏弱')) return 'is-weak';
        if (label.includes('很弱')) return 'is-very-weak';
        return '';
    },

    rsHintHtml(stock) {
        const rating = stock && stock.rs_rating;
        if (rating == null || rating === '') {
            return '<span class="wl-rs-hint is-empty" title="暂无 RS 评级，需日终预计算">RS --</span>';
        }
        const tone = this.rsToneClass(stock);
        const label = stock.strength_label ? ` ${this.escapeHtml(stock.strength_label)}` : '';
        const date = stock.rs_date ? `，截至 ${this.escapeHtml(stock.rs_date)}` : '';
        return `<span class="wl-rs-hint ${tone}" title="相对强度评级 ${this.escapeHtml(rating)}${label}${date}。1–99，越高表示相对越强">RS ${this.escapeHtml(rating)}${label}</span>`;
    },

    smcHintHtml(stock) {
        const ev = stock && stock.smc_event;
        if (!ev || !ev.trade_date) {
            return '<span class="wl-smc-hint is-empty" title="暂无日线 SMC 结构事件">SMC --</span>';
        }
        const dir = String(ev.direction || '').toLowerCase();
        const label = ev.event_key_label || ev.event_key || '结构事件';
        let tone = '';
        if (dir === 'bullish' || dir === 'bull' || dir === 'up') {
            tone = 'is-bull';
        } else if (dir === 'bearish' || dir === 'bear' || dir === 'down') {
            tone = 'is-bear';
        } else if (String(label).includes('看涨')) {
            tone = 'is-bull';
        } else if (String(label).includes('看跌')) {
            tone = 'is-bear';
        }
        const date = String(ev.trade_date).slice(5);
        const title = `${ev.trade_date} 日线 ${label}`;
        return `<span class="wl-smc-hint ${tone}" title="${this.escapeHtml(title)}">SMC ${this.escapeHtml(date)} ${this.escapeHtml(label)}</span>`;
    },

    cardContextHtml(stock) {
        return `<div class="wl-card-context">${this.rsHintHtml(stock)}${this.smcHintHtml(stock)}</div>`;
    },

    // 修改初始化方法：并行加载分组与自选，复用 user_id 减少串行往返
    async init() {
        if (this.initialized) return;
        try {
            const user_id = await this.getUserId();
            if (!user_id) {
                console.log('未获取到用户ID，请先登录');
                return;
            }

            await Promise.all([
                this.loadGroups(),
                this.loadWatchlist(user_id)
            ]);
            this.bindEvents();
            this.startDataUpdate();
            this.initialized = true;
            console.log('自选股页面初始化完成');
        } catch (e) {
            console.error('初始化失败:', e);
        }
    },

    // 绑定事件
    bindEvents() {
        // 分组标签切换
        document.querySelectorAll('.tab-btn').forEach(btn => {
            btn.addEventListener('click', () => {
                this.switchGroup(btn.dataset.group);
                this.updateActiveTab(btn);
            });
        });

        // 视图切换
        document.querySelectorAll('.view-btn').forEach(btn => {
            btn.addEventListener('click', () => {
                this.switchView(btn.dataset.view);
                this.updateActiveView(btn);
            });
        });

        // 添加自选股按钮
        document.querySelector('.add-stock-btn').addEventListener('click', () => {
            this.showAddStockModal();
        });

        // 全部交易分析：新标签打开个股分析，每只自选一个 Tab
        const analyzeAllBtn = document.getElementById('watchlistAnalyzeAllBtn')
            || document.querySelector('.analyze-all-btn');
        if (analyzeAllBtn) {
            analyzeAllBtn.addEventListener('click', () => {
                this.openAllTradeAnalysis();
            });
        }

        // 导入按钮
        const importBtn = document.querySelector('.import-btn');
        if (importBtn) {
            importBtn.addEventListener('click', () => {
                document.getElementById('importFile').click();
            });
        }

        // 导入文件选择
        const importFile = document.getElementById('importFile');
        if (importFile) {
            importFile.addEventListener('change', (e) => {
                this.handleImport(e);
            });
        }

        // 导出按钮切换菜单
        const exportBtn = document.querySelector('.export-dropdown-btn');
        const exportMenu = document.querySelector('.export-menu');
        if (exportBtn && exportMenu) {
            exportBtn.addEventListener('click', (e) => {
                e.stopPropagation();
                exportMenu.classList.toggle('show');
            });

            // 导出项点击
            document.querySelectorAll('.export-item').forEach(item => {
                item.addEventListener('click', (e) => {
                    e.preventDefault();
                    this.exportWatchlist(item.dataset.format);
                    exportMenu.classList.remove('show');
                });
            });

            // 点击外部关闭菜单
            document.addEventListener('click', () => {
                exportMenu.classList.remove('show');
            });
        }

        // 删除自选股按钮
        document.addEventListener('click', (e) => {
            if (e.target.classList.contains('remove-btn')) {
                // 兼容网格卡片(.stock-card)与列表行(tr[data-code])两种视图
                const card = e.target.closest('.stock-card');
                const row = e.target.closest('tr[data-code]');
                const code = (card && card.dataset && card.dataset.code)
                    ? card.dataset.code
                    : (row && row.dataset ? row.dataset.code : '');
                if (!code) return;
                this.removeStock(code);
            }
        });

        // 添加自选股弹窗相关
        this.bindModalEvents();

        // 注释掉价格提醒相关的事件绑定
        // this.bindAlertEvents();
    },

    // 绑定弹窗事件
    bindModalEvents() {
        const modal = document.getElementById('addStockModal');
        const closeBtn = modal.querySelector('.close-modal');
        const cancelBtn = modal.querySelector('.cancel-btn');
        const confirmBtn = modal.querySelector('.confirm-btn');
        const searchInput = modal.querySelector('.stock-search-input');

        // 关闭弹窗
        [closeBtn, cancelBtn].forEach(btn => {
            btn.addEventListener('click', () => {
                this.hideAddStockModal();
            });
        });

        // 点击背景关闭
        modal.addEventListener('click', (e) => {
            if (e.target === modal) {
                this.hideAddStockModal();
            }
        });

        // 搜索输入
        searchInput.addEventListener('input', (e) => {
            // 输入变化后取消已选择状态，进入重新检索流程
            this.selectedStock = null;
            this.searchStocks(e.target.value);
        });
        // 键盘：上下选择候选，回车两次完成添加
        searchInput.addEventListener('keydown', async (e) => {
            await this.handleSearchInputKeydown(e);
        });

        // 确认添加
        confirmBtn.addEventListener('click', () => {
            this.confirmAddStock();
        });
    },

    // 绑定价格提醒事件
    // bindAlertEvents() {
    //     document.querySelector('.add-alert-btn').addEventListener('click', () => {
    //         this.showAddAlertModal();
    //     });
    //
    //     // 删除提醒
    //     document.addEventListener('click', (e) => {
    //         if (e.target.textContent === '删除' && e.target.closest('.alert-actions')) {
    //             const alertItem = e.target.closest('.alert-item');
    //             this.removeAlert(alertItem);
    //         }
    //     });
    // },

    // 切换分组
    switchGroup(group) {
        this.selectedGroup = group;
        this.renderStocks();
    },

    // 更新活动标签
    updateActiveTab(activeBtn) {
        document.querySelectorAll('.tab-btn').forEach(btn => {
            btn.classList.remove('active');
        });
        activeBtn.classList.add('active');
    },

    // 切换视图
    switchView(view) {
        this.currentView = view;
        const gridView = document.getElementById('stocksGrid');
        const listView = document.getElementById('stocksList');

        if (view === 'grid') {
            gridView.style.display = 'grid';
            listView.style.display = 'none';
        } else {
            gridView.style.display = 'none';
            listView.style.display = 'block';
            this.renderListView();
        }
    },

    // 更新活动视图按钮
    updateActiveView(activeBtn) {
        document.querySelectorAll('.view-btn').forEach(btn => {
            btn.classList.remove('active');
        });
        activeBtn.classList.add('active');
    },

    // 渲染股票列表
    renderStocks() {
        console.log('selectedGroup:', this.selectedGroup, 'stocksData:', this.stocksData);
        const filteredStocks = (this.selectedGroup === 'default' || this.selectedGroup === 'all')
            ? this.stocksData
            : this.stocksData.filter(stock => stock.group === this.selectedGroup);

        if (this.currentView === 'grid') {
            this.renderGridView(filteredStocks);
        } else {
            this.renderListView(filteredStocks);
        }
    },

    // 渲染网格视图
    renderGridView(stocks) {
        const grid = document.getElementById('stocksGrid');
        if (!stocks.length) {
            grid.innerHTML = '<div class="empty-tip" style="text-align:center;padding:2em 0;color:#888;font-size:1.2em;">暂无自选股</div>';
            return;
        }
        grid.innerHTML = stocks.map(stock => `
            <div class="stock-card" data-code="${stock.code}" data-group="${stock.group}">
                <div class="stock-header">
                    <div class="stock-basic">
                        <h3 class="stock-name">${stock.name} ${this.marginBadgeHtml(stock)}</h3>
                        <span class="stock-code">${stock.code}</span>
                    </div>
                    <button class="remove-btn">×</button>
                </div>
                <div class="stock-price">
                    <span class="current-price ${this.getPriceColorClass(stock.price, stock.pre_close)}">${this.formatPrice(stock.price)}</span>
                    <span class="price-change ${this.getChangeClass(stock.change)}">${this.formatChange(stock.change)}</span>
                    <span class="change-percent ${this.getChangeClass(stock.percent)}">${this.formatPercent(stock.percent)}</span>
                </div>
                ${this.cardContextHtml(stock)}
                <div class="stock-details">
                    <div class="detail-row">
                        <span>今开</span>
                        <span>${this.formatPrice(stock.open)}</span>
                    </div>
                    <div class="detail-row">
                        <span>昨收</span>
                        <span>${this.formatPrice(stock.pre_close)}</span>
                    </div>
                    <div class="detail-row">
                        <span>最高</span>
                        <span class="positive">${this.formatPrice(stock.high)}</span>
                    </div>
                    <div class="detail-row">
                        <span>最低</span>
                        <span class="negative">${this.formatPrice(stock.low)}</span>
                    </div>
                </div>
                <div class="stock-actions">
                    <button class="action-btn" onclick="goToStock('${stock.code}', '${stock.name}')">详情</button>
                    <button class="action-btn trade-btn" onclick="goToStockHistory('${stock.code}')" >历史</button>
                </div>
            </div>
        `).join('');
        this.renderBatchActions();
    },

    // 渲染列表视图
    renderListView(stocks) {
        const tbody = document.getElementById('stocksTableBody');
        if (!tbody) return;

        const filteredStocks = stocks || (this.selectedGroup === 'default'
            ? this.stocksData
            : this.stocksData.filter(stock => stock.group === this.selectedGroup));

        if (!filteredStocks.length) {
            tbody.innerHTML = '<tr><td colspan="11" style="text-align:center;color:#888;font-size:1.2em;">暂无自选股</td></tr>';
            return;
        }

        tbody.innerHTML = filteredStocks.map(stock => `
            <tr data-code="${stock.code}">
                <td>
                    <div class="stock-info-cell">
                        <span class="stock-name">${stock.name} ${this.marginBadgeHtml(stock)}</span>
                        <span class="stock-code">${stock.code}</span>
                    </div>
                </td>
                <td class="${this.getPriceColorClass(stock.price, stock.pre_close)}">${this.formatPrice(stock.price)}</td>
                <td class="${this.getChangeClass(stock.change)}">${this.formatChange(stock.change)}</td>
                <td class="${this.getChangeClass(stock.percent)}">${this.formatPercent(stock.percent)}</td>
                <td>${this.rsHintHtml(stock)}</td>
                <td>${this.smcHintHtml(stock)}</td>
                <td>${this.formatPrice(stock.open)}</td>
                <td class="positive">${this.formatPrice(stock.high)}</td>
                <td class="negative">${this.formatPrice(stock.low)}</td>
                <td>${this.formatVolume(stock.volume)}</td>
                <td style="min-width: 280px;">
                    <div style="display: flex; gap: 8px; flex-wrap: wrap;">
                        <button class="btn btn-secondary" onclick="goToStock('${stock.code}', '${stock.name}')">详情</button>
                        <button class="btn btn-primary" onclick="goToStockHistory('${stock.code}')">历史</button>
                        <button class="btn btn-danger remove-btn">删除</button>
                    </div>
                </td>
            </tr>
        `).join('');
    },

    // 显示添加自选股弹窗
    showAddStockModal() {
        // 检查登录状态并处理失效
        if (!CommonUtils.checkLoginAndHandleExpiry()) {
            return;
        }

        const modal = document.getElementById('addStockModal');
        modal.classList.add('active');
        const hint = modal.querySelector('.add-stock-search-hint');
        if (hint) {
            hint.textContent = '';
            hint.hidden = true;
        }
        modal.querySelector('.stock-search-input').focus();
    },

    // 隐藏添加自选股弹窗
    hideAddStockModal() {
        const modal = document.getElementById('addStockModal');
        const active = document.activeElement;
        if (active && modal.contains(active) && typeof active.blur === 'function') {
            active.blur();
        }
        modal.classList.remove('active');
        modal.querySelector('.stock-search-input').value = '';
        document.querySelector('.search-suggestions').style.display = 'none';
        this.selectedStock = null;
        this.searchResults = [];
        this.activeSuggestionIndex = -1;
        this._adding = false;
        const hint = modal.querySelector('.add-stock-search-hint');
        if (hint) {
            hint.textContent = '';
            hint.hidden = true;
        }
    },

    /** 取输入中用于代码匹配的首段（去空白） */
    normalizeCodeQueryToken(query) {
        return String(query || '').trim().split(/\s+/)[0] || '';
    },

    /** 查询串与股票代码是否视为同一代码（含 A 股前导零与纯数字等价） */
    codesMatchQueryAndStock(query, stockCode) {
        const q = this.normalizeCodeQueryToken(query);
        const c = String(stockCode || '').trim();
        if (!q || !c) return false;
        if (q === c) return true;
        if (/^\d+$/.test(q) && /^\d+$/.test(c)) {
            try {
                return BigInt(q) === BigInt(c);
            } catch {
                return parseInt(q, 10) === parseInt(c, 10);
            }
        }
        return false;
    },

    /** 输入框旁提示：完整唯一代码未选中时「按回车选中」，已选中后「再按回车添加」 */
    updateAddStockSearchHints() {
        const modal = document.getElementById('addStockModal');
        const hint = modal && modal.querySelector('.add-stock-search-hint');
        if (!hint || !modal || !modal.classList.contains('active')) return;
        const input = modal.querySelector('.stock-search-input');
        const q = input ? input.value : '';
        if (this.selectedStock && this.selectedStock.code) {
            hint.textContent = '再按回车添加';
            hint.hidden = false;
            return;
        }
        if (this.searchResults && this.searchResults.length === 1) {
            const one = this.searchResults[0];
            if (this.codesMatchQueryAndStock(q, one.code)) {
                hint.textContent = '按回车选中';
                hint.hidden = false;
                return;
            }
        }
        hint.textContent = '';
        hint.hidden = true;
    },

    // 搜索股票（后端API）
    async searchStocks(query) {
        if (!query.trim()) {
            this.searchResults = [];
            this.activeSuggestionIndex = -1;
            document.querySelector('.search-suggestions').style.display = 'none';
            this.updateAddStockSearchHints();
            return;
        }
        try {
            const res = await authFetch(`${API_BASE_URL}/api/stock/list?query=${encodeURIComponent(query)}`);
            const result = await res.json();
            if (result.success) {
                this.renderSearchResults(result.data);
            } else {
                this.renderSearchResults([]);
            }
        } catch {
            this.renderSearchResults([]);
        }
    },

    // 渲染搜索结果
    renderSearchResults(results) {
        const container = document.querySelector('.search-suggestions');
        this.searchResults = Array.isArray(results) ? results : [];
        this.activeSuggestionIndex = this.searchResults.length > 0 ? 0 : -1;
        if (results.length === 0) {
            container.innerHTML = '<div class="suggestion-item">未找到相关股票</div>';
        } else {
            container.innerHTML = results.map(stock =>
                `<div class="suggestion-item" data-code="${stock.code}" data-name="${stock.name}">
                    <span style="font-weight: 600;">${stock.code}</span>
                    <span style="margin-left: 0.5rem;">${stock.name}</span>
                    <button class="btn btn-xs btn-danger del-group-btn" data-group="${stock.name}">×</button>
                </div>`
            ).join('');
            // 绑定点击事件
            container.querySelectorAll('.suggestion-item').forEach(item => {
                item.addEventListener('click', () => {
                    document.querySelector('.stock-search-input').value = `${item.dataset.code} ${item.dataset.name}`;
                    this.selectedStock = { code: item.dataset.code, name: item.dataset.name };
                    container.style.display = 'none';
                    this.updateAddStockSearchHints();
                });
                item.addEventListener('mouseenter', () => {
                    const items = Array.from(container.querySelectorAll('.suggestion-item'));
                    const idx = items.indexOf(item);
                    this.activeSuggestionIndex = idx;
                    this.updateSuggestionHighlight();
                });
            });
            this.updateSuggestionHighlight();
        }
        container.style.display = 'block';
        this.updateAddStockSearchHints();
    },

    updateSuggestionHighlight() {
        const container = document.querySelector('.search-suggestions');
        if (!container) return;
        const items = container.querySelectorAll('.suggestion-item');
        items.forEach((item, idx) => {
            if (idx === this.activeSuggestionIndex) {
                item.classList.add('active');
                item.style.background = '#f0f7ff';
            } else {
                item.classList.remove('active');
                item.style.background = '';
            }
        });
    },

    selectSuggestionByIndex(index) {
        if (!Array.isArray(this.searchResults) || this.searchResults.length === 0) return false;
        if (index < 0 || index >= this.searchResults.length) return false;
        const stock = this.searchResults[index];
        const input = document.querySelector('.stock-search-input');
        const container = document.querySelector('.search-suggestions');
        if (!stock || !input || !container) return false;
        input.value = `${stock.code} ${stock.name}`;
        this.selectedStock = { code: stock.code, name: stock.name };
        container.style.display = 'none';
        this.updateAddStockSearchHints();
        return true;
    },

    async handleSearchInputKeydown(e) {
        const container = document.querySelector('.search-suggestions');
        const hasSuggestions = container && container.style.display !== 'none' && this.searchResults.length > 0;

        if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
            if (!hasSuggestions) return;
            e.preventDefault();
            const total = this.searchResults.length;
            if (total <= 0) return;
            if (e.key === 'ArrowDown') {
                this.activeSuggestionIndex = (this.activeSuggestionIndex + 1 + total) % total;
            } else {
                this.activeSuggestionIndex = (this.activeSuggestionIndex - 1 + total) % total;
            }
            this.updateSuggestionHighlight();
            return;
        }

        if (e.key !== 'Enter') return;
        e.preventDefault();

        // 第一次回车：确认选中；第二次回车：执行添加
        if (!this.selectedStock || !this.selectedStock.code) {
            if (hasSuggestions) {
                // 若仅有一条直接选中；多条优先用光标高亮项
                let idx = this.activeSuggestionIndex;
                if (this.searchResults.length === 1) idx = 0;
                const ok = this.selectSuggestionByIndex(idx);
                if (!ok && this.searchResults.length > 1) {
                    CommonUtils.showToast('请先用上下方向键或鼠标选择股票', 'warning');
                }
            } else {
                CommonUtils.showToast('请先选择要添加的股票', 'warning');
            }
            return;
        }

        await this.confirmAddStock();
    },

    // 修改 confirmAddStock 方法
    async confirmAddStock() {
        // 防止多次点击
        if (this._adding) return;
        this._adding = true;

        // 首先检查登录状态
        if (!CommonUtils.checkLoginAndHandleExpiry()) {
            this._adding = false;
            return;
        }

        await this.loadWatchlist();
        const input = document.querySelector('.stock-search-input');
        const groupSelect = document.querySelector('.group-select');
        const group_name = groupSelect.value || 'default';

        // 只在未选择股票时才提示
        if (!this.selectedStock || !this.selectedStock.code) {
            CommonUtils.showToast('请选择要添加的股票', 'warning');
            this._adding = false;
            return;
        }
        const stockInfo = this.selectedStock;
        const user_id = await this.getUserId();
        if (this.stocksData.some(s => s.code === stockInfo.code && s.group === group_name)) {
            CommonUtils.showToast('该股票已在该分组中', 'warning');
            this._adding = false;
            return;
        }
        try {
            const res = await authFetch(`${API_BASE_URL}/api/watchlist`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    stock_code: stockInfo.code,
                    stock_name: stockInfo.name,
                    group_name
                })
            });
            const result = await res.json();
            if (result.success) {
                CommonUtils.showToast('股票已添加到自选', 'success');
                this.hideAddStockModal();
                this.selectedStock = null;
                input.value = '';
                await this.loadWatchlist();
                this.switchGroup(group_name);
                this.updateStockCount();
                this.renderStocks();
                // 加入自选仅写库，不再调用第三方接口拉取历史行情/指标
                this._adding = false;
                return;
            } else {
                CommonUtils.showToast(result.message || '添加失败', 'error');
            }
        } catch (e) {
            CommonUtils.showToast('网络错误，添加失败', 'error');
        }
        this._adding = false;
    },

    // 删除自选股
    async removeStock(code) {
        const stock = this.stocksData.find(s => s.code === code);
        if (!stock) return;
        const user_id = await this.getUserId();
        if (!user_id) return;
        try {
            const res = await authFetch(`${API_BASE_URL}/api/watchlist/delete_by_code`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ user_id, stock_code: code })
            });
            const result = await res.json();
            if (!result.success) return;
            // 先本地移除
            this.stocksData = this.stocksData.filter(s => s.code !== code);
        } catch (e) {
            return;
        }
        // 再刷新
        await this.loadWatchlist();
        CommonUtils.showToast(`${stock.name} 已移出自选`, 'info');
    },

    // 更新股票计数
    updateStockCount() {
        const count = this.stocksData.length;
        document.getElementById('stockCount').textContent = count;

        // 更新分组计数
        this.updateGroupCounts();
    },

    // 更新分组计数
    updateGroupCounts() {
        const groups = {
            default: this.stocksData.length,
            bank: this.stocksData.filter(s => s.group === 'bank').length,
            tech: this.stocksData.filter(s => s.group === 'tech').length,
            consumption: this.stocksData.filter(s => s.group === 'consumption').length
        };

        document.querySelectorAll('.tab-btn').forEach(btn => {
            const group = btn.dataset.group;
            if (groups[group] !== undefined) {
                const text = btn.textContent.split(' (')[0];
                btn.textContent = `${text} (${groups[group]})`;
            }
        });
    },

    // 显示添加提醒弹窗
    showAddAlertModal() {
        CommonUtils.showToast('添加价格提醒功能', 'info');
    },

    // 删除提醒
    removeAlert(alertItem) {
        alertItem.remove();
        CommonUtils.showToast('价格提醒已删除', 'info');
    },

    // 格式化价格
    formatPrice(price) {
        if (price === null || price === undefined || isNaN(price)) return '--';
        return parseFloat(price).toFixed(2);
    },

    // 格式化涨跌额
    formatChange(change) {
        if (change === null || change === undefined || isNaN(change)) return '--';
        return change >= 0 ? `+${change.toFixed(2)}` : change.toFixed(2);
    },

    // 格式化涨跌幅
    formatPercent(percent) {
        if (percent === null || percent === undefined || isNaN(percent)) return '--';
        return percent >= 0 ? `+${percent.toFixed(2)}%` : `${percent.toFixed(2)}%`;
    },

    // 获取涨跌样式类
    getChangeClass(value) {
        if (value > 0) return 'positive';
        if (value < 0) return 'negative';
        return '';
    },

    // 根据当前价格和昨收价格比较，返回颜色类
    getPriceColorClass(currentPrice, preClose) {
        if (currentPrice === null || currentPrice === undefined || isNaN(currentPrice)) return '';
        if (preClose === null || preClose === undefined || isNaN(preClose)) return '';
        const current = parseFloat(currentPrice);
        const pre = parseFloat(preClose);
        if (current > pre) return 'positive';  // 比昨收高，红色
        if (current < pre) return 'negative';  // 比昨收低，绿色
        return '';  // 相等，默认颜色
    },

    // 格式化成交量（库存为手；按手显示：万手/亿手）
    formatVolume(volume) {
        if (volume === null || volume === undefined || isNaN(volume)) return '--';
        const v = Number(volume);
        if (v >= 100000000) return `${(v / 100000000).toFixed(2)}亿手`;
        if (v >= 10000) return `${(v / 10000).toFixed(2)}万手`;
        return `${v.toFixed(0)}手`;
    },

    // 开始数据更新
    startDataUpdate() {
        // 已按需求关闭该模块自动刷新：仅手动触发更新，不再定时请求 /api/stock/quote
        if (this._dataUpdateTimer) {
            clearTimeout(this._dataUpdateTimer);
            this._dataUpdateTimer = null;
        }
    },

    // 更新股票价格
    updateStockPrices() {
        const codes = this.stocksData.map(stock => stock.code);
        if (!codes.length) return;
        authFetch(`${API_BASE_URL}/api/stock/quote`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ codes })
        })
            .then(res => res.json())
            .then(data => {
                if (data.success && Array.isArray(data.data)) {
                    // 用后端返回的新行情数据重写 this.stocksData，保留原有 name/group 字段
                    this.stocksData = data.data.map(newStock => {
                        // 查找原有 name/group 信息
                        const old = this.stocksData.find(s => s.code === newStock.code) || {};
                        return {
                            code: newStock.code,
                            name: old.name || '',
                            group: old.group || 'default',
                            price: newStock.current_price,
                            change: newStock.change_amount,
                            percent: newStock.change_percent,
                            open: newStock.open,
                            pre_close: newStock.pre_close,
                            high: newStock.high,
                            low: newStock.low,
                            volume: newStock.volume,
                            turnover: newStock.turnover
                        };
                    });
                    // Fallback calculation for change amount if missing
                    this.stocksData.forEach(stock => {
                        if ((stock.change === null || stock.change === undefined) &&
                            stock.price !== null && stock.price !== undefined &&
                            stock.percent !== null && stock.percent !== undefined) {
                            stock.change = stock.price * stock.percent / 100 / (1 + stock.percent / 100);
                        }
                    });
                    this.renderStocks();
                }
            });
    },

    // 加载分组
    async loadGroups() {
        const userInfo = JSON.parse(localStorage.getItem('userInfo') || '{}');
        if (!userInfo.id) return;
        const res = await authFetch(`${API_BASE_URL}/api/watchlist/groups?user_id=${userInfo.id}`);
        const result = await res.json();
        if (result.success) {
            this.groups = ['default', ...result.data];
            this.renderGroupTabs();
            this.renderGroupSelect();
        }
    },

    // 渲染分组标签（带重命名/删除按钮）
    renderGroupTabs() {
        const nav = document.querySelector('.tabs-nav');
        // 回退：不设置内联样式，恢复原始布局
        // 确保 'default' 始终在首位且唯一
        const groups = ['default', ...this.groups.filter(g => g !== 'default')];
        nav.innerHTML = groups.map(g =>
            g === 'default'
                ? `<button class="tab-btn${this.selectedGroup === 'default' ? ' active' : ''}" data-group="default">全部</button>`
                : `<span class="group-tab-wrap"><button class="tab-btn${this.selectedGroup === g ? ' active' : ''}" data-group="${g}">${g}</button><span class="group-actions"><button class="rename-group-btn" title="重命名">✎</button><button class="del-group-btn" title="删除">×</button></span></span>`
        ).join('') + '<button class="add-group-btn">+ 新建分组</button>';
        // 绑定事件
        nav.querySelectorAll('.tab-btn').forEach(btn => {
            btn.addEventListener('click', () => {
                this.switchGroup(btn.dataset.group);
                this.updateActiveTab(btn);
            });
        });
        nav.querySelectorAll('.rename-group-btn').forEach((btn, i) => {
            btn.addEventListener('click', (e) => {
                e.stopPropagation();
                const group = groups[i + 1];
                this.renameGroup(group);
            });
        });
        nav.querySelectorAll('.del-group-btn').forEach((btn, i) => {
            btn.addEventListener('click', (e) => {
                e.stopPropagation();
                const group = groups[i + 1];
                this.deleteGroup(group);
            });
        });
        nav.querySelector('.add-group-btn').addEventListener('click', () => {
            this.showCreateGroupModal();
        });
    },

    // 渲染分组下拉
    renderGroupSelect() {
        const select = document.querySelector('.group-select');
        if (!select) return;
        select.innerHTML = this.groups.filter(g => g !== 'default').map(g => `<option value="${g}">${g}</option>`).join('');
    },

    // 新建分组弹窗
    showCreateGroupModal() {
        // 检查登录状态
        if (!CommonUtils.checkLoginAndHandleExpiry()) {
            return;
        }

        const name = prompt('请输入新分组名称');
        if (name && name.trim()) {
            this.createGroup(name.trim());
        }
    },

    // 新建分组
    async createGroup(name) {
        const userInfo = JSON.parse(localStorage.getItem('userInfo') || '{}');
        if (!userInfo.id) return;
        const res = await authFetch(`${API_BASE_URL}/api/watchlist/groups`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ user_id: userInfo.id, group_name: name })
        });
        const result = await res.json();
        if (result.success) {
            CommonUtils.showToast('分组创建成功', 'success');
            this.loadGroups();
        } else {
            CommonUtils.showToast(result.message || '创建失败', 'error');
        }
    },

    // 删除分组
    async deleteGroup(name) {
        const userInfo = JSON.parse(localStorage.getItem('userInfo') || '{}');
        if (!userInfo.id) return;
        if (!confirm(`确定删除分组"${name}"及其下所有自选股？`)) return;
        const res = await authFetch(`${API_BASE_URL}/api/watchlist/groups`, {
            method: 'DELETE',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ user_id: userInfo.id, group_name: name })
        });
        const result = await res.json();
        if (result.success) {
            CommonUtils.showToast('分组已删除', 'success');
            this.loadGroups();
        } else {
            CommonUtils.showToast(result.message || '删除失败', 'error');
        }
    },

    // 分组重命名
    async renameGroup(oldName) {
        const newName = prompt('请输入新的分组名称', oldName);
        if (!newName || newName.trim() === oldName) return;
        const userInfo = JSON.parse(localStorage.getItem('userInfo') || '{}');
        if (!userInfo.id) return;
        const res = await authFetch(`${API_BASE_URL}/api/watchlist/groups/rename`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ user_id: userInfo.id, old_name: oldName, new_name: newName.trim() })
        });
        const result = await res.json();
        if (result.success) {
            CommonUtils.showToast('分组重命名成功', 'success');
            this.loadGroups();
        } else {
            CommonUtils.showToast(result.message || '重命名失败', 'error');
        }
    },

    // 批量操作相关
    selectedStocks: new Set(),
    toggleSelectStock(code) {
        if (this.selectedStocks.has(code)) {
            this.selectedStocks.delete(code);
        } else {
            this.selectedStocks.add(code);
        }
        this.renderStocks();
        this.renderBatchActions();
    },
    selectAllStocks() {
        const filteredStocks = this.selectedGroup === 'default' ? this.stocksData : this.stocksData.filter(s => s.group === this.selectedGroup);
        filteredStocks.forEach(s => this.selectedStocks.add(s.code));
        this.renderStocks();
        this.renderBatchActions();
    },
    clearSelectedStocks() {
        this.selectedStocks.clear();
        this.renderStocks();
        this.renderBatchActions();
    },
    // 批量删除
    async batchDeleteStocks() {
        if (!this.selectedStocks.size) return;
        if (!confirm('确定批量删除选中的自选股？')) return;
        // 实际应调用后端批量删除API，这里本地模拟
        this.stocksData = this.stocksData.filter(s => !this.selectedStocks.has(s.code));
        this.clearSelectedStocks();
        this.updateStockCount();
        this.renderStocks();
        CommonUtils.showToast('批量删除成功', 'success');
    },
    // 批量移动分组
    async batchMoveGroup(newGroup) {
        if (!this.selectedStocks.size) return;
        // 实际应调用后端批量移动API，这里本地模拟
        this.stocksData.forEach(s => {
            if (this.selectedStocks.has(s.code)) s.group = newGroup;
        });
        this.clearSelectedStocks();
        this.updateStockCount();
        this.renderStocks();
        CommonUtils.showToast('批量移动成功', 'success');
    },
    // 批量操作区渲染
    renderBatchActions() {
        const container = document.querySelector('.batch-actions');
        if (!container) return;
        container.innerHTML = `
            <button class="btn btn-sm" onclick="WatchlistPage.selectAllStocks()">全选</button>
            <button class="btn btn-sm" onclick="WatchlistPage.clearSelectedStocks()">取消全选</button>
            <button class="btn btn-danger btn-sm" onclick="WatchlistPage.batchDeleteStocks()">批量删除</button>
            <select class="batch-move-select" onchange="WatchlistPage.batchMoveGroup(this.value)">
                <option value="">批量移动到分组</option>
                ${this.groups.filter(g => g !== 'default').map(g => `<option value="${g}">${g}</option>`).join('')}
            </select>
        `;
    },

    // 处理导入
    async handleImport(e) {
        const file = e.target.files[0];
        if (!file) return;

        // 检查登录状态
        if (!CommonUtils.checkLoginAndHandleExpiry()) {
            e.target.value = '';
            return;
        }

        const formData = new FormData();
        formData.append('file', file);
        formData.append('group_name', this.selectedGroup === 'all' || this.selectedGroup === 'default' ? 'default' : this.selectedGroup);

        try {
            CommonUtils.showToast('正在导入...', 'info');
            const res = await authFetch(`${API_BASE_URL}/api/watchlist/import`, {
                method: 'POST',
                body: formData
            });
            const result = await res.json();
            if (result.success) {
                CommonUtils.showToast(result.message, 'success');
                await this.loadWatchlist();
                this.renderStocks();
            } else {
                CommonUtils.showToast(result.message || '导入失败', 'error');
            }
        } catch (err) {
            console.error('导入详情异常:', err);
            CommonUtils.showToast('网络错误，导入失败', 'error');
        } finally {
            e.target.value = ''; // 重置以允许再次选择同一文件
        }
    },

    // 处理导出
    async exportWatchlist(format) {
        // 检查登录状态
        if (!CommonUtils.checkLoginAndHandleExpiry()) {
            return;
        }

        try {
            console.log(`准备导出自选股，格式：${format}`);
            CommonUtils.showToast('正在准备导出...', 'info');
            const res = await authFetch(`${API_BASE_URL}/api/watchlist/export?format=${format}`);
            if (!res.ok) throw new Error('导出失败');

            const blob = await res.blob();
            const url = window.URL.createObjectURL(blob);
            const a = document.createElement('a');
            a.href = url;
            let extension = 'csv';
            if (format === 'xlsx') extension = 'xlsx';
            else if (format === 'txt') extension = 'txt';
            const timestamp = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);
            a.download = `我的自选股_${timestamp}.${extension}`;
            document.body.appendChild(a);
            a.click();
            window.URL.revokeObjectURL(url);
            document.body.removeChild(a);
            CommonUtils.showToast('开始下载...', 'success');
        } catch (err) {
            console.error('导出详情异常:', err);
            CommonUtils.showToast('导出失败', 'error');
        }
    }
};

// 全局函数：新标签页打开股票详情（保留自选页）
function goToStock(code, name) {
    const url = `stock.html?code=${encodeURIComponent(code)}&name=${encodeURIComponent(name || '')}`;
    const win = window.open(url, '_blank');
    if (!win) {
        // 弹窗被拦截时回退为当前页跳转
        window.location.href = url;
    }
}

/** 自选股 → 个股分析批量载荷（localStorage，跨标签页可读） */
WatchlistPage.BATCH_STORAGE_KEY = 'ssa_watchlist_batch';

/**
 * 当前用于「全部交易分析」的股票列表：
 * - 分组为 default/全部：全部自选
 * - 其它分组：仅当前分组
 */
WatchlistPage.getStocksForTradeAnalysis = function getStocksForTradeAnalysis() {
    const all = Array.isArray(this.stocksData) ? this.stocksData : [];
    const group = this.selectedGroup;
    if (!group || group === 'default' || group === 'all') {
        return all.slice();
    }
    return all.filter((s) => (s.group || 'default') === group);
};

/**
 * 新标签打开个股分析页，分析区按每只自选一个 Tab 批量跑交易分析。
 */
WatchlistPage.openAllTradeAnalysis = function openAllTradeAnalysis() {
    const stocks = this.getStocksForTradeAnalysis()
        .map((s) => ({
            code: String(s.code || '').trim(),
            name: String(s.name || '').trim(),
        }))
        .filter((s) => s.code);
    if (!stocks.length) {
        if (window.CommonUtils) CommonUtils.showToast('当前没有可分析的自选股', 'warning');
        return;
    }
    if (stocks.length >= 40) {
        const ok = window.confirm(
            `将分析 ${stocks.length} 只自选股（每只一个 Tab），耗时可能较长，是否继续？`
        );
        if (!ok) return;
    }
    try {
        localStorage.setItem(
            this.BATCH_STORAGE_KEY,
            JSON.stringify({ ts: Date.now(), stocks })
        );
    } catch (e) {
        console.warn('写入批量分析载荷失败', e);
        if (window.CommonUtils) CommonUtils.showToast('无法写入分析参数，请检查浏览器存储权限', 'error');
        return;
    }
    // codes 作兜底（localStorage 异常时仍可启动）；popup=1 隐藏顶栏便于专注分析
    const codesQs = stocks.map((s) => encodeURIComponent(s.code)).join(',');
    const url = `analysis.html?tab=stock-ai&batch=watchlist&popup=1&codes=${codesQs}`;
    const win = window.open(url, '_blank');
    if (!win) {
        window.location.href = url;
    } else if (window.CommonUtils) {
        CommonUtils.showToast(`已打开个股分析：${stocks.length} 只自选`, 'success');
    }
};

function goToStockHistory(code, name) {
    window.location.href = `stock_history.html?code=${code}`;
}

// DOM加载完成后初始化
document.addEventListener('DOMContentLoaded', () => {
    WatchlistPage.init();
});