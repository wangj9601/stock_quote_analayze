<template>
  <div class="smc-events-page">
    <div class="page-head">
      <div>
        <h2 class="page-title">SMC 结构事件查询</h2>
        <p class="page-sub">
          {{ periodLabel }} CHOCH / BOS / 结构位移未确认 · Point-in-Time 收盘入库 · 本地复权因子前复权
          <template v-if="filters.trade_grade"> · 当前：交易级（少而准，默认 S/A/B）</template>
          <template v-if="filters.period === 'weekly'"> · 周五标签 / 仅已收盘周</template>
          <template v-else-if="filters.period === 'monthly'"> · 月末交易日标签 / 仅已收盘月</template>
        </p>
      </div>
      <div class="head-actions">
        <el-button type="primary" @click="openRecomputeDialog">手动补算 / 重跑</el-button>
        <el-button :loading="exporting" @click="handleExportCsv">导出 CSV</el-button>
        <el-button @click="refreshAll">刷新</el-button>
      </div>
    </div>

    <!-- 筛选栏 -->
    <el-card shadow="never" class="filter-card">
      <el-form :inline="true" :model="filters" size="small" class="filter-form">
        <el-form-item label="周期">
          <el-radio-group v-model="filters.period" @change="onPeriodChange">
            <el-radio-button value="daily">日线</el-radio-button>
            <el-radio-button value="weekly">周线</el-radio-button>
            <el-radio-button value="monthly">月线</el-radio-button>
          </el-radio-group>
        </el-form-item>

        <el-form-item label="日期模式">
          <el-radio-group v-model="dateMode" @change="onDateModeChange">
            <el-radio-button value="single">{{ singleDateModeLabel }}</el-radio-button>
            <el-radio-button value="range">区间</el-radio-button>
          </el-radio-group>
        </el-form-item>

        <el-form-item v-if="dateMode === 'single'" :label="singleDateFieldLabel">
          <el-date-picker
            v-model="filters.trade_date"
            type="date"
            value-format="YYYY-MM-DD"
            :placeholder="singleDatePlaceholder"
            clearable
            style="width: 145px"
            @change="handleSearch"
          />
        </el-form-item>

        <el-form-item v-if="dateMode === 'single' && availableDates.length" label="快捷切换">
          <el-select
            v-model="filters.trade_date"
            placeholder="最近已入库日期"
            clearable
            style="width: 195px"
            @change="handleSearch"
          >
            <el-option
              v-for="d in availableDates"
              :key="d.trade_date"
              :label="`${d.trade_date}（${d.total}条 / 多${d.bullish} 空${d.bearish}）`"
              :value="d.trade_date"
            />
          </el-select>
        </el-form-item>

        <el-form-item v-if="dateMode === 'range'" label="日期区间">
          <el-date-picker
            v-model="dateRange"
            type="daterange"
            value-format="YYYY-MM-DD"
            range-separator="至"
            start-placeholder="开始日"
            end-placeholder="结束日"
            style="width: 240px"
            @change="handleSearch"
          />
        </el-form-item>

        <el-form-item label="标的类型">
          <el-select v-model="filters.market_type" style="width: 140px" @change="onMarketTypeChange">
            <el-option label="A股个股" value="CN" />
            <el-option label="系统自选股" value="WATCHLIST" />
            <el-option label="A股指数" value="CN_IDX" />
            <el-option label="行业板块" value="CN_IND" />
            <el-option label="概念板块" value="CN_CON" />
            <el-option label="港股个股" value="HK" />
          </el-select>
        </el-form-item>

        <el-form-item label="代码/名称">
          <el-input
            v-model="filters.code_or_name"
            :placeholder="codePlaceholder"
            clearable
            style="width: 150px"
            @keyup.enter="handleSearch"
            @clear="handleSearch"
          />
        </el-form-item>

        <el-form-item label="事件类型">
          <el-select v-model="filters.event_type" clearable placeholder="全部" style="width: 105px" @change="handleSearch">
            <el-option label="CHOCH" value="choch" />
            <el-option label="BOS" value="bos" />
          </el-select>
        </el-form-item>

        <el-form-item label="方向">
          <el-select v-model="filters.direction" clearable placeholder="全部" style="width: 100px" @change="handleSearch">
            <el-option label="看涨" value="bullish" />
            <el-option label="看跌" value="bearish" />
          </el-select>
        </el-form-item>

        <el-form-item :label="trendFilterLabel">
          <el-select v-model="filters.trend" clearable placeholder="全部" style="width: 120px" @change="handleSearch">
            <el-option label="上升趋势" value="uptrend" />
            <el-option label="下降趋势" value="downtrend" />
            <el-option label="趋势转换" value="transition" />
            <el-option label="震荡整理" value="range" />
            <el-option label="信息不足" value="insufficient" />
          </el-select>
        </el-form-item>

        <el-form-item label="价格口径">
          <el-select v-model="filters.price_adjust" clearable placeholder="全部" style="width: 105px" @change="handleSearch">
            <el-option label="前复权" value="qfq" />
            <el-option label="不复权" value="none" />
          </el-select>
        </el-form-item>

        <el-form-item label="排序">
          <el-select v-model="filters.sort_by" style="width: 130px" @change="handleSearch">
            <el-option label="交易日" value="trade_date" />
            <el-option label="破位超幅|%|" value="excess_pct" />
            <el-option label="活跃OB数" value="active_ob_count" />
            <el-option label="未补FVG数" value="open_fvg_count" />
            <el-option label="股票代码" value="code" />
          </el-select>
        </el-form-item>

        <el-form-item v-if="filters.market_type === 'CN' || filters.market_type === 'HK' || filters.market_type === 'WATCHLIST'">
          <el-checkbox v-model="filters.exclude_st" @change="handleSearch">排除 ST/退</el-checkbox>
        </el-form-item>

        <el-form-item>
          <el-checkbox v-model="filters.trade_grade" @change="onTradeGradeChange">仅交易级</el-checkbox>
        </el-form-item>
        <el-form-item v-if="filters.trade_grade">
          <el-checkbox v-model="filters.only_grade_s" @change="onOnlyGradeSChange">
            仅 S 级共振
          </el-checkbox>
        </el-form-item>
        <el-form-item v-if="filters.trade_grade && !filters.only_grade_s">
          <el-checkbox v-model="filters.include_bos_continuation" @change="handleSearch">
            含 BOS 延续(C)
          </el-checkbox>
        </el-form-item>

        <el-form-item v-if="showContextBar" label="旁路窗口">
          <el-select v-model="contextLookbackDays" style="width: 112px" @change="loadContextForCurrentItems">
            <el-option
              v-for="opt in contextLookbackOptions"
              :key="opt.value"
              :label="opt.label"
              :value="opt.value"
            />
          </el-select>
        </el-form-item>
        <el-form-item v-if="showContextBar">
          <el-checkbox v-model="contextIncludeConcepts" @change="loadContextForCurrentItems">含概念旁路</el-checkbox>
        </el-form-item>

        <el-form-item>
          <el-button type="primary" @click="handleSearch">查询</el-button>
          <el-button @click="handleReset">重置</el-button>
        </el-form-item>
      </el-form>
    </el-card>

    <!-- 统计概览条（可点击 event_key 卡片快捷切换过滤） -->
    <div class="summary-strip">
      <div
        class="stat-pill stat-pill--total"
        :class="{ active: !filters.event_key }"
        @click="selectEventKey('')"
      >
        <span class="stat-label">
          总触发
          <small v-if="effectiveDateLabel" class="stat-date">({{ effectiveDateLabel }})</small>
        </span>
        <span class="stat-val">{{ summary.total }}</span>
        <span class="stat-sub">多 {{ summary.bullish }} / 空 {{ summary.bearish }}</span>
      </div>

      <div
        v-for="cfg in eventKeyCards"
        :key="cfg.key"
        class="stat-pill"
        :class="[`stat-pill--${cfg.tone}`, { active: filters.event_key === cfg.key }]"
        @click="toggleEventKey(cfg.key)"
      >
        <span class="stat-label">{{ cfg.label }}</span>
        <span class="stat-val">{{ summary.by_event_key[cfg.key] || 0 }}</span>
        <span class="stat-sub">{{ cfg.sub }}</span>
      </div>
    </div>

    <!-- 宽基旁路状态条（CN/自选 日/周/月线展示，4 条宽基独立呈现） -->
    <div
      v-if="showContextBar && contextIndexEvents.length"
      class="context-index-strip"
    >
      <span class="context-strip-title muted small-txt">
        宽基旁路（{{ contextWindowStripLabel }}）：
      </span>
      <span
        v-for="idxEv in contextIndexEvents"
        :key="idxEv.code"
        class="context-chip small-txt"
        :title="`${idxEv.name}(${idxEv.code}) ${idxEv.trade_date || ''} ${idxEv.event_key_label} ${idxEv.smc_summary || ''}`"
      >
        <strong>{{ idxEv.name || idxEv.code }}</strong>
        <el-tag
          size="small"
          :type="idxEv.event_key === 'structure_shift_unconfirmed' ? 'info' : (idxEv.direction === 'bullish' ? 'danger' : 'success')"
          effect="plain"
        >
          {{ (idxEv.event_type || '').toUpperCase() }}·{{ idxEv.direction === 'bullish' ? '多' : '空' }}
        </el-tag>
        <span v-if="idxEv.is_internal === true" class="muted">内</span>
        <span v-else-if="idxEv.is_internal === false" class="muted">主</span>
        <span class="muted">{{ formatContextAgo(idxEv.days_ago, true) }}</span>
      </span>
    </div>

    <!-- 结果表格 -->
    <el-card shadow="never" class="table-card">
      <el-table
        :data="items"
        v-loading="loading"
        stripe
        size="small"
        style="width: 100%"
        @row-click="openDetail"
      >
        <el-table-column prop="trade_date" label="交易日" width="102" fixed="left" />
        <el-table-column label="股票" width="150" fixed="left">
          <template #default="{ row }">
            <div class="stock-cell">
              <strong class="mono">{{ row.code }}</strong>
              <span class="stock-name">{{ row.name || '--' }}</span>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="结构事件" width="195">
          <template #default="{ row }">
            <div class="event-cell">
              <el-tag
                size="small"
                :type="eventTagType(row)"
                effect="dark"
              >
                {{ (row.event_type || '').toUpperCase() }} · {{ row.direction === 'bullish' ? '看涨' : '看跌' }}
              </el-tag>
              <span class="event-zh">{{ row.event_key_label || row.event_key }}</span>
            </div>
          </template>
        </el-table-column>

        <el-table-column v-if="filters.trade_grade" label="交易级" width="184">
          <template #default="{ row }">
            <div class="event-cell">
              <el-tag size="small" :type="tradeGradeTagType(row.trade_grade)" effect="dark">
                {{ row.trade_grade === 'S' ? 'S·共振' : (row.trade_grade || '--') }}
              </el-tag>
              <span class="event-zh">{{ row.trade_side_label || row.trade_side || '--' }}</span>
              <span v-if="row.prior_sweep_date" class="muted small-txt mono">
                前置扫单 {{ row.prior_sweep_date }}
              </span>
              <span v-if="row.trade_zone_label" class="muted small-txt mono">
                {{ row.trade_zone_label }}
                <template v-if="row.trade_zone_low != null">
                  [{{ fmtNum(row.trade_zone_low) }}–{{ fmtNum(row.trade_zone_high) }}]
                </template>
              </span>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="趋势 / 偏向" width="188">
          <template #default="{ row }">
            <div class="trend-cell">
              <div style="display: flex; align-items: center; gap: 4px; flex-wrap: wrap;">
                <el-tag size="small" :type="trendTagType(row.trend)" effect="plain">
                  {{ row.trend_label || row.trend || '--' }}
                </el-tag>
                <el-tag
                  v-if="row.is_internal === true"
                  size="small"
                  type="info"
                  effect="plain"
                >
                  内部
                </el-tag>
                <el-tag
                  v-else-if="row.is_internal === false"
                  size="small"
                  type="success"
                  effect="plain"
                >
                  主结构
                </el-tag>
              </div>
              <span class="muted small-txt">
                展示偏向：{{ row.structure_bias_label || row.structure_bias || '--' }}
                <template v-if="row.break_context_bias_label && row.break_context_bias !== row.structure_bias">
                  ｜语境：{{ row.break_context_bias_label }}
                </template>
              </span>
              <span
                v-if="row.trend_reason_label || row.confirmed_structure_chain"
                class="muted small-txt mono"
                :title="`原因：${row.trend_reason_label || row.trend_reason || '--'}；已确认结构链：${row.confirmed_structure_chain || '--'}`"
              >
                <template v-if="row.trend_reason_label">{{ row.trend_reason_label }}</template>
                <template v-if="row.trend_reason_label && row.confirmed_structure_chain"> · </template>
                <template v-if="row.confirmed_structure_chain">{{ row.confirmed_structure_chain }}</template>
              </span>
              <span
                v-if="row.sample_bars != null && row.design_window != null && row.sample_bars < row.design_window"
                class="muted small-txt"
                :title="`当前有效K线 ${row.sample_bars} 根，短于该周期设计窗口 ${row.design_window} 根`"
              >
                样本 {{ row.sample_bars }}/{{ row.design_window }}
              </span>
            </div>
          </template>
        </el-table-column>

        <el-table-column v-if="showContextBar" label="板块旁路(同花顺)" min-width="195">
          <template #default="{ row }">
            <div class="context-col">
              <template v-if="getRowIndustries(row.code).length">
                <span
                  v-for="ind in getRowIndustries(row.code)"
                  :key="`ind-${ind.code}`"
                  class="context-chip small-txt"
                  :title="`${ind.name}(${ind.code}) ${ind.trade_date || ''} ${ind.event_key_label}`"
                >
                  <span>{{ ind.name || ind.code }}</span>
                  <el-tag
                    size="small"
                    :type="ind.event_key === 'structure_shift_unconfirmed' ? 'info' : (ind.direction === 'bullish' ? 'danger' : 'success')"
                    effect="plain"
                  >
                    {{ (ind.event_type || '').toUpperCase() }}·{{ ind.direction === 'bullish' ? '多' : '空' }}
                  </el-tag>
                  <span v-if="ind.is_internal === true" class="muted">内</span>
                  <span class="muted">{{ formatContextAgo(ind.days_ago, false) }}</span>
                </span>
              </template>
              <template v-if="contextIncludeConcepts && getRowConcepts(row.code).length">
                <span
                  v-for="con in getRowConcepts(row.code).slice(0, 3)"
                  :key="`con-${con.code}`"
                  class="context-chip context-chip--concept small-txt"
                  :title="`概念 ${con.name}(${con.code}) ${con.trade_date || ''} ${con.event_key_label}`"
                >
                  <span>[概]{{ con.name || con.code }}</span>
                  <span :class="zoneDirClass(con.direction)">
                    {{ (con.event_type || '').toUpperCase() }}·{{ con.direction === 'bullish' ? '多' : '空' }}
                  </span>
                  <span class="muted">{{ formatContextAgo(con.days_ago, false) }}</span>
                </span>
                <span v-if="getRowConcepts(row.code).length > 3" class="muted small-txt">
                  +{{ getRowConcepts(row.code).length - 3 }}概念
                </span>
              </template>
              <span
                v-if="!getRowIndustries(row.code).length && !(contextIncludeConcepts && getRowConcepts(row.code).length)"
                class="muted small-txt"
              >--</span>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="破位关键价" width="140">
          <template #default="{ row }">
            <div class="mono">
              <div>{{ fmtNum(row.level) }}</div>
              <div class="muted small-txt">{{ row.level_date || '--' }}</div>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="收盘 / 超幅" width="130">
          <template #default="{ row }">
            <div class="mono">
              <div>{{ fmtNum(row.close) }}</div>
              <div :class="excessClass(row.excess_pct)">
                {{ row.excess_pct != null ? `${row.excess_pct > 0 ? '+' : ''}${Number(row.excess_pct).toFixed(2)}%` : '--' }}
              </div>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="活跃 OB" min-width="280">
          <template #default="{ row }">
            <div v-if="row.active_ob_count > 0" class="zone-cell">
              <div class="zone-meta">
                <el-tag size="small" type="info" class="zone-count-tag">{{ row.active_ob_count }} 个</el-tag>
                <span
                  v-if="row.active_ob_count > getZonePreview(row, 'ob').length"
                  class="zone-more muted"
                  title="点击查看详情展开全部"
                >
                  +{{ row.active_ob_count - getZonePreview(row, 'ob').length }}
                </span>
              </div>
              <div class="zone-list">
                <span
                  v-for="(z, idx) in getZonePreview(row, 'ob')"
                  :key="`ob-${idx}`"
                  class="zone-chip small-txt"
                >
                  <span :class="zoneDirClass(z.direction)">{{ dirZh(z.direction) }}</span>
                  <span class="mono">[{{ fmtNum(z.low) }}–{{ fmtNum(z.high) }}]</span>
                </span>
              </div>
            </div>
            <span v-else class="muted">--</span>
          </template>
        </el-table-column>

        <el-table-column label="未补 FVG" min-width="280">
          <template #default="{ row }">
            <div v-if="row.open_fvg_count > 0" class="zone-cell">
              <div class="zone-meta">
                <el-tag size="small" type="warning" class="zone-count-tag">{{ row.open_fvg_count }} 个</el-tag>
                <span
                  v-if="row.open_fvg_count > getZonePreview(row, 'fvg').length"
                  class="zone-more muted"
                  title="点击查看详情展开全部"
                >
                  +{{ row.open_fvg_count - getZonePreview(row, 'fvg').length }}
                </span>
              </div>
              <div class="zone-list">
                <span
                  v-for="(z, idx) in getZonePreview(row, 'fvg')"
                  :key="`fvg-${idx}`"
                  class="zone-chip small-txt"
                >
                  <span :class="zoneDirClass(z.direction)">{{ dirZh(z.direction) }}</span>
                  <span class="mono">[{{ fmtNum(z.low) }}–{{ fmtNum(z.high) }}]</span>
                </span>
              </div>
            </div>
            <span v-else class="muted">--</span>
          </template>
        </el-table-column>

        <el-table-column label="口径" width="75">
          <template #default="{ row }">
            <el-tag size="small" :type="row.price_adjust === 'qfq' ? 'success' : 'info'" effect="plain">
              {{ row.price_adjust === 'qfq' ? '前复权' : '不复权' }}
            </el-tag>
          </template>
        </el-table-column>

        <el-table-column label="操作" width="118" fixed="right">
          <template #default="{ row }">
            <el-button
              link
              type="warning"
              size="small"
              :loading="backfillKey === rowBackfillKey(row)"
              :disabled="recomputing && backfillKey !== rowBackfillKey(row)"
              @click.stop="backfillRow(row)"
            >补算</el-button>
            <el-button link type="primary" size="small" @click.stop="openDetail(row)">详情</el-button>
          </template>
        </el-table-column>
      </el-table>

      <div class="pager-bar">
        <el-pagination
          v-model:current-page="page"
          v-model:page-size="pageSize"
          :total="total"
          :page-sizes="[20, 50, 100, 200]"
          layout="total, sizes, prev, pager, next, jumper"
          @size-change="loadList"
          @current-change="loadList"
        />
      </div>
    </el-card>

    <!-- 详情抽屉 -->
    <el-drawer
      v-model="drawerVisible"
      :title="detailItem ? `${detailItem.code} ${detailItem.name} · ${detailItem.trade_date} SMC 明细` : 'SMC 明细'"
      size="560px"
    >
      <div v-loading="loadingDetail" class="detail-body">
        <template v-if="detailItem">
          <el-descriptions :column="2" border size="small" class="mb-3">
            <el-descriptions-item label="结构事件">
              <el-tag size="small" :type="eventTagType(detailItem)" effect="dark">
                {{ (detailItem.event_type || '').toUpperCase() }} · {{ detailItem.event_key_label }}
              </el-tag>
            </el-descriptions-item>
            <el-descriptions-item label="方向 / 口径">
              {{ dirZh(detailItem.direction) }} / {{ detailItem.price_adjust === 'qfq' ? '前复权' : '不复权' }}
            </el-descriptions-item>
            <el-descriptions-item label="日线趋势">
              {{ detailItem.trend_label || detailItem.trend || '--' }}
              <span v-if="detailItem.trend_reason_label" class="muted">
                （{{ detailItem.trend_reason_label }}）
              </span>
            </el-descriptions-item>
            <el-descriptions-item label="展示偏向 / 破位语境">
              {{ detailItem.structure_bias_label || detailItem.structure_bias || '--' }}
              /
              {{ detailItem.break_context_bias_label || detailItem.break_context_bias || '--' }}
            </el-descriptions-item>
            <el-descriptions-item v-if="detailItem.confirmed_structure_chain || detailItem.is_internal != null" label="已确认结构链" :span="2">
              <span class="mono">{{ detailItem.confirmed_structure_chain || '--' }}</span>
              <el-tag
                v-if="detailItem.is_internal === true"
                size="small"
                type="info"
                effect="plain"
                style="margin-left: 8px;"
              >
                内部结构
              </el-tag>
              <el-tag
                v-else-if="detailItem.is_internal === false"
                size="small"
                type="success"
                effect="plain"
                style="margin-left: 8px;"
              >
                主结构受保护位
              </el-tag>
            </el-descriptions-item>
            <el-descriptions-item label="破位价位">
              {{ fmtNum(detailItem.level) }}（{{ detailItem.level_date || '--' }}）
            </el-descriptions-item>
            <el-descriptions-item label="当日收盘 / 超幅">
              {{ fmtNum(detailItem.close) }} / {{ detailItem.excess_pct != null ? `${detailItem.excess_pct}%` : '--' }}
            </el-descriptions-item>
            <el-descriptions-item label="ATR(14)">
              {{ fmtNum(detailItem.atr) }}
            </el-descriptions-item>
            <el-descriptions-item label="破位缓冲倍数">
              {{ detailItem.buffer_mult ?? '--' }}
            </el-descriptions-item>
            <template v-if="detailItem.trade_grade">
              <el-descriptions-item label="交易等级">
                <el-tag size="small" :type="tradeGradeTagType(detailItem.trade_grade)" effect="dark">
                  {{ detailItem.trade_grade }}
                </el-tag>
              </el-descriptions-item>
              <el-descriptions-item label="交易方向">
                {{ detailItem.trade_side_label || detailItem.trade_side || '--' }}
              </el-descriptions-item>
              <el-descriptions-item label="观察价区" :span="2">
                <span v-if="detailItem.trade_zone_label" class="mono">
                  {{ detailItem.trade_zone_label }}
                  <template v-if="detailItem.trade_zone_low != null">
                    [{{ fmtNum(detailItem.trade_zone_low) }}–{{ fmtNum(detailItem.trade_zone_high) }}]
                  </template>
                </span>
                <span v-else>--</span>
              </el-descriptions-item>
            </template>
          </el-descriptions>

          <el-alert
            v-if="detailItem.trade_hint"
            type="warning"
            :closable="false"
            class="mb-3"
            :title="detailItem.trade_hint"
          />

          <el-alert
            v-if="detailItem.smc_summary"
            type="info"
            :closable="false"
            class="mb-3"
            :title="detailItem.smc_summary"
          />

          <h4 v-if="priceActionAnswers.length" class="sec-title">事件链</h4>
          <el-descriptions
            v-if="priceActionAnswers.length"
            :column="1"
            border
            size="small"
            class="mb-3"
          >
            <el-descriptions-item
              v-for="row in priceActionAnswers"
              :key="row.asked"
              :label="row.asked"
            >
              {{ row.text }}
            </el-descriptions-item>
          </el-descriptions>

          <template v-if="priceActionTradePlan">
            <h4 class="sec-title">交易计划参考（SL / TP / R:R）</h4>
            <el-descriptions
              v-if="priceActionTradePlan.valid"
              :column="2"
              border
              size="small"
              class="mb-3"
            >
              <el-descriptions-item label="入场参考价">
                {{ priceActionTradePlan.entry_ref ?? '--' }}
              </el-descriptions-item>
              <el-descriptions-item label="止损防守位(SL)">
                {{ priceActionTradePlan.stop_loss ?? '--' }}
                <span v-if="priceActionTradePlan.risk_pct != null" class="muted">
                  （风险 {{ priceActionTradePlan.risk_pct }}%）
                </span>
              </el-descriptions-item>
              <el-descriptions-item label="第一目标(TP1)">
                {{ priceActionTradePlan.tp1 ?? '--' }}
                <span v-if="priceActionTradePlan.rr_tp1 != null" class="muted">
                  （{{ priceActionTradePlan.rr_tp1 }}R）
                </span>
              </el-descriptions-item>
              <el-descriptions-item label="第二目标(TP2)">
                {{ priceActionTradePlan.tp2 ?? '--' }}
                <span v-if="priceActionTradePlan.rr_tp2 != null" class="muted">
                  （{{ priceActionTradePlan.rr_tp2 }}R · {{ priceActionTradePlan.rr_grade_label || '' }}）
                </span>
              </el-descriptions-item>
            </el-descriptions>
            <el-alert
              v-else-if="priceActionTradePlan.note"
              type="warning"
              :closable="false"
              class="mb-3"
              :title="priceActionTradePlan.note"
            />
          </template>

          <h4 class="sec-title">订单块 OB（{{ (detailItem.detail?.order_blocks || []).length }}）</h4>
          <el-table :data="detailItem.detail?.order_blocks || []" size="small" border class="mb-3">
            <el-table-column label="方向" width="70">
              <template #default="{ row }">{{ dirZh(row.direction) }}</template>
            </el-table-column>
            <el-table-column label="区间" width="145">
              <template #default="{ row }">
                <span class="mono">{{ fmtNum(row.low) }} – {{ fmtNum(row.high) }}</span>
              </template>
            </el-table-column>
            <el-table-column label="状态" width="90">
              <template #default="{ row }">
                <el-tag size="small" :type="row.status === 'active' ? 'success' : 'info'">
                  {{ row.status }}{{ row.relevance === 'remote' ? '·远' : '' }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="source_event" label="来源" min-width="110" />
            <el-table-column prop="bar_date" label="日期" width="98" />
          </el-table>

          <h4 class="sec-title">公允价值缺口 FVG（{{ (detailItem.detail?.fvgs || []).length }}）</h4>
          <el-table :data="detailItem.detail?.fvgs || []" size="small" border class="mb-3">
            <el-table-column label="方向" width="70">
              <template #default="{ row }">{{ dirZh(row.direction) }}</template>
            </el-table-column>
            <el-table-column label="区间" width="145">
              <template #default="{ row }">
                <span class="mono">{{ fmtNum(row.low) }} – {{ fmtNum(row.high) }}</span>
              </template>
            </el-table-column>
            <el-table-column label="状态" width="95">
              <template #default="{ row }">
                <el-tag size="small" :type="row.status === 'open' ? 'warning' : row.status === 'partial' ? 'primary' : 'info'">
                  {{ row.status }}{{ row.relevance === 'remote' ? '·远' : '' }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="start_date" label="起始日" width="98" />
            <el-table-column prop="end_date" label="形成日" width="98" />
          </el-table>

          <h4 class="sec-title">近端摆动点 HH/HL/LH/LL（{{ (detailItem.detail?.points || []).length }}）</h4>
          <el-table :data="detailItem.detail?.points || []" size="small" border>
            <el-table-column prop="date" label="日期" width="105" />
            <el-table-column label="类型" width="75">
              <template #default="{ row }">{{ row.kind === 'high' ? '高点' : '低点' }}</template>
            </el-table-column>
            <el-table-column label="价格" width="95">
              <template #default="{ row }"><span class="mono">{{ fmtNum(row.price) }}</span></template>
            </el-table-column>
            <el-table-column prop="structure" label="标注" />
          </el-table>
        </template>
      </div>
    </el-drawer>

    <!-- 手动补算 / 重跑对话框 -->
    <el-dialog v-model="recomputeVisible" title="手动补算 / 重跑 SMC 结构事件" width="520px">
      <el-form label-width="95px" size="small">
        <el-form-item label="重算模式">
          <el-radio-group v-model="recomputeForm.mode">
            <el-radio value="full">全部历史</el-radio>
            <el-radio value="single">单交易日</el-radio>
            <el-radio value="range">指定区间</el-radio>
          </el-radio-group>
        </el-form-item>

        <el-form-item v-if="recomputeForm.mode === 'single'" label="交易日">
          <el-date-picker
            v-model="recomputeForm.trade_date"
            type="date"
            value-format="YYYY-MM-DD"
            placeholder="留空=最新行情交易日"
            clearable
            style="width: 100%"
          />
        </el-form-item>

        <el-form-item v-else-if="recomputeForm.mode === 'range'" label="日期区间" required>
          <el-date-picker
            v-model="recomputeForm.range"
            type="daterange"
            value-format="YYYY-MM-DD"
            range-separator="至"
            start-placeholder="开始日"
            end-placeholder="结束日"
            style="width: 100%"
          />
        </el-form-item>

        <el-form-item label="标的类型" required>
          <el-checkbox-group v-model="recomputeForm.market_types">
            <el-checkbox value="CN">个股</el-checkbox>
            <el-checkbox value="CN_IDX">指数</el-checkbox>
            <el-checkbox value="CN_IND">行业</el-checkbox>
            <el-checkbox value="CN_CON">概念</el-checkbox>
          </el-checkbox-group>
        </el-form-item>

        <el-form-item label="代码" :required="recomputeForm.mode === 'full'">
          <el-input
            v-model="recomputeForm.stock_codes_text"
            type="textarea"
            :rows="2"
            :placeholder="recomputeForm.mode === 'full'
              ? '必填。个股代码或指数 ts_code，如 600519、000001.SH；最多 10 个'
              : '可选；个股代码 / 指数 ts_code / 板块 board_code；留空=该类型全量；多只用逗号或换行分隔'"
          />
        </el-form-item>
      </el-form>
      <p class="dialog-hint">
        <template v-if="recomputeForm.mode === 'full'">
          缺省以所填个股或指数在库内的全部日线为计算基础，从首根 K 线逐日补到最新交易日。每个交易日仍只用截至当日可见的最近 180 根，与每日采集口径一致。单次最多 10 个代码，不会扫描全市场。
        </template>
        <template v-else>
          个股全市场单日约 30～90 秒；指数/板块更快。重跑会幂等覆盖命中记录并清理未再命中的旧记录。
        </template>
      </p>
      <template #footer>
        <el-button @click="recomputeVisible = false">取消</el-button>
        <el-button type="primary" :loading="recomputing" @click="submitRecompute">开始重算</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElLoading, ElMessage, ElMessageBox } from 'element-plus'
import {
  smcEventsService,
  type SmcContextEventBrief,
  type SmcEventDateStat,
  type SmcEventItem,
  type SmcEventQueryParams,
  type SmcEventSummary,
  type SmcStockContextEntry,
  type SmcZonePreview,
} from '@/services/smcEvents.service'

const loading = ref(false)
const exporting = ref(false)
const recomputing = ref(false)
const loadingDetail = ref(false)

const dateMode = ref<'single' | 'range'>('single')
const dateRange = ref<[string, string] | null>(null)

function formatIsoDate(d: Date): string {
  const y = d.getFullYear()
  const m = String(d.getMonth() + 1).padStart(2, '0')
  const day = String(d.getDate()).padStart(2, '0')
  return `${y}-${m}-${day}`
}

/** 区间缺省：结束日沿用当前交易日，开始日为本地日历往前一年。 */
function defaultYearDateRange(endIso?: string | null): [string, string] {
  const raw = (endIso || '').slice(0, 10)
  const matched = /^(\d{4})-(\d{2})-(\d{2})$/.exec(raw)
  const end = matched
    ? new Date(Number(matched[1]), Number(matched[2]) - 1, Number(matched[3]))
    : new Date()
  const start = new Date(end.getFullYear() - 1, end.getMonth(), end.getDate())
  return [formatIsoDate(start), formatIsoDate(end)]
}

const filters = reactive({
  trade_date: '',
  code_or_name: '',
  event_type: '',
  direction: '',
  event_key: '',
  trend: '',
  price_adjust: '',
  exclude_st: false,
  trade_grade: false,
  include_bos_continuation: false,
  only_grade_s: false,
  sort_by: 'trade_date',
  sort_order: 'desc',
  market_type: 'CN',
  period: 'daily' as 'daily' | 'weekly' | 'monthly',
})

const periodLabel = computed(() =>
  filters.period === 'weekly' ? '周线' : filters.period === 'monthly' ? '月线' : '日线'
)
const singleDateModeLabel = computed(() =>
  filters.period === 'weekly' ? '单周' : filters.period === 'monthly' ? '单月' : '单日'
)
const singleDateFieldLabel = computed(() =>
  filters.period === 'weekly' ? '周五标签' : filters.period === 'monthly' ? '月末交易日' : '交易日'
)
const singleDatePlaceholder = computed(() =>
  filters.period === 'weekly'
    ? '默认最新已收盘周'
    : filters.period === 'monthly'
      ? '默认最新已收盘月'
      : '默认最新事件日'
)
const trendFilterLabel = computed(() => `${periodLabel.value}趋势`)

const codePlaceholder = computed(() => {
  if (filters.market_type === 'WATCHLIST') return '自选股内搜索代码/名称'
  if (filters.market_type === 'CN_IDX') return '如 000001.SH'
  if (filters.market_type === 'CN_IND' || filters.market_type === 'CN_CON') return '板块 board_code'
  if (filters.market_type === 'HK') return '港股代码'
  return '如 600519 或 茅台'
})

const page = ref(1)
const pageSize = ref(50)
const total = ref(0)
const items = ref<SmcEventItem[]>([])
const availableDates = ref<SmcEventDateStat[]>([])
const effectiveStart = ref<string | null>(null)
const effectiveEnd = ref<string | null>(null)

// 宽基 / 同花顺行业 / 概念旁路上下文（默认宽基+行业开，概念关，遵循 Q8/Q11）
const contextLookbackDays = ref<number>(5)
const contextIncludeConcepts = ref<boolean>(false)
const contextIndexEvents = ref<SmcContextEventBrief[]>([])
const contextByStock = ref<Record<string, SmcStockContextEntry>>({})

const showContextBar = computed(
  () => filters.market_type === 'CN' || filters.market_type === 'WATCHLIST'
)

function defaultContextLookback(period: string): number {
  if (period === 'weekly') return 2
  if (period === 'monthly') return 1
  return 5
}

const contextLookbackOptions = computed(() => {
  if (filters.period === 'weekly') {
    return [
      { label: '近4周', value: 4 },
      { label: '近2周', value: 2 },
      { label: '仅当周', value: 0 },
    ]
  }
  if (filters.period === 'monthly') {
    return [
      { label: '近3月', value: 3 },
      { label: '近1月', value: 1 },
      { label: '仅当月', value: 0 },
    ]
  }
  return [
    { label: '近5交易日', value: 5 },
    { label: '仅当日', value: 0 },
  ]
})

const contextWindowStripLabel = computed(() => {
  const n = contextLookbackDays.value
  if (filters.period === 'weekly') return n === 0 ? '当周' : `近${n}周`
  if (filters.period === 'monthly') return n === 0 ? '当月' : `近${n}月`
  return n === 0 ? '当日' : `近${n}交易日`
})

function formatContextAgo(daysAgo?: number, withSuffix = false): string {
  const n = Number(daysAgo || 0)
  const suffix = withSuffix ? '前' : ''
  if (filters.period === 'weekly') {
    return n === 0 ? '当周' : `${n}周${suffix}`
  }
  if (filters.period === 'monthly') {
    return n === 0 ? '当月' : `${n}月${suffix}`
  }
  return n === 0 ? '当日' : `${n}日${suffix}`
}

function getRowIndustries(code: string): SmcContextEventBrief[] {
  const entry = contextByStock.value[code]
  if (!entry) return []
  if (entry.industries && entry.industries.length) return entry.industries
  return entry.industry ? [entry.industry] : []
}

function getRowConcepts(code: string): SmcContextEventBrief[] {
  return contextByStock.value[code]?.concepts || []
}

async function loadContextForCurrentItems() {
  if (!showContextBar.value || !items.value.length) {
    contextIndexEvents.value = []
    contextByStock.value = {}
    return
  }
  const td =
    (dateMode.value === 'single' ? filters.trade_date : '') ||
    effectiveEnd.value ||
    items.value[0]?.trade_date ||
    ''
  if (!td) return
  const codes = Array.from(new Set(items.value.map((it) => it.code).filter(Boolean)))
  if (!codes.length) return
  try {
    const res = await smcEventsService.context({
      trade_date: td,
      stock_codes: codes,
      period: filters.period,
      include_index: true,
      include_industry: true,
      include_concepts: contextIncludeConcepts.value,
      lookback_days: contextLookbackDays.value,
    })
    contextIndexEvents.value = res?.data?.index_events || []
    contextByStock.value = res?.data?.by_stock || {}
  } catch (e) {
    console.warn('加载 SMC 宽基/板块旁路失败', e)
  }
}

const summary = reactive<SmcEventSummary>({
  total: 0,
  bullish: 0,
  bearish: 0,
  by_event_key: {
    choch_bullish: 0,
    choch_bearish: 0,
    bos_bullish: 0,
    bos_bearish: 0,
    structure_shift_unconfirmed: 0,
  },
})

const eventKeyCardsAll = [
  { key: 'choch_bullish', label: '看涨性质转换', sub: 'CHOCH ↑', tone: 'bull' },
  { key: 'bos_bullish', label: '看涨结构延续', sub: 'BOS ↑', tone: 'bull-soft' },
  { key: 'choch_bearish', label: '看跌性质转换', sub: 'CHOCH ↓', tone: 'bear' },
  { key: 'bos_bearish', label: '看跌结构延续', sub: 'BOS ↓', tone: 'bear-soft' },
  { key: 'structure_shift_unconfirmed', label: '结构位移未确认', sub: '中性破位', tone: 'neu' },
]
const eventKeyCards = computed(() =>
  filters.trade_grade
    ? eventKeyCardsAll.filter((c) => c.key !== 'structure_shift_unconfirmed')
    : eventKeyCardsAll
)

const drawerVisible = ref(false)
const detailItem = ref<SmcEventItem | null>(null)
const priceActionAnswers = computed(() => {
  const answers = detailItem.value?.detail?.price_action?.answers
  if (!answers) return []
  return ['imbalance_after_sweep', 'structure_shift', 'retest', 'next_liquidity']
    .map((key) => answers[key])
    .filter((row): row is { asked: string; text: string; value?: string } => !!row?.asked && !!row?.text)
})
const priceActionTradePlan = computed(
  () => detailItem.value?.detail?.price_action?.trade_plan ?? null
)

const recomputeVisible = ref(false)
const recomputeForm = reactive({
  mode: 'full' as 'full' | 'single' | 'range',
  trade_date: '',
  range: null as [string, string] | null,
  stock_codes_text: '',
  market_types: ['CN'] as string[],
})
const backfillKey = ref('')

const effectiveDateLabel = computed(() => {
  if (!effectiveStart.value && !effectiveEnd.value) return ''
  if (effectiveStart.value === effectiveEnd.value) return effectiveStart.value || ''
  return `${effectiveStart.value || ''} ~ ${effectiveEnd.value || ''}`
})

function buildQueryParams(includePaging = true): SmcEventQueryParams {
  const p: SmcEventQueryParams = {
    code_or_name: filters.code_or_name.trim() || undefined,
    event_type: filters.event_type || undefined,
    direction: filters.direction || undefined,
    event_key: filters.event_key || undefined,
    trend: filters.trend || undefined,
    price_adjust: filters.price_adjust || undefined,
    exclude_st:
      filters.market_type === 'CN' ||
      filters.market_type === 'HK' ||
      filters.market_type === 'WATCHLIST'
        ? filters.exclude_st
        : false,
    trade_grade: filters.trade_grade || undefined,
    include_bos_continuation:
      filters.trade_grade && !filters.only_grade_s && filters.include_bos_continuation
        ? true
        : undefined,
    only_grade_s: filters.trade_grade && filters.only_grade_s ? true : undefined,
    sort_by: filters.sort_by,
    sort_order: filters.sort_order,
    market_type: filters.market_type || 'CN',
    period: filters.period || 'daily',
  }
  if (dateMode.value === 'single') {
    if (filters.trade_date) p.trade_date = filters.trade_date
  } else if (dateRange.value && dateRange.value.length === 2) {
    p.start_date = dateRange.value[0]
    p.end_date = dateRange.value[1]
  }
  if (includePaging) {
    p.page = page.value
    p.page_size = pageSize.value
  }
  return p
}

async function loadDates() {
  try {
    const res = await smcEventsService.dates(
      filters.market_type || 'CN',
      filters.period || 'daily',
      60
    )
    availableDates.value = res?.data?.items || []
  } catch (e) {
    console.warn('加载 SMC 可用日期失败', e)
  }
}

async function onPeriodChange() {
  page.value = 1
  filters.trade_date = ''
  contextLookbackDays.value = defaultContextLookback(filters.period)
  await refreshAll()
}

async function onMarketTypeChange() {
  page.value = 1
  filters.trade_date = ''
  if (
    filters.market_type !== 'CN' &&
    filters.market_type !== 'HK' &&
    filters.market_type !== 'WATCHLIST'
  ) {
    filters.exclude_st = false
  }
  await refreshAll()
}

async function loadList() {
  loading.value = true
  try {
    const res = await smcEventsService.list(buildQueryParams(true))
    const d = res?.data
    items.value = d?.items || []
    total.value = d?.total || 0
    effectiveStart.value = d?.effective_start_date || null
    effectiveEnd.value = d?.effective_end_date || null
    if (dateMode.value === 'single' && !filters.trade_date && d?.effective_start_date) {
      filters.trade_date = d.effective_start_date
    }
    const s = d?.summary
    summary.total = s?.total || 0
    summary.bullish = s?.bullish || 0
    summary.bearish = s?.bearish || 0
    summary.by_event_key = {
      choch_bullish: s?.by_event_key?.choch_bullish || 0,
      choch_bearish: s?.by_event_key?.choch_bearish || 0,
      bos_bullish: s?.by_event_key?.bos_bullish || 0,
      bos_bearish: s?.by_event_key?.bos_bearish || 0,
      structure_shift_unconfirmed: s?.by_event_key?.structure_shift_unconfirmed || 0,
    }
    void loadContextForCurrentItems()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '查询 SMC 结构事件失败')
  } finally {
    loading.value = false
  }
}

