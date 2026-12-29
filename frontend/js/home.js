//const API_BASE_URL = window.API_BASE_URL || '';

// 首页数据管理
document.addEventListener('DOMContentLoaded', function() {
    console.log('首页初始化开始...');
    
    // 先显示加载状态
    showLoadingState();
    
    // 立即加载真实数据
    loadRealData();
    
    // 绑定交互事件
    bindEvents();
    
    console.log('首页初始化完成');
});

// 显示加载状态
function showLoadingState() {
    console.log('显示加载状态...');
    
    // 可以保持现有的加载中状态，很快就会被真实数据替换
}

// 加载真实数据
async function loadRealData() {
    console.log('开始加载真实数据...');
    
    try {
        // 首屏优先：指数先出；其余并行，不互相阻塞首屏
        const critical = loadMarketIndices().catch((e) => {
            console.error('指数加载失败:', e);
        });
        const deferred = Promise.allSettled([
            loadWatchlist(),
            loadSectors(),
            loadGainers(),
            loadNews(),
            loadUserInfo(),
        ]);
        await critical;
        await deferred;
        
        console.log('所有数据加载完成');
    } catch (error) {
        console.error('数据加载失败:', error);
        // 如果API调用失败，显示模拟数据
        showFallbackData();
    }
}

function toFiniteNumber(value) {
    if (typeof value === 'number') {
        return Number.isFinite(value) ? value : null;
    }
    if (typeof value === 'string' && value.trim() !== '') {
        const n = Number(value);
        return Number.isFinite(n) ? n : null;
    }
    return null;
}

function formatIndexQuoteTime(timestamp) {
    if (!timestamp) return '--';
    const raw = String(timestamp).trim();
    const normalized = raw.indexOf('T') >= 0 ? raw : raw.replace(' ', 'T');
    const dt = new Date(normalized);
    if (Number.isNaN(dt.getTime())) return raw;
    return dt.toLocaleTimeString();
}

function showIndexUnavailable(containerId) {
    const container = document.getElementById(containerId);
    if (!container || typeof container.querySelectorAll !== 'function') return;
    container.querySelectorAll('.index-card').forEach(function(card) {
        const valueEl = card.querySelector('.index-value');
        const changeEl = card.querySelector('.index-change');
        const volumeEl = card.querySelector('.index-volume');
        const timeEl = card.querySelector('.index-time');
        if (valueEl) valueEl.textContent = '--';
        if (changeEl) {
            changeEl.textContent = '行情加载失败';
            changeEl.className = 'index-change';
        }
        if (volumeEl) volumeEl.textContent = '成交量: --';
        if (timeEl) timeEl.textContent = '更新时间: --';
    });
}

async function fetchIndexJson(url) {
    let lastError = null;
    for (let attempt = 0; attempt < 3; attempt++) {
        try {
            const response = await authFetch(url);
            console.log('API响应状态:', response.status, response.statusText);
            if (!response.ok) {
                throw new Error('API返回错误状态: ' + response.status);
            }
            const raw = await response.text();
            if (!raw || !String(raw).trim()) {
                throw new Error('API返回空响应');
            }
            return JSON.parse(raw);
        } catch (error) {
            lastError = error;
            if (attempt < 2) {
                await new Promise(function(resolve) {
                    setTimeout(resolve, 200 * (attempt + 1));
                });
            }
        }
    }
    throw lastError;
}

// 加载市场指数数据（A股）
async function loadMarketIndices() {
    try {
        console.log('加载A股指数数据，API地址:', `${API_BASE_URL}/api/market/indices`);
        const result = await fetchIndexJson(`${API_BASE_URL}/api/market/indices`);
        console.log('API返回结果:', result);

        if (result.success && result.data && result.data.length > 0) {
            console.log('成功获取A股指数数据，数量:', result.data.length);
            updateIndexDisplay(result.data, 'a-stock-content');
            console.log('A股指数数据加载成功');
        } else {
            console.warn('API返回数据为空或格式不正确:', result);
            throw new Error('API返回数据为空');
        }
    } catch (error) {
        console.error('A股指数数据加载失败:', error);
        showIndexUnavailable('a-stock-content');
    }
}

