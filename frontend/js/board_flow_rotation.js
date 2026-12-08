// 收盘行业资金气泡 + 相对轮动（拖尾、回放）
(function () {
    const QUADRANTS = {
        leading: { name: '领先', color: '#d61f28' },
        weakening: { name: '转弱', color: '#c9a227' },
        lagging: { name: '落后', color: '#0f9d5c' },
        improving: { name: '改善', color: '#6f8cff' },
        neutral: { name: '中性', color: '#8b9aab' },
    };

    function formatYi(yi) {
        const number = Number(yi);
        if (!Number.isFinite(number)) return '--';
        const sign = number > 0 ? '+' : '';
        if (Math.abs(number) >= 1) return `${sign}${number.toFixed(2)}亿`;
        return `${sign}${(number * 10000).toFixed(0)}万`;
    }

    function bubbleSize(yi) {
        const mag = Math.abs(Number(yi) || 0);
        const size = 10 + 13 * Math.log10(1 + mag);
        return Math.max(10, Math.min(52, size));
    }

    function formatPercent(value) {
        const number = Number(value);
        if (!Number.isFinite(number)) return '--';
        const sign = number > 0 ? '+' : '';
        return `${sign}${number.toFixed(2)}%`;
    }

    const chartTheme = {
        backgroundColor: 'transparent',
        textStyle: { color: '#d9e2ec' },
        tooltip: {
            backgroundColor: 'rgba(22, 28, 36, 0.96)',
            borderColor: 'rgba(217, 226, 236, 0.22)',
            textStyle: { color: '#d9e2ec', fontSize: 12 },
            confine: true,
        },
    };

    Object.assign(MarketsPage, {
        fundBubblePayload: null,
        fundBubbleChart: null,
        rotationPayload: null,
        rotationChart: null,
        _rotationDates: [],
        _rotationIndex: 0,
        _rotationPlaying: false,
        _rotationTimer: null,
        _rotationFocusCode: null,
        _rotationFocusName: null,
        _flowBound: false,
        _bubbleOverlay: true,

        bindFlowRotation() {
            if (this._flowBound) return;
            this._flowBound = true;
            const refreshBubbles = document.getElementById('fundBubbleRefreshBtn');
            if (refreshBubbles) {
                refreshBubbles.addEventListener('click', () => this.loadFundBubbles());
            }
            const overlay = document.getElementById('fundBubbleOverlay');
            if (overlay) {
                overlay.checked = this._bubbleOverlay;
                overlay.addEventListener('change', () => {
                    this._bubbleOverlay = overlay.checked;
                    this.renderFundBubbles();
                });
            }
            const refreshRotation = document.getElementById('rotationRefreshBtn');
            if (refreshRotation) {
                refreshRotation.addEventListener('click', () => this.loadRotation());
            }
            const play = document.getElementById('rotationPlayBtn');
            if (play) {
                play.addEventListener('click', () => this.handleRotationPlayClick());
            }
            const showAll = document.getElementById('rotationShowAllBtn');
            if (showAll) {
                showAll.addEventListener('click', () => this.clearRotationFocus({ jumpLatest: true }));
            }
            const focusDetail = document.getElementById('rotationFocusDetailBtn');
            if (focusDetail) {
                focusDetail.addEventListener('click', () => this.openRotationFocusDetail());
            }
            const boardPick = document.getElementById('rotationBoardPick');
            if (boardPick) {
                const applyPick = () => this.applyRotationBoardPick({ play: false });
                boardPick.addEventListener('change', applyPick);
                boardPick.addEventListener('keydown', (event) => {
                    if (event.key === 'Enter') {
                        event.preventDefault();
                        this.applyRotationBoardPick({ play: true });
                    }
                });
            }
            const trail = document.getElementById('rotationTrail');
            if (trail) {
                trail.addEventListener('change', () => this.renderRotationFrame());
            }
            const speed = document.getElementById('rotationSpeed');
            if (speed) {
                speed.addEventListener('change', () => {
                    if (this._rotationPlaying) {
                        this.stopRotationPlayback();
                        this.handleRotationPlayClick();
                    }
                });
            }
            const slider = document.getElementById('rotationSlider');
            if (slider) {
                slider.addEventListener('input', () => {
                    this.stopRotationPlayback();
                    this._rotationIndex = Number(slider.value) || 0;
                    this.renderRotationFrame();
                    this._syncRotationPlayButton();
                });
            }
            window.addEventListener('resize', () => {
                if (this.fundBubbleChart) this.fundBubbleChart.resize();
                if (this.rotationChart) this.rotationChart.resize();
            });
        },

        clearRotationFocus(options) {
            const rerender = !(options && options.rerender === false);
            this.stopRotationPlayback();
            this._rotationFocusCode = null;
            this._rotationFocusName = null;
            const pick = document.getElementById('rotationBoardPick');
            if (pick && !(options && options.keepPick)) pick.value = '';
            this._syncRotationFocusBar();
            if (options && options.jumpLatest) {
                this._rotationIndex = Math.max(0, (this._rotationDates || []).length - 1);
            }
            if (rerender && this.currentTab === 'rotation') this.renderRotationFrame();
        },

        setRotationFocus(code, name, options) {
            const boardCode = String(code || '').trim();
            if (!boardCode) return;
            this._rotationFocusCode = boardCode;
            this._rotationFocusName = String(name || boardCode).trim() || boardCode;
            const pick = document.getElementById('rotationBoardPick');
            if (pick) pick.value = this._rotationFocusName;
            this._syncRotationFocusBar();
            if (options && options.play) this.playRotationFocus();
            else if (this.currentTab === 'rotation') this.renderRotationFrame();
        },

        _syncRotationFocusBar() {
            const focused = Boolean(this._rotationFocusCode);
            const showAll = document.getElementById('rotationShowAllBtn');
            const detail = document.getElementById('rotationFocusDetailBtn');
            if (showAll) showAll.hidden = !focused;
            if (detail) detail.hidden = !focused;
            const pick = document.getElementById('rotationBoardPick');
            if (pick && focused && !pick.value) pick.value = this._rotationFocusName || this._rotationFocusCode;
        },

        _fillRotationBoardPicker() {
            const list = document.getElementById('rotationBoardList');
            if (!list) return;
            const boards = ((this.rotationPayload || {}).boards || [])
                .slice()
                .sort((a, b) => String(a.board_name || '').localeCompare(String(b.board_name || ''), 'zh'));
            list.innerHTML = boards.map((board) => {
                const name = String(board.board_name || board.board_code || '').replace(/"/g, '');
                const code = String(board.board_code || '').replace(/"/g, '');
                return `<option value="${name}" data-code="${code}"></option>`;
            }).join('');
        },

        _resolveRotationBoardPick(raw) {
            const text = String(raw || '').trim();
            if (!text) return null;
            const boards = (this.rotationPayload || {}).boards || [];
            const exact = boards.find((board) => board.board_name === text || board.board_code === text);
            if (exact) return exact;
            const lower = text.toLowerCase();
            const fuzzy = boards.find((board) => {
                const name = String(board.board_name || '').toLowerCase();
                const code = String(board.board_code || '').toLowerCase();
                return name.includes(lower) || code.includes(lower);
            });
            return fuzzy || null;
        },

        applyRotationBoardPick(options) {
            const pick = document.getElementById('rotationBoardPick');
            const board = this._resolveRotationBoardPick(pick && pick.value);
            if (!board) {
                if (pick && String(pick.value || '').trim()) {
                    const status = document.getElementById('rotationStatus');
                    if (status) status.textContent = `未找到「${String(pick.value).trim()}」，请从下拉列表里选一个完整名称。`;
                }
                return false;
            }
            this.setRotationFocus(board.board_code, board.board_name, { play: Boolean(options && options.play) });
            return true;
        },

        handleRotationPlayClick() {
            const pick = document.getElementById('rotationBoardPick');
            const typed = String((pick && pick.value) || '').trim();
            if (typed) {
                const ok = this.applyRotationBoardPick({ play: true });
                if (ok) return;
            }
            if (this._rotationFocusCode) {
                this.playRotationFocus();
                return;
            }
            this.toggleRotationPlayback();
        },

        playRotationFocus() {
            const dates = this._rotationDates || [];
            if (!dates.length || !this._rotationFocusCode) return;
            this.stopRotationPlayback();
            this._rotationIndex = 0;
            this.renderRotationFrame();
            this.toggleRotationPlayback();
        },

        openRotationFocusDetail() {
            if (!this._rotationFocusCode) return;
            const kind = (this.rotationPayload && this.rotationPayload.board_kind) || this._boardKindQuery();
            this.showSectorDetail(
                this._rotationFocusName || this._rotationFocusCode,
                this._rotationFocusCode,
                'tonghuashun',
                kind
            );
        },

        async loadFundBubbles() {
            const status = document.getElementById('fundBubbleStatus');
            const meta = document.getElementById('fundBubbleMeta');
            if (status) status.textContent = '正在加载最新交易日的行业资金流与轮动象限…';
            if (meta) meta.textContent = '';
            try {
                if (typeof ensureEchartsLoaded === 'function') await ensureEchartsLoaded();
                if (typeof echarts === 'undefined') throw new Error('图表组件未加载');
                const response = await fetch(`${this.API_BASE_URL}/api/market/fund-bubbles?board_kind=${this._boardKindQuery()}&include_rotation=1`);
                const result = await response.json();
                if (!response.ok || !result.success) {
                    throw new Error(result.message || '获取行业资金气泡失败');
                }
                this.fundBubblePayload = result.data || { items: [] };
                if (this.currentTab === 'fund-bubbles') this.renderFundBubbles();
            } catch (error) {
                console.error('行业资金气泡加载失败:', error);
                if (status) status.textContent = '行业资金气泡加载失败，请稍后刷新。';
            }
        },

        _bubbleOverlayOn() {
            const box = document.getElementById('fundBubbleOverlay');
            if (box) this._bubbleOverlay = !!box.checked;
            const payload = this.fundBubblePayload || {};
            const rotation = payload.rotation || {};
            return this._bubbleOverlay && rotation.enabled !== false;
        },

        _bubbleQuadrantMeta(payload) {
            const summary = payload.flow_rotation || {};
            const counts = summary.quadrant_counts || {};
            const name = (key) => (QUADRANTS[key] || QUADRANTS.neutral).name;
            const parts = ['leading', 'weakening', 'lagging', 'improving'].map(
                (key) => `${name(key)} ${counts[key] || 0}`
            );
            if (summary.uncovered) parts.push(`无轮动 ${summary.uncovered}`);
            return parts.join(' · ');
        },

        renderFundBubbles() {
            const el = document.getElementById('fundBubbleChart');
            const status = document.getElementById('fundBubbleStatus');
            const meta = document.getElementById('fundBubbleMeta');
            const quadrantMeta = document.getElementById('fundBubbleQuadrantMeta');
            const payload = this.fundBubblePayload || { items: [] };
            if (!el || typeof echarts === 'undefined') return;
            const items = payload.items || [];
            const overlay = this._bubbleOverlayOn();
            if (meta) {
                const date = payload.trade_date || '无数据';
                const label = this._boardKindLabel(payload.board_kind);
                meta.textContent = `${date} · ${payload.board_count || 0} 个${label} · 流入 ${payload.in_count || 0} · 流出 ${payload.out_count || 0}`;
            }
            if (quadrantMeta) {
                const rotation = payload.rotation || {};
                quadrantMeta.textContent = overlay && rotation.enabled !== false
                    ? this._bubbleQuadrantMeta(payload)
                    : '';
            }
            if (window.MarketsChartGuides) {
                MarketsChartGuides.mountGuide('fund-bubbles', 'fundBubbles');
                MarketsChartGuides.setSummary(
                    'fundBubbles',
                    MarketsChartGuides.summarizeFundBubbles({
                        payload,
                        overlay,
                    })
                );
            }

            if (!items.length) {
                if (this.fundBubbleChart) this.fundBubbleChart.clear();
                if (status) status.textContent = payload.note || '暂无行业资金流。';
                return;
            }
            const labeled = new Set(
                items.slice().sort((a, b) => Math.abs(b.main_net_yi) - Math.abs(a.main_net_yi))
                    .slice(0, 12)
                    .map((item) => item.board_code)
            );
            const ordered = items.slice().sort(
                (a, b) => Math.abs(a.main_net_yi) - Math.abs(b.main_net_yi)
            );
            if (!this.fundBubbleChart) {
                this.fundBubbleChart = echarts.init(el);
                this.fundBubbleChart.on('click', (params) => {
                    const data = (params && params.data) || {};
                    if (!data.board_code) return;
                    const kind = (this.fundBubblePayload && this.fundBubblePayload.board_kind) || this._boardKindQuery();
                    this.showSectorDetail(data.name, data.board_code, 'tonghuashun', kind);
                });
            }
            const axis = {
                nameTextStyle: { color: '#8b9aab', fontSize: 12 },
                axisLabel: { color: '#8b9aab' },
                axisLine: { lineStyle: { color: 'rgba(217,226,236,0.25)' } },
                splitLine: { lineStyle: { color: 'rgba(217,226,236,0.08)' } },
            };
            const ringSeries = overlay ? [{
                id: 'rotation-rings',
                type: 'scatter',
                silent: true,
                z: 1,
                tooltip: { show: false },
                emphasis: { disabled: true },
                symbolSize: (value) => bubbleSize(value[1]) + 7,
                data: ordered
                    .filter((item) => item.rotation_quadrant)
                    .map((item) => ({
                        name: item.board_name,
                        board_code: item.board_code,
                        value: [item.change_percent, item.main_net_yi],
                        itemStyle: {
                            color: 'transparent',
                            borderColor: (QUADRANTS[item.rotation_quadrant] || QUADRANTS.neutral).color,
                            borderWidth: 1.8,
                            opacity: 0.9,
                        },
                    })),
            }] : [];
            const bubbleSeries = {
                id: 'fund-bubbles',
                type: 'scatter',
                z: 3,
                data: ordered.map((item) => {
                    const trap = item.change_percent > 0 && item.main_net_yi < 0;
                    const color = item.direction === 'in'
                        ? '#d61f28'
                        : (item.direction === 'out' ? '#0f9d5c' : '#8b9aab');
                    return {
                        name: item.board_name,
                        board_code: item.board_code,
                        value: [item.change_percent, item.main_net_yi],
                        rotation_quadrant: item.rotation_quadrant,
                        rotation_label: item.rotation_label,
                        rs_ratio: item.rs_ratio,
                        rs_momentum: item.rs_momentum,
                        signal_label: item.signal_label,
                        signal_note: item.signal_note,
                        itemStyle: {
                            color,
                            borderColor: trap ? '#f7fafc' : 'transparent',
                            borderWidth: trap ? 1.5 : 0,
                            opacity: 0.78,
                        },
                    };
                }),
                symbolSize: (value) => bubbleSize(value[1]),
                emphasis: { focus: 'self', scale: 1.2 },
                label: {
                    show: true,
                    color: '#f7fafc',
                    fontSize: 11,
                    formatter: (params) => {
                        const data = params.data || {};
                        if (!labeled.has(data.board_code)) return '';
                        const tag = overlay && data.rotation_label ? ` ${data.rotation_label}` : '';
                        return `${data.name}${tag}\n${formatYi((params.value || [])[1])}`;
                    },
                },
                labelLayout: { hideOverlap: true },
                markLine: {
                    silent: true,
                    symbol: 'none',
                    label: { show: false },
                    lineStyle: { color: 'rgba(217,226,236,0.35)', type: 'dashed' },
                    data: [{ xAxis: 0 }, { yAxis: 0 }],
                },
            };
            this.fundBubbleChart.setOption({
                ...chartTheme,
                grid: { left: 58, right: 28, top: 36, bottom: 46 },
                tooltip: {
                    ...chartTheme.tooltip,
                    trigger: 'item',
                    formatter: (params) => {
                        const data = params.data || {};
                        const yi = (params.value || [])[1];
                        const change = (params.value || [])[0];
                        const lines = [
                            data.name,
                            `涨跌幅 ${formatPercent(change)}`,
                            `主力净流入 ${formatYi(yi)}`,
                        ];
                        if (overlay && data.rotation_label) {
                            lines.push(`轮动 ${data.rotation_label} · 相对强弱 ${data.rs_ratio} / 动量 ${data.rs_momentum}`);
                        }
                        if (change > 0 && yi < 0) lines.push('上涨但主力净流出');
                        if (overlay && data.signal_label) {
                            lines.push(`${data.signal_label}｜${data.signal_note || ''}`);
                        }
                        return lines.join('<br/>');
                    },
                },
                dataZoom: [
                    {
                        type: 'inside',
                        xAxisIndex: 0,
                        filterMode: 'none',
                        zoomOnMouseWheel: true,
                        moveOnMouseMove: true,
                        moveOnMouseWheel: false,
                    },
                    {
                        type: 'inside',
                        yAxisIndex: 0,
                        filterMode: 'none',
                        zoomOnMouseWheel: true,
                        moveOnMouseMove: true,
                        moveOnMouseWheel: false,
                    },
                ],
                xAxis: {
                    ...axis,
                    type: 'value',
                    name: '涨跌幅 %',
                    nameLocation: 'middle',
                    nameGap: 28,
                    scale: true,
                },
                yAxis: {
                    ...axis,
                    type: 'value',
                    name: '净流入（亿）',
                    nameLocation: 'end',
                    nameGap: 10,
                    scale: true,
                },
                series: [...ringSeries, bubbleSeries],
            }, true);
            this.fundBubbleChart.resize();
            if (status) {
                const label = this._boardKindLabel(payload.board_kind);
                const rotation = payload.rotation || {};
                const summary = payload.flow_rotation || {};
                const lines = [];
                if (overlay && rotation.enabled !== false) {
                    lines.push('外环=相对轮动象限（领先/转弱/落后/改善），填充色=主力资金方向。');
                    const alerts = (summary.alerts || []).filter((item) => item.signal_key === 'reversal_alert' || item.signal_key === 'ebb_exit');
                    if (alerts.length) {
                        lines.push(`预警：${alerts.slice(0, 4).map((item) => `${item.board_name}（${item.signal_label}）`).join('、')}。`);
                    }
                }
                lines.push(`红为净流入，绿为净流出，白边是上涨但资金流出。同一天多数${label}的涨跌和资金流接近，会挤在一起；滚轮放大，拖动平移。点击气泡看详情。`);
                status.textContent = lines.join('');
            }
            if (window.MarketsChartGuides) {
                MarketsChartGuides.mountGuide('fund-bubbles', 'fundBubbles');
                MarketsChartGuides.setSummary(
                    'fundBubbles',
                    MarketsChartGuides.summarizeFundBubbles({
                        payload,
                        overlay,
                    })
                );
            }
        },

        async loadRotation() {
            const status = document.getElementById('rotationStatus');
            const meta = document.getElementById('rotationMeta');
            this.stopRotationPlayback();
            this.clearRotationFocus({ rerender: false });
            if (status) status.textContent = '正在计算行业相对沪深300的轮动…';
            if (meta) meta.textContent = '';
            try {
                if (typeof ensureEchartsLoaded === 'function') await ensureEchartsLoaded();
                if (typeof echarts === 'undefined') throw new Error('图表组件未加载');
                // lookback=250：约一年交易日；前 window×2 根用于双 SMA 预热，回放起点才会落在有效点上
                const response = await fetch(`${this.API_BASE_URL}/api/market/rotation?window=10&lookback=250&board_kind=${this._boardKindQuery()}`);
                const result = await response.json();
                if (!response.ok || !result.success) {
                    throw new Error(result.message || '获取相对轮动失败');
                }
                this.rotationPayload = result.data || { dates: [], boards: [] };
                this._rotationDates = (this.rotationPayload.dates || []).slice();
                this._rotationIndex = Math.max(0, this._rotationDates.length - 1);
                this._fillRotationBoardPicker();
                if (this.currentTab === 'rotation') this.renderRotationFrame();
            } catch (error) {
                console.error('相对轮动加载失败:', error);
                if (status) status.textContent = '相对轮动加载失败，请稍后刷新。';
            }
        },

        _rotationTrailLength() {
            const select = document.getElementById('rotationTrail');
            const value = Number(select && select.value);
            return value >= 2 ? value : 5;
        },

        _rotationSpeed() {
            const select = document.getElementById('rotationSpeed');
            const value = Number(select && select.value);
            return value > 0 ? value : 1;
        },

        stopRotationPlayback() {
            this._rotationPlaying = false;
            if (this._rotationTimer) {
                clearTimeout(this._rotationTimer);
                this._rotationTimer = null;
            }
            this._syncRotationPlayButton();
        },

        _syncRotationPlayButton() {
            const btn = document.getElementById('rotationPlayBtn');
            if (!btn) return;
            const dates = this._rotationDates || [];
            const atEnd = !dates.length || this._rotationIndex >= dates.length - 1;
            if (this._rotationPlaying) btn.textContent = '暂停';
            else if (atEnd) btn.textContent = '回放';
            else btn.textContent = '继续';
        },

        toggleRotationPlayback() {
            const dates = this._rotationDates || [];
            if (!dates.length) return;
            if (this._rotationPlaying) {
                this.stopRotationPlayback();
                return;
            }
            if (this._rotationIndex >= dates.length - 1) {
                this._rotationIndex = 0;
                this.renderRotationFrame();
            }
            this._rotationPlaying = true;
            this._syncRotationPlayButton();
            const tick = () => {
                if (!this._rotationPlaying) return;
                if (this._rotationIndex >= dates.length - 1) {
                    this.stopRotationPlayback();
                    return;
                }
                this._rotationIndex += 1;
                this.renderRotationFrame();
                this._rotationTimer = setTimeout(tick, Math.round(650 / this._rotationSpeed()));
            };
            this._rotationTimer = setTimeout(tick, Math.round(650 / this._rotationSpeed()));
        },

        renderRotationFrame() {
            const el = document.getElementById('rotationChart');
            const status = document.getElementById('rotationStatus');
            const meta = document.getElementById('rotationMeta');
            const slider = document.getElementById('rotationSlider');
            const payload = this.rotationPayload || { dates: [], boards: [] };
            const dates = this._rotationDates || [];
            if (!el || typeof echarts === 'undefined') return;
            if (!dates.length || !(payload.boards || []).length) {
                if (this.rotationChart) this.rotationChart.clear();
                if (slider) {
                    slider.max = 0;
                    slider.value = 0;
                }
                if (meta) meta.textContent = '';
                if (status) status.textContent = payload.note || '暂无相对轮动数据。';
                if (window.MarketsChartGuides) {
                    MarketsChartGuides.mountGuide('rotation', 'rotation');
                    MarketsChartGuides.setSummary(
                        'rotation',
                        MarketsChartGuides.summarizeRotation({
                            payload,
                            dates,
                            index: 0,
                            visible: [],
                        })
                    );
                }
                this._syncRotationPlayButton();
                return;
            }
            const index = Math.min(Math.max(this._rotationIndex, 0), dates.length - 1);
            this._rotationIndex = index;
            const cursor = dates[index];
            const trail = this._rotationTrailLength();
            const focusCode = this._rotationFocusCode;
            if (focusCode) {
                const stillThere = (payload.boards || []).some((board) => board.board_code === focusCode);
                if (!stillThere) this.clearRotationFocus({ rerender: false });
            }
            const activeFocus = this._rotationFocusCode;
            const visible = [];
            (payload.boards || []).forEach((board) => {
                if (activeFocus && board.board_code !== activeFocus) return;
                const points = (board.points || []).filter((point) => point.trade_date <= cursor);
                const isFocus = Boolean(activeFocus && board.board_code === activeFocus);
                // 锁定单板块时画出截至当前帧的完整路径；全景模式仍用拖尾。
                const slice = isFocus || activeFocus ? points : points.slice(-trail);
                if (!slice.length) return;
                visible.push({ board, slice, isFocus });
            });
            let minX = 100;
            let maxX = 100;
            let minY = 100;
            let maxY = 100;
            const boundsSource = activeFocus
                ? (((payload.boards || []).find((board) => board.board_code === activeFocus) || {}).points || [])
                : null;
            const boundPoints = boundsSource && boundsSource.length
                ? boundsSource
                : visible.flatMap((item) => item.slice);
            boundPoints.forEach((point) => {
                minX = Math.min(minX, point.rs_ratio);
                maxX = Math.max(maxX, point.rs_ratio);
                minY = Math.min(minY, point.rs_momentum);
                maxY = Math.max(maxY, point.rs_momentum);
            });
            const padX = Math.max(0.8, (maxX - minX) * 0.12);
            const padY = Math.max(0.8, (maxY - minY) * 0.12);
            minX -= padX;
            maxX += padX;
            minY -= padY;
            maxY += padY;
            if (slider) {
                slider.max = String(dates.length - 1);
                slider.value = String(index);
            }
            if (meta) {
                const bench = payload.benchmark_name || '沪深300';
                const label = this._boardKindLabel(payload.board_kind);
                const focusTag = activeFocus
                    ? ` · 锁定 ${this._rotationFocusName || activeFocus}`
                    : ` · ${visible.length}个${label}`;
                meta.textContent = `${cursor} · 相对${bench} · 平滑${payload.window || 10}日 · 拖尾${trail}日${focusTag}`;
            }
            this._syncRotationFocusBar();
            if (!this.rotationChart) {
                this.rotationChart = echarts.init(el);
                this.rotationChart.on('click', (params) => {
                    if (!params || !params.seriesId || params.seriesId === 'guides') return;
                    const code = String(params.seriesId);
                    const name = params.seriesName || code;
                    if (this._rotationFocusCode === code) {
                        this.openRotationFocusDetail();
                        return;
                    }
                    this.setRotationFocus(code, name, { play: true });
                });
            }
            const axis = {
                nameTextStyle: { color: '#8b9aab', fontSize: 12 },
                axisLabel: {
                    color: '#8b9aab',
                    formatter: (value) => {
                        const number = Number(value);
                        return Number.isFinite(number) ? number.toFixed(1) : value;
                    },
                },
                axisLine: { lineStyle: { color: 'rgba(217,226,236,0.25)' } },
                splitLine: { lineStyle: { color: 'rgba(217,226,236,0.08)' } },
            };
            const series = [{
                id: 'guides',
                type: 'line',
                data: [],
                silent: true,
                tooltip: { show: false },
                markLine: {
                    silent: true,
                    symbol: 'none',
                    label: { show: false },
                    lineStyle: { color: 'rgba(217,226,236,0.35)' },
                    data: [{ xAxis: 100 }, { yAxis: 100 }],
                },
                markArea: {
                    silent: true,
                    label: {
                        color: 'rgba(217,226,236,0.45)',
                        fontSize: 12,
                        distance: 8,
                    },
                    data: [
                        [
                            {
                                name: '改善',
                                xAxis: minX,
                                yAxis: 100,
                                itemStyle: { color: 'rgba(111,140,255,0.08)' },
                                label: { position: 'insideTopLeft' },
                            },
                            { xAxis: 100, yAxis: maxY },
                        ],
                        [
                            {
                                name: '领先',
                                xAxis: 100,
                                yAxis: 100,
                                itemStyle: { color: 'rgba(214,31,40,0.08)' },
                                label: { position: 'insideTopLeft' },
                            },
                            { xAxis: maxX, yAxis: maxY },
                        ],
                        [
                            {
                                name: '落后',
                                xAxis: minX,
                                yAxis: minY,
                                itemStyle: { color: 'rgba(15,157,92,0.08)' },
                                // 贴在下半区底部，避免贴着 y=100 看起来像在「改善」里
                                label: { position: 'insideBottomLeft' },
                            },
                            { xAxis: 100, yAxis: 100 },
                        ],
                        [
                            {
                                name: '转弱',
                                xAxis: 100,
                                yAxis: minY,
                                itemStyle: { color: 'rgba(201,162,39,0.08)' },
                                label: { position: 'insideBottomLeft' },
                            },
                            { xAxis: maxX, yAxis: 100 },
                        ],
                    ],
                },
            }];
            visible.forEach(({ board, slice, isFocus }) => {
                const head = slice[slice.length - 1];
                const tone = QUADRANTS[head.quadrant] || QUADRANTS.neutral;
                series.push({
                    id: board.board_code,
                    name: board.board_name,
                    type: 'line',
                    z: isFocus ? 12 : 2,
                    data: slice.map((point) => [
                        point.rs_ratio,
                        point.rs_momentum,
                        point.quadrant,
                        point.trade_date || '',
                    ]),
                    showSymbol: true,
                    symbol: 'circle',
                    symbolSize: (value, params) => {
                        if (params.dataIndex !== slice.length - 1) return isFocus ? 6 : 5;
                        return isFocus ? 13 : 11;
                    },
                    lineStyle: {
                        width: isFocus ? 2.6 : 1.6,
                        color: tone.color,
                    },
                    itemStyle: { color: tone.color },
                    endLabel: {
                        show: true,
                        formatter: () => board.board_name,
                        color: '#d9e2ec',
                        fontSize: isFocus ? 12 : 11,
                        fontWeight: isFocus ? 600 : 400,
                    },
                    labelLayout: { hideOverlap: true },
                    tooltip: {
                        formatter: (params) => {
                            const ratio = (params.value || [])[0];
                            const momentum = (params.value || [])[1];
                            const key = (params.value || [])[2];
                            const tradeDate = (params.value || [])[3] || '';
                            const name = (QUADRANTS[key] || QUADRANTS.neutral).name;
                            const hint = activeFocus === board.board_code
                                ? '再次点击打开板块详情'
                                : '点击锁定并回放该板块';
                            return [
                                params.seriesName,
                                tradeDate ? `交易日 ${tradeDate}` : '',
                                `相对强弱 ${ratio}`,
                                `相对动量 ${momentum}`,
                                name,
                                hint,
                            ].filter(Boolean).join('<br/>');
                        },
                    },
                });
            });
            this.rotationChart.setOption({
                ...chartTheme,
                animation: false,
                grid: { left: 56, right: 28, top: 24, bottom: 46 },
                xAxis: {
                    ...axis,
                    type: 'value',
                    min: minX,
                    max: maxX,
                    name: '相对强弱',
                    nameLocation: 'middle',
                    nameGap: 28,
                },
                yAxis: {
                    ...axis,
                    type: 'value',
                    min: minY,
                    max: maxY,
                    name: '相对动量',
                    nameLocation: 'middle',
                    nameGap: 40,
                },
                series,
            }, true);
            this.rotationChart.resize();
            if (status) {
                status.textContent = activeFocus
                    ? `正在看「${this._rotationFocusName || activeFocus}」：点「回放」看它怎么走，点「显示全部」回到全景，点「详情」打开板块页。`
                    : '用法：在上方「板块」框输入名称（可下拉选），再点「回放」。不选板块时，「回放」是全景动画。';
            }
            if (window.MarketsChartGuides) {
                MarketsChartGuides.mountGuide('rotation', 'rotation');
                MarketsChartGuides.setSummary(
                    'rotation',
                    MarketsChartGuides.summarizeRotation({
                        payload,
                        dates,
                        index,
                        visible,
                    })
                );
            }
            this._syncRotationPlayButton();
        },
    });

    document.addEventListener('DOMContentLoaded', () => {
        if (typeof MarketsPage !== 'undefined' && MarketsPage.bindFlowRotation) {
            MarketsPage.bindFlowRotation();
        }
    });
})();