function handleSearch() {
  page.value = 1
  loadList()
}

function onDateModeChange() {
  page.value = 1
  if (dateMode.value === 'range' && !dateRange.value) {
    const end =
      filters.trade_date ||
      effectiveEnd.value ||
      availableDates.value[0]?.trade_date ||
      ''
    dateRange.value = defaultYearDateRange(end)
  }
  loadList()
}

function handleReset() {
  dateMode.value = 'single'
  dateRange.value = null
  filters.trade_date = ''
  filters.code_or_name = ''
  filters.event_type = ''
  filters.direction = ''
  filters.event_key = ''
  filters.trend = ''
  filters.price_adjust = ''
  filters.exclude_st = false
  filters.trade_grade = false
  filters.include_bos_continuation = false
  filters.only_grade_s = false
  filters.sort_by = 'trade_date'
  filters.sort_order = 'desc'
  filters.market_type = 'CN'
  filters.period = 'daily'
  contextLookbackDays.value = defaultContextLookback('daily')
  contextIncludeConcepts.value = false
  page.value = 1
  refreshAll()
}

function onTradeGradeChange() {
  if (!filters.trade_grade) {
    filters.include_bos_continuation = false
    filters.only_grade_s = false
  }
  if (filters.trade_grade && filters.event_key === 'structure_shift_unconfirmed') {
    filters.event_key = ''
  }
  handleSearch()
}