// 加载港股指数数据
async function loadHKMarketIndices() {
    try {
        console.log('加载港股指数数据，API地址:', `${API_BASE_URL}/api/market/hk-indices`);
        const result = await fetchIndexJson(`${API_BASE_URL}/api/market/hk-indices`);
        console.log('API返回结果:', result);

        if (result.success && result.data && result.data.length > 0) {
            console.log('成功获取港股指数数据，数量:', result.data.length);
            updateIndexDisplay(result.data, 'hk-stock-content');
            console.log('港股指数数据加载成功');
        } else {
            console.warn('API返回数据为空或格式不正确:', result);
            throw new Error('API返回数据为空');
        }
    } catch (error) {
        console.error('港股指数数据加载失败:', error);
        showIndexUnavailable('hk-stock-content');
    }
}

// 更新指数显示
function updateIndexDisplay(indicesData, containerId) {
    console.log('更新指数显示，收到数据:', indicesData, '容器:', containerId);
    const container = document.getElementById(containerId);
    if (!container) {
        console.error('未找到容器:', containerId);
        return;
    }
    
    indicesData.forEach(function(index) {
        console.log('处理指数:', index.code, index.name);
        const card = container.querySelector('[data-index-code="' + index.code + '"]');
        if (card) {
            console.log('找到卡片:', index.code);
            const valueEl = card.querySelector('.index-value');
            const changeEl = card.querySelector('.index-change');
            const volumeEl = card.querySelector('.index-volume');
            const timeEl = card.querySelector('.index-time');
            
            if (valueEl) {
                const current = toFiniteNumber(index.current);
                valueEl.textContent = current == null ? '--' : current.toFixed(2);
                console.log('更新指数值:', index.code, index.current);
            } else {
                console.warn('未找到指数值元素:', index.code);
            }
            
            if (changeEl) {
                const change = toFiniteNumber(index.change);
                const change_percent = toFiniteNumber(index.change_percent);
                if (change == null || change_percent == null) {
                    changeEl.textContent = '--';
                    changeEl.className = 'index-change';
                } else {
                    const changeStr = change >= 0 ? '+' + change.toFixed(2) : change.toFixed(2);
                    const percentStr = change_percent >= 0 ? '+' + change_percent.toFixed(2) + '%' : change_percent.toFixed(2) + '%';
                    changeEl.innerHTML = changeStr + ' (' + percentStr + ')';
                    changeEl.className = 'index-change ' + (change > 0 ? 'positive' : change < 0 ? 'negative' : '');
                }
                console.log('更新涨跌幅:', index.code, change, change_percent);
            } else {
                console.warn('未找到涨跌幅元素:', index.code);
            }
            
            if (volumeEl) {
                const volume = toFiniteNumber(index.volume);
                const volumeNum = volume == null ? 0 : volume;
                if (volumeNum > 0) {
                    if (volumeNum >= 1e8) {
                        volumeEl.textContent = '成交量: ' + (volumeNum / 1e8).toFixed(2) + '亿';
                    } else {
                        volumeEl.textContent = '成交量: ' + (volumeNum / 1e4).toFixed(2) + '万';
                    }
                } else {
                    volumeEl.textContent = '成交量: --';
                }
                console.log('更新成交量:', index.code, volumeNum);
            } else {
                console.warn('未找到成交量元素:', index.code);
            }
            
            if (timeEl) {
                timeEl.textContent = '更新时间: ' + formatIndexQuoteTime(index.timestamp);
                console.log('更新更新时间:', index.code, index.timestamp);
            } else {
                console.warn('未找到更新时间元素:', index.code);
            }
        } else {
            console.error('未找到指数卡片，代码:', index.code, '，容器:', containerId);
        }
    });
}


// 加载自选股数据
async function loadWatchlist() {
    try {
        console.log('加载自选股数据...');
        const response = await authFetch(`${API_BASE_URL}/api/watchlist?limit=3`);
        const result = await response.json();
        
        if (result.success && result.data) {
            updateWatchlistDisplay(result.data.slice(0, 3));
            console.log('自选股数据加载成功');
        } else {
            throw new Error('API返回错误');
        }
    } catch (error) {
        console.error('自选股数据加载失败:', error);
        // 使用模拟数据
        const mockStocks = [
            { code: '600519', name: '贵州茅台', current_price: 1856.78, change_amount: 12.34, change_percent: 0.67 },
            { code: '000858', name: '五粮液', current_price: 145.67, change_amount: -2.34, change_percent: -1.58 },
            { code: '002415', name: '海康威视', current_price: 45.23, change_amount: 0.89, change_percent: 2.01 }
        ];
        updateWatchlistDisplay(mockStocks);
        console.log('使用模拟自选股数据');
    }
}

// 更新自选股显示
function updateWatchlistDisplay(stocks) {
    const stockList = document.querySelector('.stock-list');
    if (stockList) {
        if (stocks.length === 0) {
            stockList.innerHTML = '<div class="empty-state"><p>暂无自选股</p><a href="watchlist.html" class="btn btn-primary">添加自选股</a></div>';
            return;
        }
        
        let stockHTML = '';
        stocks.forEach(function(stock) {
            const changeAmount = stock.change_amount || 0;
            const changePercent = stock.change_percent || 0;
            const currentPrice = stock.current_price || stock.current || 0;
            
            // 根据涨跌幅度确定颜色类：正值红色，负值绿色
            const changeClass = changePercent > 0 ? 'positive' : changePercent < 0 ? 'negative' : '';
            const changeSign = changeAmount >= 0 ? '+' : '';
            const percentSign = changePercent >= 0 ? '+' : '';
            
            stockHTML += '<div class="stock-item">' +
                '<div class="stock-info">' +
                    '<div class="stock-code">' + stock.code + '</div>' +
                    '<div class="stock-name">' + stock.name + '</div>' +
                '</div>' +
                '<div class="stock-price">' +
                    '<div class="price">' + currentPrice.toFixed(2) + '</div>' +
                    '<div class="change ' + changeClass + '">' +
                        changeSign + changeAmount.toFixed(2) + ' (' + percentSign + changePercent.toFixed(2) + '%)' +
                    '</div>' +
                '</div>' +
            '</div>';
        });
        stockList.innerHTML = stockHTML;
    }
}

// 加载行业板块数据
async function loadSectors() {
    try {
        console.log('加载板块数据...');
        const response = await authFetch(`${API_BASE_URL}/api/market/industry_board`);
        const result = await response.json();
        
        if (result.success && result.data) {
            updateSectorDisplay(result.data.slice(0, 4)); // 只显示前4个
            console.log('板块数据加载成功');
        } else {
            throw new Error('API返回错误');
        }
    } catch (error) {
        console.error('板块数据加载失败:', error);
        // 使用模拟数据
        const mockSectors = [
            { board_name: '食品饮料', change_percent: 2.34 },
            { board_name: '银行', change_percent: -0.87 },
            { board_name: '电子', change_percent: 1.23 },
            { board_name: '汽车', change_percent: -1.45 }
        ];
        updateSectorDisplay(mockSectors);
        console.log('使用模拟板块数据');
    }
}

// 工具函数
function formatNumber(val, digits = 2, suffix = '') {
    if (val === undefined || val === null || isNaN(val)) return '--';
    return Number(val).toFixed(digits) + suffix;
}