function onOnlyGradeSChange() {
  if (filters.only_grade_s) {
    filters.include_bos_continuation = false
  }
  handleSearch()
}

function selectEventKey(key: string) {
  filters.event_key = key
  page.value = 1
  loadList()
}

function toggleEventKey(key: string) {
  filters.event_key = filters.event_key === key ? '' : key
  page.value = 1
  loadList()
}

async function openDetail(row: SmcEventItem) {
  drawerVisible.value = true
  detailItem.value = row
  loadingDetail.value = true
  try {
    const res = await smcEventsService.detail(row.id)
    if (res?.data) {
      // 详情接口不带交易级字段，保留列表行上的交易级标注
      detailItem.value = {
        ...res.data,
        trade_grade: row.trade_grade ?? res.data.trade_grade,
        trade_side: row.trade_side ?? res.data.trade_side,
        trade_side_label: row.trade_side_label ?? res.data.trade_side_label,
        trade_zone_kind: row.trade_zone_kind ?? res.data.trade_zone_kind,
        trade_zone_low: row.trade_zone_low ?? res.data.trade_zone_low,
        trade_zone_high: row.trade_zone_high ?? res.data.trade_zone_high,
        trade_zone_label: row.trade_zone_label ?? res.data.trade_zone_label,
        sweep_resonance: row.sweep_resonance ?? res.data.sweep_resonance,
        prior_sweep_date: row.prior_sweep_date ?? res.data.prior_sweep_date,
        prior_sweep_pool_kind: row.prior_sweep_pool_kind ?? res.data.prior_sweep_pool_kind,
        prior_sweep_pool_price: row.prior_sweep_pool_price ?? res.data.prior_sweep_pool_price,
        trade_hint: row.trade_hint ?? res.data.trade_hint,
      }
    }
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '加载明细失败')
  } finally {
    loadingDetail.value = false
  }
}