// 更新板块显示
function updateSectorDisplay(sectors) {
    const sectorList = document.querySelector('.sector-list');
    if (sectorList) {
        let sectorHTML = '';
        sectors.forEach(function(sector) {
            const changeClass = sector.change_percent > 0 ? 'positive' : sector.change_percent < 0 ? 'negative' : '';
            const changeSign = sector.change_percent > 0 ? '+' : '';
            const displayName = sector.board_name || sector.name || sector.board_code || '--';
            sectorHTML += '<div class="sector-item">' +
                '<div class="sector-name">' + displayName + '</div>' +
                '<div class="sector-change ' + changeClass + '">' +
                    changeSign + formatNumber(sector.change_percent, 2, '%') +
                '</div>' +
            '</div>';
        });
        sectorList.innerHTML = sectorHTML;
    }
}

// 加载涨幅榜数据
async function loadGainers() {
    try {
        console.log('加载涨幅榜数据...');
        const response = await authFetch(`${API_BASE_URL}/api/stock/quote_board?limit=3`);
        const result = await response.json();
        
        if (result.success && result.data) {
            const gainers = result.data
                .filter(stock => stock.change_percent !== undefined && stock.change_percent !== null && !isNaN(stock.change_percent) && stock.change_percent > 0)
                .sort((a, b) => b.change_percent - a.change_percent)
                .slice(0, 3);
            
            if (gainers.length > 0) {
                updateGainersDisplay(gainers);
                console.log('涨幅榜数据加载成功');
            } else {
                const gainerList = document.querySelector('.gainer-list');
                if (gainerList) {
                    gainerList.innerHTML = '<div class="empty-state">暂无涨幅数据</div>';
                }
                console.log('没有涨幅数据');
            }
        } else {
            throw new Error('API返回错误');
        }
    } catch (error) {
        console.error('涨幅榜数据加载失败:', error);
        // 使用模拟数据
        const mockGainers = [
            { code: '002415', name: '海康威视', change_percent: 5.67 },
            { code: '000858', name: '五粮液', change_percent: 3.45 },
            { code: '600036', name: '招商银行', change_percent: 2.34 }
        ];
        updateGainersDisplay(mockGainers);
        console.log('使用模拟涨幅榜数据');
    }
}

// 更新涨幅榜显示
function updateGainersDisplay(gainers) {
    const gainerList = document.querySelector('.gainer-list');
    if (gainerList) {
        let gainerHTML = '';
        gainers.forEach(function(stock, index) {
            gainerHTML += '<div class="rank-item">' +
                '<div class="rank">' + (index + 1) + '</div>' +
                '<div class="stock-info">' +
                    '<div class="stock-code">' + stock.code + '</div>' +
                    '<div class="stock-name">' + stock.name + '</div>' +
                '</div>' +
                '<div class="change-pct positive">+' + stock.change_percent.toFixed(2) + '%</div>' +
            '</div>';
        });
        gainerList.innerHTML = gainerHTML;
    }
}

// 加载新闻数据
async function loadNews() {
    try {
        console.log('加载新闻数据...');
        const response = await authFetch(`${API_BASE_URL}/api/news/homepage?limit=3`);
        const result = await response.json();
        
        if (result.success && result.data) {
            updateNewsDisplay(result.data);
            console.log('新闻数据加载成功');
        } else {
            throw new Error('API返回错误');
        }
    } catch (error) {
        console.error('新闻数据加载失败:', error);
        // 使用模拟数据
        const mockNews = [
            {
                title: '市场调整后迎来反弹机会',
                summary: '专家认为当前市场估值合理，优质股票值得关注',
                publish_time: new Date().toISOString()
            },
            {
                title: '新能源板块表现强劲',
                summary: '政策支持下新能源汽车产业链持续受益',
                publish_time: new Date(Date.now() - 3600000).toISOString()
            },
            {
                title: '银行股集体上涨',
                summary: '利率上升预期推动银行股走强',
                publish_time: new Date(Date.now() - 7200000).toISOString()
            }
        ];
        updateNewsDisplay(mockNews);
        console.log('使用模拟新闻数据');
    }
}