function parseCodeText(raw: string): string[] {
  return raw
    .replace(/，/g, ',')
    .split(/[\s,]+/)
    .map((s) => s.trim())
    .filter(Boolean)
}

function rowBackfillKey(row: SmcEventItem): string {
  return `${row.market_type || filters.market_type || 'CN'}|${row.code}`
}

function openRecomputeDialog() {
  recomputeForm.mode = 'full'
  recomputeForm.trade_date = filters.trade_date || ''
  recomputeForm.range = null
  recomputeForm.stock_codes_text = filters.code_or_name.trim()
  recomputeForm.market_types = [
    filters.market_type && filters.market_type !== 'WATCHLIST' ? filters.market_type : 'CN',
  ]
  recomputeVisible.value = true
}

function formatRecomputeSuccess(d: Record<string, any>): string {
  const span =
    d.history_start && d.history_end ? `${d.history_start} ~ ${d.history_end}，` : ''
  const skipped = Array.isArray(d.skipped_markets) && d.skipped_markets.length
    ? `；部分类型跳过：${d.skipped_markets.join('；')}`
    : ''
  const sweeps =
    d.sweep_hit_count != null
      ? `，扫单 ${d.sweep_hit_count}（写入 ${d.sweep_saved ?? 0}）`
      : ''
  return `补算完成：${span}扫描 ${d.screened ?? 0}，命中 ${d.hit_count ?? 0}，写入 ${d.saved ?? 0}${sweeps}${skipped}`
}