// 更新新闻显示
function updateNewsDisplay(news) {
    const newsContainer = document.querySelector('.news-list');
    if (newsContainer) {
        let newsHTML = '';
        (news || []).forEach(function(item) {
            const rawTitle = (item && (item.title || item.headline || item.name)) || '';
            const rawSummary = (item && (item.summary || item.content || item.desc)) || '';
            const title = String(rawTitle).trim();
            let summary = String(rawSummary).trim();
            if (!title || title === 'nan' || title.toLowerCase() === 'null') {
                return;
            }
            // 摘要与标题相同或无效时不重复展示
            if (!summary || summary === 'nan' || summary.toLowerCase() === 'null' || summary === title) {
                summary = '';
            }

            let publishTime = '--:--:--';
            try {
                const t = item && item.publish_time;
                if (t && String(t) !== 'nan') {
                    publishTime = new Date(t).toLocaleTimeString('zh-CN', {
                        hour: '2-digit',
                        minute: '2-digit',
                        second: '2-digit'
                    });
                }
            } catch (e) { /* ignore */ }

            newsHTML += '<div class="news-item">' +
                '<div class="news-time">' + publishTime + '</div>' +
                '<div class="news-content">' +
                    '<div class="news-title">' + title + '</div>' +
                    (summary ? '<div class="news-summary">' + summary + '</div>' : '') +
                '</div>' +
            '</div>';
        });
        newsContainer.innerHTML = newsHTML || '<div class="empty-state"><p>暂无资讯</p></div>';
    }
}

// 加载用户信息
async function loadUserInfo() {
    try {
        const response = await authFetch(`${API_BASE_URL}/api/auth/status`);
        const result = await response.json();
        
        if (result.success && result.logged_in && result.user) {
            updateUserDisplay(result.user);
        } else {
            // 用户未登录，显示默认状态
            const userNameEl = document.querySelector('.user-name');
            if (userNameEl) {
                userNameEl.textContent = '未登录';
            }
        }
    } catch (error) {
        console.error('用户信息加载失败:', error);
        const userNameEl = document.querySelector('.user-name');
        if (userNameEl && userNameEl.textContent === '加载中...') {
            userNameEl.textContent = '用户';
        }
    }
}

// 更新用户显示
function updateUserDisplay(user) {
    const userNameEl = document.querySelector('.user-name');
    if (userNameEl) {
        userNameEl.textContent = user.username || '用户';
    }
}

// 显示模拟数据（当API完全失败时）
function showFallbackData() {
    console.log('API调用失败，显示模拟数据');
    
    // 这里可以调用之前的模拟数据显示逻辑
    loadMarketIndices(); // 这会触发fallback
    loadWatchlist();     // 这会触发fallback
    loadSectors();       // 这会触发fallback
    loadGainers();       // 这会触发fallback
    loadNews();          // 这会触发fallback
}

// 绑定事件
function bindEvents() {
    // 绑定搜索功能
    const searchBtn = document.querySelector('.search-btn');
    const searchModal = document.getElementById('searchModal');
    const closeSearch = document.querySelector('.close-search');
    
    if (searchBtn && searchModal) {
        searchBtn.addEventListener('click', function() {
            searchModal.classList.add('show');
            const searchInput = searchModal.querySelector('.search-input');
            if (searchInput) {
                searchInput.focus();
            }
        });
    }
    
    if (closeSearch && searchModal) {
        closeSearch.addEventListener('click', function() {
            searchModal.classList.remove('show');
        });
    }
    
    if (searchModal) {
        searchModal.addEventListener('click', function(e) {
            if (e.target === searchModal) {
                searchModal.classList.remove('show');
            }
        });
    }
    
    // ESC键关闭搜索
    document.addEventListener('keydown', function(e) {
        if (e.key === 'Escape' && searchModal && searchModal.classList.contains('show')) {
            searchModal.classList.remove('show');
        }
    });
    
    // 标签页切换
    document.querySelectorAll('.market-tab').forEach(function(tab) {
        tab.addEventListener('click', function() {
            const tabId = this.dataset.tab;
            switchMarketTab(tabId);
        });
    });

    bindIndexCatalog();
    
    // 点击指数卡片跳转指数详情分析
    document.querySelectorAll('.index-card').forEach(function(card) {
        card.addEventListener('click', function() {
            const code = card.dataset.indexCode;
            if (code) {
                // 港股指数卡暂仍进行情中心港股区；A 股进指数分析
                if (card.classList.contains('hk-index-card')) {
                    window.location.href = 'markets.html?index=' + encodeURIComponent(code);
                } else {
                    window.location.href = 'index_detail.html?index=' + encodeURIComponent(code);
                }
            }
        });
    });
    
    // 点击股票项跳转
    document.addEventListener('click', function(e) {
        const stockItem = e.target.closest('.stock-item');
        if (stockItem) {
            const codeEl = stockItem.querySelector('.stock-code');
            const nameEl = stockItem.querySelector('.stock-name');
            if (codeEl) {
                const code = codeEl.textContent;
                const name = nameEl.textContent;
                window.location.href = 'stock.html?code=' + code + '&name=' + encodeURIComponent(name);
            }
        }
    });
}

// 切换市场标签页
function switchMarketTab(tabId) {
    // 更新标签按钮状态
    document.querySelectorAll('.market-tab').forEach(function(tab) {
        tab.classList.remove('active');
    });
    document.querySelector(`[data-tab="${tabId}"]`).classList.add('active');
    
    // 更新内容区域显示
    document.querySelectorAll('.market-tab-content').forEach(function(content) {
        content.classList.remove('active');
    });
    document.getElementById(`${tabId}-content`).classList.add('active');
    
    // 根据标签页加载对应数据
    if (tabId === 'a-stock') {
        loadMarketIndices();
    } else if (tabId === 'hk-stock') {
        loadHKMarketIndices();
    }

    if (indexCatalogState.open) {
        const search = document.getElementById('indexCatalogSearch');
        indexCatalogState.keyword = '';
        if (search) search.value = '';
        loadIndexCatalog(true);
    }
}

const indexCatalogState = {
    open: false,
    keyword: '',
    page: 1,
    pageSize: 40,
    total: 0,
    loaded: 0,
    loading: false,
    timer: null,
    seq: 0,
};

function bindIndexCatalog() {
    const entry = document.getElementById('indexCatalogEntry');
    const closeBtn = document.getElementById('indexCatalogClose');
    const search = document.getElementById('indexCatalogSearch');
    const more = document.getElementById('indexCatalogMore');
    if (!entry || entry.dataset.bound) return;
    entry.dataset.bound = '1';

    entry.addEventListener('click', function() {
        setIndexCatalogOpen(!indexCatalogState.open);
    });
    if (closeBtn) {
        closeBtn.addEventListener('click', function() {
            setIndexCatalogOpen(false);
        });
    }
    if (search) {
        search.addEventListener('input', function() {
            indexCatalogState.keyword = search.value || '';
            if (indexCatalogState.timer) clearTimeout(indexCatalogState.timer);
            indexCatalogState.timer = setTimeout(function() {
                loadIndexCatalog(true);
            }, 200);
        });
    }
    if (more) {
        more.addEventListener('click', function() {
            if (indexCatalogState.loading) return;
            if (indexCatalogState.loaded >= indexCatalogState.total) return;
            indexCatalogState.page += 1;
            loadIndexCatalog(false);
        });
    }
    document.addEventListener('keydown', function(e) {
        if (e.key === 'Escape' && indexCatalogState.open) {
            setIndexCatalogOpen(false);
        }
    });
}

function setIndexCatalogOpen(open) {
    const panel = document.getElementById('indexCatalogPanel');
    const entry = document.getElementById('indexCatalogEntry');
    const search = document.getElementById('indexCatalogSearch');
    indexCatalogState.open = !!open;
    if (panel) panel.hidden = !open;
    if (entry) entry.setAttribute('aria-expanded', open ? 'true' : 'false');
    if (open) {
        if (search) search.focus();
        loadIndexCatalog(true);
    }
}