async function runRecompute(payload: Record<string, any>, loadingText: string) {
  recomputing.value = true
  const loadingIns = ElLoading.service({
    lock: true,
    text: loadingText,
    background: 'rgba(0, 0, 0, 0.2)',
  })
  ElMessage.info('已提交补算请求，正在执行，请稍候...')
  try {
    const res = await smcEventsService.recompute(payload)
    const d = res?.data || {}
    ElMessage.success(formatRecomputeSuccess(d))
    recomputeVisible.value = false
    if (payload.full_history && d.history_start && d.history_end && (payload.stock_codes || []).length === 1) {
      dateMode.value = 'range'
      dateRange.value = [d.history_start, d.history_end]
      filters.code_or_name = payload.stock_codes[0]
      filters.trade_date = ''
    } else if (!payload.full_history && !payload.start_date && d.trade_date) {
      dateMode.value = 'single'
      filters.trade_date = d.trade_date
    }
    const types: string[] = payload.market_types || []
    if (types.length === 1) {
      filters.market_type = types[0]
    }
    await refreshAll()
    return d
  } catch (e: any) {
    const detail = e?.response?.data?.detail
    const msg = typeof detail === 'string' ? detail : e?.message || '补算失败'
    if (String(msg).toLowerCase().includes('timeout') || e?.response?.status === 504) {
      ElMessage.error('补算超时（网关或请求超时）。请减少代码数量，或改用指定区间分批补算。')
    } else {
      ElMessage.error(msg)
    }
    return null
  } finally {
    loadingIns.close()
    recomputing.value = false
    backfillKey.value = ''
  }
}

async function submitRecompute() {
  const codes = parseCodeText(recomputeForm.stock_codes_text)

  if (!recomputeForm.market_types.length) {
    ElMessage.warning('请至少选择一种标的类型')
    return
  }

  const period = filters.period || 'daily'
  const payload: Record<string, any> = {
    market_types: [...recomputeForm.market_types],
    period,
  }
  if (codes.length) payload.stock_codes = codes

  let loadingText =
    period === 'weekly'
      ? 'SMC 周线手动重算执行中，请稍候...'
      : period === 'monthly'
        ? 'SMC 月线手动重算执行中，请稍候...'
        : 'SMC 手动重算执行中（全市场可能需要 30~90 秒）...'
  if (recomputeForm.mode === 'full') {
    if (!codes.length) {
      ElMessage.warning('全部历史补算需要填写个股或指数代码')
      return
    }
    if (codes.length > 10) {
      ElMessage.warning('全部历史补算单次最多 10 个代码')
      return
    }
    payload.full_history = true
    loadingText =
      period === 'weekly'
        ? '正在按全部历史已收盘周补算，请稍候...'
        : period === 'monthly'
          ? '正在按全部历史已收盘月补算，请稍候...'
          : '正在按全部历史日线补算，请稍候...'
  } else if (recomputeForm.mode === 'single') {
    if (recomputeForm.trade_date) payload.trade_date = recomputeForm.trade_date
  } else {
    if (!recomputeForm.range || recomputeForm.range.length !== 2) {
      ElMessage.warning('请选择补算日期区间')
      return
    }
    payload.start_date = recomputeForm.range[0]
    payload.end_date = recomputeForm.range[1]
    loadingText = 'SMC 区间补算执行中，请稍候...'
  }

  await runRecompute(payload, loadingText)
}