function currentCatalogMarket() {
    const active = document.querySelector('.market-tab.active');
    return active && active.dataset.tab === 'hk-stock' ? 'hk' : 'a';
}

function escapeCatalogText(value) {
    return String(value == null ? '' : value)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
}

function catalogHref(item) {
    const code = item && item.code ? String(item.code) : '';
    if (!code) return 'index_detail.html';
    return 'index_detail.html?index=' + encodeURIComponent(code);
}

function renderCatalogRows(items, append) {
    const list = document.getElementById('indexCatalogList');
    if (!list) return;
    const html = (items || []).map(function(item) {
        const pct = typeof item.change_percent === 'number' ? item.change_percent : null;
        const cls = pct > 0 ? 'positive' : pct < 0 ? 'negative' : '';
        const pctText = pct == null ? '--' : (pct > 0 ? '+' : '') + pct.toFixed(2) + '%';
        const price = typeof item.current === 'number' ? item.current.toFixed(2) : '--';
        return '<li><a class="index-catalog-row" href="' + catalogHref(item) + '">'
            + '<span><span class="index-catalog-name">' + escapeCatalogText(item.name || item.code) + '</span>'
            + '<span class="index-catalog-code">' + escapeCatalogText(item.code) + '</span></span>'
            + '<span class="index-catalog-price">' + price + '</span>'
            + '<span class="index-catalog-pct ' + cls + '">' + pctText + '</span>'
            + '</a></li>';
    }).join('');
    if (append) list.insertAdjacentHTML('beforeend', html);
    else list.innerHTML = html;
}

async function loadIndexCatalog(reset) {
    const status = document.getElementById('indexCatalogStatus');
    const more = document.getElementById('indexCatalogMore');
    if (!indexCatalogState.open) return;
    if (!reset && indexCatalogState.loading) return;
    if (reset) {
        indexCatalogState.page = 1;
        indexCatalogState.loaded = 0;
        indexCatalogState.total = 0;
    }
    const seq = ++indexCatalogState.seq;
    const append = !reset;
    indexCatalogState.loading = true;
    if (more) more.hidden = true;
    if (status && reset) status.textContent = '正在读取指数…';
    const params = new URLSearchParams({
        market: currentCatalogMarket(),
        keyword: indexCatalogState.keyword.trim(),
        page: String(indexCatalogState.page),
        page_size: String(indexCatalogState.pageSize),
    });
    try {
        const response = await authFetch(API_BASE_URL + '/api/market/index-catalog?' + params.toString());
        const result = await response.json();
        if (seq !== indexCatalogState.seq) return;
        if (!response.ok || !result.success) {
            throw new Error((result && result.message) || '加载失败');
        }
        const rows = result.data || [];
        renderCatalogRows(rows, append);
        indexCatalogState.loaded += rows.length;
        indexCatalogState.total = typeof result.total === 'number' ? result.total : indexCatalogState.loaded;
        if (status) {
            if (!indexCatalogState.total) {
                status.textContent = indexCatalogState.keyword.trim()
                    ? '没有匹配的指数'
                    : '暂无其他指数';
            } else if (indexCatalogState.keyword.trim()) {
                status.textContent = '匹配 ' + indexCatalogState.total + ' 个';
            } else {
                status.textContent = '首页四只之外，还有 ' + indexCatalogState.total + ' 个';
            }
        }
        if (more) more.hidden = indexCatalogState.loaded >= indexCatalogState.total;
    } catch (error) {
        if (seq !== indexCatalogState.seq) return;
        console.error('指数目录加载失败:', error);
        if (reset) renderCatalogRows([], false);
        if (status) status.textContent = '指数列表加载失败，请稍后再试';
        if (more) more.hidden = true;
    } finally {
        if (seq === indexCatalogState.seq) indexCatalogState.loading = false;
    }
}

// 已按需求关闭该模块自动刷新：仅在用户手动操作时刷新