async function backfillRow(row: SmcEventItem) {
  if (recomputing.value) return
  const mkt = row.market_type || filters.market_type || 'CN'
  const period = (row.period as 'daily' | 'weekly' | 'monthly') || filters.period || 'daily'
  const label = `${row.code}${row.name ? ' ' + row.name : ''}`
  const periodZh = period === 'weekly' ? '周线' : period === 'monthly' ? '月线' : '日线'
  const basisHint =
    period === 'weekly'
      ? '全部历史日线聚合成已收盘周，按周五标签逐周补算'
      : period === 'monthly'
        ? '全部历史日线聚合成已收盘月，按月末交易日逐月补算'
        : '全部历史日线为计算基础，从首根 K 线逐日补算到最新交易日'
  try {
    await ElMessageBox.confirm(
      `将以 ${label} 的${basisHint}，并覆盖该标的已入库的 ${periodZh} SMC 事件。`,
      '补算确认',
      { type: 'warning', confirmButtonText: '开始补算', cancelButtonText: '取消' }
    )
  } catch {
    return
  }
  backfillKey.value = rowBackfillKey(row)
  await runRecompute(
    {
      full_history: true,
      market_types: [mkt],
      stock_codes: [row.code],
      period,
    },
    `正在补算 ${label} 的全部历史，请稍候...`
  )
}

async function handleExportCsv() {
  exporting.value = true
  try {
    await smcEventsService.exportCsv(buildQueryParams(false))
    ElMessage.success('CSV 导出成功')
  } catch (e: any) {
    ElMessage.error(e?.message || '导出失败')
  } finally {
    exporting.value = false
  }
}

async function refreshAll() {
  await Promise.all([loadDates(), loadList()])
}

function fmtNum(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return '--'
  return Number(v).toFixed(2)
}

function dirZh(dir: string | null | undefined): string {
  if (dir === 'bullish') return '看涨'
  if (dir === 'bearish') return '看跌'
  return dir || '--'
}

const MAX_INLINE_ZONES = 3

function getZonePreview(row: SmcEventItem, kind: 'ob' | 'fvg'): SmcZonePreview[] {
  const list = kind === 'ob' ? row.active_obs : row.open_fvgs
  if (Array.isArray(list) && list.length > 0) {
    return list.slice(0, MAX_INLINE_ZONES)
  }
  const low = kind === 'ob' ? row.nearest_ob_low : row.nearest_fvg_low
  const high = kind === 'ob' ? row.nearest_ob_high : row.nearest_fvg_high
  const direction = kind === 'ob' ? row.nearest_ob_direction : row.nearest_fvg_direction
  if (low != null && high != null) {
    return [{ direction, low, high }]
  }
  return []
}

function zoneDirClass(dir: string | null | undefined): string {
  if (dir === 'bullish') return 'zone-dir--bull'
  if (dir === 'bearish') return 'zone-dir--bear'
  return 'muted'
}

function eventTagType(row: SmcEventItem): 'danger' | 'success' | 'warning' | 'info' {
  if (row.event_key === 'structure_shift_unconfirmed') return 'warning'
  return row.direction === 'bullish' ? 'danger' : 'success'
}

function tradeGradeTagType(grade: string | null | undefined): 'danger' | 'warning' | 'info' | 'success' {
  const g = String(grade || '').toUpperCase()
  if (g === 'S' || g === 'A') return 'danger'
  if (g === 'B') return 'warning'
  if (g === 'C') return 'info'
  return 'success'
}

function trendTagType(trend: string | null | undefined): 'danger' | 'success' | 'warning' | 'info' {
  if (trend === 'uptrend') return 'danger'
  if (trend === 'downtrend') return 'success'
  if (trend === 'transition') return 'warning'
  return 'info'
}

function excessClass(pct: number | null | undefined): string {
  if (pct == null) return 'muted small-txt'
  return pct >= 0 ? 'num-up small-txt' : 'num-down small-txt'
}

onMounted(() => {
  refreshAll()
})
</script>

<style scoped>
.smc-events-page {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.page-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.page-title {
  margin: 0;
  font-size: 18px;
  font-weight: 600;
}
.page-sub {
  margin: 4px 0 0;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.head-actions {
  display: flex;
  gap: 8px;
}
.filter-form {
  display: flex;
  flex-wrap: wrap;
  row-gap: 4px;
}
.summary-strip {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 10px;
}
.stat-pill {
  border: 1px solid var(--el-border-color-light);
  border-radius: 8px;
  padding: 10px 12px;
  background: var(--el-bg-color);
  cursor: pointer;
  transition: all 0.15s ease;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.stat-pill:hover {
  border-color: var(--el-color-primary);
}
.stat-pill.active {
  border-color: var(--el-color-primary);
  box-shadow: 0 0 0 2px var(--el-color-primary-light-8);
}
.stat-label {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.stat-date {
  font-size: 11px;
}
.stat-val {
  font-size: 20px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}
.stat-sub {
  font-size: 11px;
  color: var(--el-text-color-placeholder);
}
.stat-pill--bull .stat-val {
  color: #dc2626;
}
.stat-pill--bull-soft .stat-val {
  color: #ea580c;
}
.stat-pill--bear .stat-val {
  color: #16a34a;
}
.stat-pill--bear-soft .stat-val {
  color: #0d9488;
}
.stat-pill--neu .stat-val {
  color: #d97706;
}
.stock-cell {
  display: flex;
  flex-direction: column;
  line-height: 1.3;
}
.stock-name {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.event-cell,
.trend-cell {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 3px;
}
.event-zh {
  font-size: 12px;
  color: var(--el-text-color-regular);
}
.zone-cell {
  display: flex;
  align-items: flex-start;
  gap: 8px;
}
.zone-meta {
  width: 42px;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
}
.zone-count-tag {
  width: 100%;
  justify-content: center;
}
.zone-list {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 6px;
}
.zone-chip {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 1px 6px;
  border-radius: 4px;
  background: var(--el-fill-color-light);
  white-space: nowrap;
  line-height: 1.4;
}
.zone-dir--bull {
  color: #dc2626;
  font-weight: 500;
}
.zone-dir--bear {
  color: #16a34a;
  font-weight: 500;
}
.zone-more {
  font-size: 11px;
  white-space: nowrap;
}
.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-variant-numeric: tabular-nums;
}
.small-txt {
  font-size: 12px;
}
.muted {
  color: var(--el-text-color-secondary);
  font-size: 12px;
}
.ml-1 {
  margin-left: 4px;
}
.mb-3 {
  margin-bottom: 12px;
}
.num-up {
  color: #dc2626;
  font-weight: 600;
}
.num-down {
  color: #16a34a;
  font-weight: 600;
}
.pager-bar {
  display: flex;
  justify-content: flex-end;
  margin-top: 12px;
}
.sec-title {
  margin: 12px 0 8px;
  font-size: 13px;
  font-weight: 600;
}
.dialog-hint {
  margin: 0;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.context-index-strip {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
  padding: 6px 10px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 6px;
  background: var(--el-fill-color-blank);
}
.context-strip-title {
  font-weight: 500;
}
.context-col {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.context-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
}
.context-chip--concept {
  opacity: 0.88;
}
</style>
