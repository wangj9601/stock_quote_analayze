<template>
  <div class="sbbr-management">
    <div class="page-header">
      <h1 class="page-title">做小做底（SBBR）管理</h1>
      <p class="page-subtitle">参数版本 · 选股信号 · 历史回测 · 手动预计算</p>
    </div>

    <el-tabs v-model="activeTab">
      <el-tab-pane label="策略配置" name="config">
        <div class="toolbar">
          <el-button type="primary" @click="loadConfigs">刷新</el-button>
          <el-button @click="showCreate = true">新建版本</el-button>
          <el-button type="warning" :loading="precomputing" @click="openPrecompute">手动预计算</el-button>
        </div>
        <el-table :data="configs" stripe v-loading="loadingConfigs">
          <el-table-column prop="id" label="ID" width="70" />
          <el-table-column prop="name" label="名称" width="160" />
          <el-table-column prop="description" label="说明" />
          <el-table-column label="默认" width="80">
            <template #default="{ row }">
              <el-tag v-if="row.is_default" type="success">是</el-tag>
              <el-button v-else link type="primary" @click="onSetDefault(row.id)">设为默认</el-button>
            </template>
          </el-table-column>
          <el-table-column label="启用" width="80">
            <template #default="{ row }">
              <el-tag :type="row.is_active ? 'success' : 'info'">{{ row.is_active ? '是' : '否' }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="120">
            <template #default="{ row }">
              <el-button link type="primary" @click="openEdit(row)">编辑 JSON</el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>

      <el-tab-pane label="选股信号" name="signals" lazy>
        <SbbrScreeningPanel />
      </el-tab-pane>

      <el-tab-pane label="回测任务" name="backtest">
        <el-card shadow="never" class="history-card">
          <template #header>
            <div class="card-header">
              <span>历史回测</span>
              <div class="toolbar inline">
                <el-button type="primary" @click="() => loadBacktests()">刷新</el-button>
                <el-button type="success" @click="openBtDialog">创建历史回测</el-button>
              </div>
            </div>
          </template>
          <el-table :data="backtests" stripe v-loading="loadingBt">
            <el-table-column prop="task_id" label="任务ID" min-width="200" show-overflow-tooltip />
            <el-table-column prop="name" label="名称" width="140" show-overflow-tooltip />
            <el-table-column label="数据范围" min-width="140">
              <template #default="{ row }">
                {{ formatScope(row) }}
              </template>
            </el-table-column>
            <el-table-column prop="backtest_type" label="类型" width="130" />
            <el-table-column label="入场次数" width="90" align="right">
              <template #default="{ row }">
                {{ formatNum(row.summary?.entry_count) }}
              </template>
            </el-table-column>
            <el-table-column label="命中次数" width="90" align="right">
              <template #default="{ row }">
                <template v-if="row.backtest_type === 'trade_simulation'">
                  {{ formatNum(row.summary?.total_trades) }}
                  <span class="sub-hint">交易</span>
                </template>
                <template v-else>
                  {{ formatNum(row.summary?.hit_count) }}
                </template>
              </template>
            </el-table-column>
            <el-table-column label="命中率" width="90" align="right">
              <template #default="{ row }">
                <template v-if="row.backtest_type === 'trade_simulation'">
                  {{ formatPct(row.summary?.win_rate) }}
                  <span class="sub-hint">胜率</span>
                </template>
                <template v-else>
                  {{ formatPct(row.summary?.hit_rate) }}
                </template>
              </template>
            </el-table-column>
            <el-table-column prop="status" label="状态" width="100" />
            <el-table-column prop="progress" label="进度" width="70" />
            <el-table-column prop="created_at" label="创建时间" width="170" />
            <el-table-column label="操作" width="160" fixed="right">
              <template #default="{ row }">
                <el-button
                  link
                  type="primary"
                  :disabled="row.status !== 'completed'"
                  @click="viewStocks(row.task_id)"
                >
                  股票
                </el-button>
                <el-button link type="primary" @click="viewBt(row.task_id)">报告与建议</el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-card>
      </el-tab-pane>
    </el-tabs>

    <el-dialog v-model="showCreate" title="新建配置版本" width="640px">
      <el-form label-width="100px">
        <el-form-item label="名称"><el-input v-model="createForm.name" /></el-form-item>
        <el-form-item label="说明"><el-input v-model="createForm.description" /></el-form-item>
        <el-form-item label="设为默认"><el-switch v-model="createForm.set_default" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="showCreate = false">取消</el-button>
        <el-button type="primary" @click="onCreate">创建</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="showEdit" title="编辑 config_params" width="720px">
      <el-input v-model="editJson" type="textarea" :rows="18" />
      <template #footer>
        <el-button @click="showEdit = false">取消</el-button>
        <el-button type="primary" @click="onSaveEdit">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="showBt" title="创建历史回测" width="640px">
      <el-form label-width="120px">
        <el-form-item label="任务名"><el-input v-model="btForm.task_name" /></el-form-item>
        <el-form-item label="开始日"><el-input v-model="btForm.start_date" placeholder="YYYY-MM-DD" /></el-form-item>
        <el-form-item label="结束日"><el-input v-model="btForm.end_date" placeholder="YYYY-MM-DD" /></el-form-item>
        <el-form-item label="类型">
          <el-select v-model="btForm.backtest_type" style="width: 100%">
            <el-option label="命中率 signal_hit_rate" value="signal_hit_rate" />
            <el-option label="交易模拟 trade_simulation" value="trade_simulation" />
          </el-select>
        </el-form-item>
        <el-form-item label="数据范围" required>
          <el-select v-model="btForm.stock_pool_mode" style="width: 100%" @change="onPoolModeChange">
            <el-option label="全市场（做小宇宙）" value="market" />
            <el-option label="行业板块" value="industry_board" />
            <el-option label="概念板块" value="concept_board" />
            <el-option label="个股" value="stocks" />
          </el-select>
        </el-form-item>
        <el-form-item v-if="btForm.stock_pool_mode === 'industry_board'" label="行业板块" required>
          <BoardPickerDialog v-model="selectedIndustryBoardCodes" board-type="industry" />
        </el-form-item>
        <el-form-item v-if="btForm.stock_pool_mode === 'concept_board'" label="概念板块" required>
          <BoardPickerDialog v-model="selectedConceptBoardCodes" board-type="concept" />
        </el-form-item>
        <el-form-item v-if="btForm.stock_pool_mode === 'stocks'" label="个股代码" required>
          <el-input
            v-model="stockCodesText"
            type="textarea"
            :rows="3"
            placeholder="多个代码用逗号、空格或换行分隔，如 600519,000001"
          />
        </el-form-item>
        <el-form-item v-if="btForm.stock_pool_mode === 'market'" label="宇宙上限">
          <el-input-number v-model="btForm.universe_limit" :min="10" :max="500" />
          <span class="form-hint">按做小宇宙筛选后取前 N 只</span>
        </el-form-item>
        <el-form-item label="目标涨幅"><el-input-number v-model="btForm.target_pct" :min="0.1" :max="2" :step="0.1" /></el-form-item>
        <el-form-item label="持有天数"><el-input-number v-model="btForm.horizon_days" :min="5" :max="120" /></el-form-item>
        <el-form-item label="采样步长"><el-input-number v-model="btForm.date_step" :min="1" :max="20" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="showBt = false">取消</el-button>
        <el-button type="primary" @click="onCreateBt">提交</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="showDetail" title="SBBR 历史回测报告与优化建议" width="920px" destroy-on-close>
      <div v-if="detailTask" class="report-container">
        <el-alert
          v-if="detailTask.summary?.report_conclusion"
          type="info"
          :closable="false"
          show-icon
          class="report-alert"
          :title="detailTask.summary.report_conclusion"
        />

        <el-descriptions :column="3" border size="small" class="report-desc">
          <el-descriptions-item label="任务名称">{{ detailTask.name || detailTask.task_id }}</el-descriptions-item>
          <el-descriptions-item label="回测类型">
            {{ detailTask.backtest_type === 'trade_simulation' ? '交易模拟' : '信号命中率' }}
          </el-descriptions-item>
          <el-descriptions-item label="状态">
            <el-tag :type="detailTask.status === 'completed' ? 'success' : 'warning'" size="small">
              {{ detailTask.status }}
            </el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="回测区间">
            {{ detailTask.config?.start_date || '-' }} ~ {{ detailTask.config?.end_date || '-' }}
          </el-descriptions-item>
          <el-descriptions-item label="数据范围">{{ formatScope(detailTask) }}</el-descriptions-item>
          <el-descriptions-item label="目标/观察期">
            {{ formatPct(detailTask.config?.target_pct ?? detailTask.summary?.target_pct) }} /
            {{ detailTask.config?.horizon_days ?? detailTask.summary?.horizon_days ?? '-' }}日
          </el-descriptions-item>
          <el-descriptions-item label="入场信号数">{{ formatNum(detailTask.summary?.entry_count) }}</el-descriptions-item>
          <el-descriptions-item :label="detailTask.backtest_type === 'trade_simulation' ? '实际成交笔数' : '有效评估样本'">
            {{
              formatNum(
                detailTask.backtest_type === 'trade_simulation'
                  ? detailTask.summary?.total_trades
                  : detailTask.summary?.total_samples
              )
            }}
          </el-descriptions-item>
          <el-descriptions-item :label="detailTask.backtest_type === 'trade_simulation' ? '交易胜率' : '信号命中率'">
            {{
              formatPct(
                detailTask.backtest_type === 'trade_simulation'
                  ? detailTask.summary?.win_rate
                  : detailTask.summary?.hit_rate
              )
            }}
          </el-descriptions-item>
          <el-descriptions-item v-if="detailTask.backtest_type === 'trade_simulation'" label="组合累计净收益">
            <span :class="pnlClass(detailTask.summary?.total_return)">
              {{ formatSignedPct(detailTask.summary?.total_return) }}
            </span>
          </el-descriptions-item>
          <el-descriptions-item v-if="detailTask.backtest_type === 'trade_simulation'" label="组合最大回撤">
            {{ formatPct(detailTask.summary?.max_drawdown) }}
          </el-descriptions-item>
          <el-descriptions-item label="单笔均净收益">
            <span :class="pnlClass(detailTask.summary?.report_metrics?.avg_pnl_pct ?? detailTask.summary?.avg_pnl_pct)">
              {{ formatSignedPct(detailTask.summary?.report_metrics?.avg_pnl_pct ?? detailTask.summary?.avg_pnl_pct) }}
            </span>
          </el-descriptions-item>
          <el-descriptions-item label="平均盈利 / 亏损">
            {{ formatSignedPct(detailTask.summary?.report_metrics?.avg_win_pct) }} /
            {{ formatSignedPct(detailTask.summary?.report_metrics?.avg_loss_pct) }}
          </el-descriptions-item>
          <el-descriptions-item label="盈亏比 / 获利因子">
            {{ detailTask.summary?.report_metrics?.payoff_ratio ?? '-' }} /
            {{ detailTask.summary?.report_metrics?.profit_factor ?? '-' }}
          </el-descriptions-item>
          <el-descriptions-item v-if="detailTask.backtest_type === 'trade_simulation'" label="槽位跳过笔数">
            {{ formatNum(detailTask.summary?.book_trades_skipped) }}
          </el-descriptions-item>
        </el-descriptions>

        <div v-if="exitReasonItems.length" class="report-section">
          <h4 class="detail-title">离场原因归因</h4>
          <div class="reason-tags">
            <el-tag v-for="item in exitReasonItems" :key="item.key" size="small" effect="plain">
              {{ item.label }}：{{ item.count }} 笔
            </el-tag>
          </div>
        </div>

        <div class="report-section">
          <h4 class="detail-title">策略优化建议（基于本次回测诊断）</h4>
          <div v-if="detailSuggestions.length" class="suggestion-list">
            <div v-for="(sug, idx) in detailSuggestions" :key="idx" class="suggestion-card">
              <div class="suggestion-head">
                <el-tag :type="priorityTagType(sug.priority)" size="small">{{ sug.priority || 'P1' }}</el-tag>
                <el-tag type="info" size="small" effect="plain">{{ sug.category || '策略诊断' }}</el-tag>
                <span class="suggestion-title">{{ sug.title }}</span>
              </div>
              <p class="suggestion-finding"><strong>数据发现：</strong>{{ sug.finding }}</p>
              <p class="suggestion-action"><strong>优化建议：</strong>{{ sug.action }}</p>
            </div>
          </div>
          <el-empty v-else description="该历史任务尚未生成结构化优化建议，请重新运行回测生成" :image-size="60" />
        </div>

        <div v-if="detailPreviewRows.length" class="report-section">
          <h4 class="detail-title">交易/样本明细预览（最多 50 笔）</h4>
          <el-table :data="detailPreviewRows" size="small" stripe max-height="260">
            <el-table-column prop="code" label="代码" width="85" />
            <el-table-column prop="name" label="名称" min-width="95" show-overflow-tooltip />
            <el-table-column label="信号日" width="100">
              <template #default="{ row }">{{ row.signal_date || row.date || '-' }}</template>
            </el-table-column>
            <el-table-column label="筑底模式" width="120" show-overflow-tooltip>
              <template #default="{ row }">{{ formatBottomMode(row.bottom_mode) }}</template>
            </el-table-column>
            <el-table-column label="评分" width="65" align="right">
              <template #default="{ row }">{{ row.sbbr_score ?? '-' }}</template>
            </el-table-column>
            <el-table-column label="入场/离场" width="120" align="right">
              <template #default="{ row }">
                {{ formatPrice(row.entry) }} → {{ formatPrice(row.exit) }}
              </template>
            </el-table-column>
            <el-table-column label="净盈亏" width="85" align="right">
              <template #default="{ row }">
                <span :class="pnlClass(row.pnl_pct)">{{ formatSignedPct(row.pnl_pct) }}</span>
              </template>
            </el-table-column>
            <el-table-column label="离场原因" min-width="110" show-overflow-tooltip>
              <template #default="{ row }">{{ formatExitReason(row.exit_reason) }}</template>
            </el-table-column>
          </el-table>
        </div>

        <el-collapse class="detail-raw">
          <el-collapse-item title="查看原始回测 JSON" name="raw">
            <pre class="json-pre">{{ detailText }}</pre>
          </el-collapse-item>
        </el-collapse>
      </div>
      <template #footer>
        <el-button type="primary" @click="showDetail = false">关闭</el-button>
      </template>
    </el-dialog>

    <el-dialog
      v-model="showStocks"
      :title="stocksDialogTitle"
      width="820px"
      destroy-on-close
    >
      <div class="detail-panels">
        <div class="detail-meta">
          <span>入场 {{ stockEntryRows.length }} 只</span>
          <span>命中 {{ stockHitRows.length }} 只</span>
        </div>
        <h4 class="detail-title">入场股票</h4>
        <el-table :data="stockEntryRows" size="small" stripe max-height="320" empty-text="无入场记录">
          <el-table-column prop="code" label="代码" width="100" />
          <el-table-column prop="name" label="名称" min-width="120" show-overflow-tooltip />
          <el-table-column prop="date" label="信号日" width="120" />
          <el-table-column label="结果" width="100">
            <template #default="{ row }">
              <el-tag :type="row.ok ? 'success' : 'info'" size="small">{{ row.ok ? '命中' : '未命中' }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="备注" min-width="180" show-overflow-tooltip>
            <template #default="{ row }">
              <span v-if="row.hit_target != null">
                目标{{ row.hit_target ? '触达' : '未触达' }}
                <template v-if="row.defense_breached"> / 防守破位</template>
              </span>
              <span v-else-if="row.exit_reason">离场：{{ row.exit_reason }}</span>
              <span v-else>-</span>
            </template>
          </el-table-column>
        </el-table>
        <h4 class="detail-title">命中股票</h4>
        <el-table :data="stockHitRows" size="small" stripe max-height="240" empty-text="无命中记录">
          <el-table-column prop="code" label="代码" width="100" />
          <el-table-column prop="name" label="名称" min-width="120" show-overflow-tooltip />
          <el-table-column prop="date" label="信号日" width="120" />
        </el-table>
      </div>
      <template #footer>
        <el-button type="primary" @click="showStocks = false">关闭</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="showPrecompute" title="SBBR 信号预计算" width="440px">
      <el-form label-width="100px">
        <el-form-item label="基准日">
          <el-date-picker
            v-model="precomputeForm.trade_date"
            type="date"
            value-format="YYYY-MM-DD"
            placeholder="留空=最新交易日"
            style="width: 100%"
          />
        </el-form-item>
        <el-form-item label="配置 ID">
          <el-input-number v-model="precomputeForm.config_id" :min="1" controls-position="right" />
          <span class="precompute-hint">可选；不填用默认配置</span>
        </el-form-item>
        <p class="precompute-hint">
          按指定交易日（含当日及之前行情）全市场筛选并写入 sbbr_signal_trace；非交易日会自动对齐到 ≤该日 的最近有行情日。
        </p>
      </el-form>
      <template #footer>
        <el-button @click="showPrecompute = false">取消</el-button>
        <el-button type="primary" :loading="precomputing" @click="onPrecompute">开始预计算</el-button>
      </template>
    </el-dialog>

    <el-dialog
      v-model="showPrecomputeResult"
      title="预计算结果"
      width="860px"
      destroy-on-close
    >
      <div v-if="precomputeResult" class="detail-panels">
        <div class="detail-meta">
          <span>基准日：{{ precomputeResult.trade_date || '-' }}</span>
          <span>配置：{{ precomputeResult.config_name || precomputeResult.config_id || '-' }}</span>
          <span>筑底 {{ precomputeResult.bottom_count ?? precomputeResult.screened ?? 0 }}</span>
          <span>入场 {{ precomputeResult.entry_count ?? 0 }}</span>
          <span>入库 {{ precomputeResult.saved ?? '-' }}</span>
        </div>
        <el-alert
          v-if="precomputeResult.ok === false"
          type="error"
          :title="precomputeResult.error || '预计算失败'"
          show-icon
          :closable="false"
        />
        <template v-else>
          <h4 class="detail-title">入场信号（{{ (precomputeResult.entry_stocks || []).length }}）</h4>
          <el-table
            :data="precomputeResult.entry_stocks || []"
            size="small"
            stripe
            max-height="240"
            empty-text="当日无入场信号"
          >
            <el-table-column prop="code" label="代码" width="100" />
            <el-table-column prop="name" label="名称" min-width="120" show-overflow-tooltip />
            <el-table-column prop="close" label="收盘" width="90" align="right" />
            <el-table-column prop="bottom_mode" label="筑底模式" width="140" show-overflow-tooltip />
            <el-table-column prop="volume_ratio" label="量比" width="90" align="right" />
          </el-table>
          <h4 class="detail-title">筑底池（{{ (precomputeResult.bottom_stocks || []).length }}，最多 100）</h4>
          <el-table
            :data="precomputeResult.bottom_stocks || []"
            size="small"
            stripe
            max-height="320"
            empty-text="无筑底结果"
          >
            <el-table-column prop="code" label="代码" width="100" />
            <el-table-column prop="name" label="名称" min-width="120" show-overflow-tooltip />
            <el-table-column prop="close" label="收盘" width="90" align="right" />
            <el-table-column prop="bottom_mode" label="筑底模式" width="140" show-overflow-tooltip />
            <el-table-column label="入场" width="90">
              <template #default="{ row }">
                <el-tag :type="row.entry_signal ? 'success' : 'info'" size="small">
                  {{ row.entry_signal ? '是' : '否' }}
                </el-tag>
              </template>
            </el-table-column>
          </el-table>
        </template>
      </div>
      <template #footer>
        <el-button type="primary" @click="showPrecomputeResult = false">关闭</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { confirmStrategyJob } from '@/utils/confirmDanger'
import BoardPickerDialog from '@/components/common/BoardPickerDialog.vue'
import SbbrScreeningPanel from '@/components/sbbr/SbbrScreeningPanel.vue'
import sbbrApi, { type SbbrBacktestCreateBody, type SbbrStockPoolMode } from '@/services/sbbrApi'

const MODE_LABELS: Record<string, string> = {
  market: '全市场',
  industry_board: '行业',
  concept_board: '概念',
  stocks: '个股',
}

const activeTab = ref('config')
const configs = ref<any[]>([])
const backtests = ref<any[]>([])
const loadingConfigs = ref(false)
const loadingBt = ref(false)
const precomputing = ref(false)
const showCreate = ref(false)
const showEdit = ref(false)
const showBt = ref(false)
const showDetail = ref(false)
const showStocks = ref(false)
const showPrecompute = ref(false)
const showPrecomputeResult = ref(false)
const precomputeResult = ref<any | null>(null)
const editId = ref<number | null>(null)
const editJson = ref('')
const detailTask = ref<any | null>(null)
const detailText = ref('')
const stocksDialogTitle = ref('入场/命中股票')

const EXIT_REASON_LABELS: Record<string, string> = {
  target: '触达目标止盈',
  defense: '防守止损',
  defense_initial: '初始防守止损',
  defense_breakeven: '保本止损',
  defense_trailing: '移动回撤止盈',
  three_factors: '三要素退出',
  horizon: '持有到期平仓',
}

const detailSuggestions = computed(() => {
  const list = detailTask.value?.summary?.optimization_suggestions
  return Array.isArray(list) ? list : []
})

const detailPreviewRows = computed(() => {
  const list = detailTask.value?.summary?.details_preview
  return Array.isArray(list) ? list : []
})

const exitReasonItems = computed(() => {
  const map = detailTask.value?.summary?.by_exit_reason
  if (!map || typeof map !== 'object') return []
  return Object.entries(map).map(([k, v]) => ({
    key: k,
    label: EXIT_REASON_LABELS[k] || k,
    count: Number(v || 0),
  }))
})

function formatSignedPct(v: unknown): string {
  if (v === null || v === undefined || v === '') return '-'
  const n = Number(v)
  if (!Number.isFinite(n)) return '-'
  const s = (n * 100).toFixed(2)
  return n > 0 ? `+${s}%` : `${s}%`
}

function formatPrice(v: unknown): string {
  if (v === null || v === undefined || v === '') return '-'
  const n = Number(v)
  return Number.isFinite(n) ? n.toFixed(2) : '-'
}

function pnlClass(v: unknown): string {
  const n = Number(v)
  if (!Number.isFinite(n) || n === 0) return ''
  return n > 0 ? 'pnl-up' : 'pnl-down'
}

function priorityTagType(p: unknown): 'danger' | 'warning' | 'success' | 'info' {
  const s = String(p || '').toUpperCase()
  if (s === 'P0') return 'danger'
  if (s === 'P1') return 'warning'
  if (s === 'P2') return 'success'
  return 'info'
}

function formatBottomMode(m: unknown): string {
  if (m === 'range_accumulation') return '横盘收集'
  if (m === 'panic_accumulation') return '打压恐慌'
  return m ? String(m) : '-'
}

function formatExitReason(r: unknown): string {
  if (!r) return '-'
  const k = String(r)
  return EXIT_REASON_LABELS[k] || k
}
const stockEntryRows = ref<any[]>([])
const stockHitRows = ref<any[]>([])
const selectedIndustryBoardCodes = ref<string[]>([])
const selectedConceptBoardCodes = ref<string[]>([])
const stockCodesText = ref('')

const createForm = reactive({ name: '', description: '', set_default: false })
const precomputeForm = reactive<{ trade_date: string; config_id: number | undefined }>({
  trade_date: '',
  config_id: undefined,
})
const btForm = reactive({
  task_name: 'sbbr-bt',
  start_date: '',
  end_date: '',
  backtest_type: 'signal_hit_rate',
  target_pct: 0.5,
  horizon_days: 60,
  universe_limit: 50,
  date_step: 5,
  stock_pool_mode: 'market' as SbbrStockPoolMode,
})

function parseStockCodes(text: string): string[] {
  return text
    .split(/[\s,;，；\n\r]+/)
    .map((s) => s.trim())
    .filter(Boolean)
}

function formatNum(v: unknown): string {
  if (v === null || v === undefined || v === '') return '-'
  const n = Number(v)
  return Number.isFinite(n) ? String(n) : '-'
}

function formatPct(v: unknown): string {
  if (v === null || v === undefined || v === '') return '-'
  const n = Number(v)
  if (!Number.isFinite(n)) return '-'
  return `${(n * 100).toFixed(1)}%`
}

function formatScope(row: any): string {
  const mode = row.stock_pool_mode || row.scope_meta?.stock_pool_mode || '-'
  const label = MODE_LABELS[mode] || mode
  const meta = row.scope_meta || {}
  const count = meta.stock_count
  if (mode === 'market') {
    const lim = meta.universe_limit
    return lim != null ? `${label}(上限${lim})` : label
  }
  if (count != null) return `${label}(${count}只)`
  const boards = meta.board_codes
  if (Array.isArray(boards) && boards.length) return `${label}(${boards.length}板)`
  return label
}

function onPoolModeChange() {
  selectedIndustryBoardCodes.value = []
  selectedConceptBoardCodes.value = []
  stockCodesText.value = ''
}

function openBtDialog() {
  if (!btForm.start_date || !btForm.end_date) {
    const end = new Date()
    const start = new Date()
    start.setMonth(start.getMonth() - 6)
    btForm.end_date = end.toISOString().slice(0, 10)
    btForm.start_date = start.toISOString().slice(0, 10)
  }
  showBt.value = true
}

async function loadConfigs() {
  loadingConfigs.value = true
  try {
    const data = await sbbrApi.listConfigs()
    configs.value = data.items || []
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e.message || '加载配置失败')
  } finally {
    loadingConfigs.value = false
  }
}

let btPollTimer: ReturnType<typeof setInterval> | null = null

function stopBtPoll() {
  if (btPollTimer != null) {
    clearInterval(btPollTimer)
    btPollTimer = null
  }
}

function hasInFlightBacktests(rows: any[]): boolean {
  return rows.some((r) => r?.status === 'pending' || r?.status === 'running')
}

function syncBtPoll(rows: any[]) {
  if (hasInFlightBacktests(rows)) {
    if (btPollTimer == null) {
      btPollTimer = setInterval(() => {
        void loadBacktests({ silent: true })
      }, 3000)
    }
  } else {
    stopBtPoll()
  }
}

async function loadBacktests(opts?: { silent?: boolean }) {
  const silent = !!opts?.silent
  if (!silent) loadingBt.value = true
  try {
    const data = await sbbrApi.listBacktests()
    backtests.value = data.items || []
    syncBtPoll(backtests.value)
  } catch (e: any) {
    if (!silent) {
      ElMessage.error(e?.response?.data?.detail || e.message || '加载回测失败')
    }
  } finally {
    if (!silent) loadingBt.value = false
  }
}

async function onCreate() {
  try {
    await sbbrApi.createConfig({ ...createForm })
    showCreate.value = false
    createForm.name = ''
    createForm.description = ''
    createForm.set_default = false
    ElMessage.success('已创建')
    await loadConfigs()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e.message)
  }
}

function openEdit(row: any) {
  editId.value = row.id
  editJson.value = JSON.stringify(row.config_params || {}, null, 2)
  showEdit.value = true
}

async function onSaveEdit() {
  if (editId.value == null) return
  try {
    const params = JSON.parse(editJson.value)
    await sbbrApi.updateConfig(editId.value, { config_params: params })
    showEdit.value = false
    ElMessage.success('已保存')
    await loadConfigs()
  } catch (e: any) {
    ElMessage.error(e?.message || '保存失败')
  }
}

async function onSetDefault(id: number) {
  await sbbrApi.setDefault(id)
  ElMessage.success('已设为默认')
  await loadConfigs()
}

function openPrecompute() {
  if (!precomputeForm.trade_date) {
    precomputeForm.trade_date = new Date().toISOString().slice(0, 10)
  }
  showPrecompute.value = true
}

async function onPrecompute() {
  const day = precomputeForm.trade_date || '未指定交易日'
  const version = precomputeForm.config_id ? `版本 ${precomputeForm.config_id}` : '默认或全部启用版本'
  try {
    await confirmStrategyJob('SBBR', `做小做底将写入 ${day}（${version}）。旧命中不一定删除。`)
  } catch {
    return
  }
  precomputing.value = true
  try {
    const params: { config_id?: number; trade_date?: string } = {}
    if (precomputeForm.config_id) params.config_id = precomputeForm.config_id
    if (precomputeForm.trade_date) params.trade_date = precomputeForm.trade_date
    const data: any = await sbbrApi.triggerPrecompute(params)
    if (data?.ok === false) {
      ElMessage.error(data?.error || '预计算失败')
      precomputeResult.value = data
      showPrecompute.value = false
      showPrecomputeResult.value = true
      return
    }
    precomputeResult.value = data
    showPrecompute.value = false
    showPrecomputeResult.value = true
    ElMessage.success(
      `预计算完成：筑底 ${data.bottom_count ?? data.screened ?? 0} / 入场 ${data.entry_count ?? 0}`
    )
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e.message)
  } finally {
    precomputing.value = false
  }
}

async function onCreateBt() {
  if (!btForm.start_date || !btForm.end_date) {
    ElMessage.warning('请填写开始日与结束日')
    return
  }
  const mode = btForm.stock_pool_mode
  const body: SbbrBacktestCreateBody = {
    task_name: btForm.task_name,
    start_date: btForm.start_date,
    end_date: btForm.end_date,
    backtest_type: btForm.backtest_type,
    target_pct: btForm.target_pct,
    horizon_days: btForm.horizon_days,
    universe_limit: btForm.universe_limit,
    date_step: btForm.date_step,
    stock_pool_mode: mode,
  }
  if (mode === 'industry_board') {
    if (!selectedIndustryBoardCodes.value.length) {
      ElMessage.warning('请选择行业板块')
      return
    }
    body.industry_board_codes = [...selectedIndustryBoardCodes.value]
  } else if (mode === 'concept_board') {
    if (!selectedConceptBoardCodes.value.length) {
      ElMessage.warning('请选择概念板块')
      return
    }
    body.concept_board_codes = [...selectedConceptBoardCodes.value]
  } else if (mode === 'stocks') {
    const codes = parseStockCodes(stockCodesText.value)
    if (!codes.length) {
      ElMessage.warning('请输入个股代码')
      return
    }
    body.stock_codes = codes
  }

  try {
    const data = await sbbrApi.createBacktest(body)
    showBt.value = false
    ElMessage.success(`已创建任务 ${data.task_id}`)
    activeTab.value = 'backtest'
    await loadBacktests()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e.message)
  }
}

function deriveDetailRows(summary: any): { entry: any[]; hit: any[] } {
  const s = summary || {}
  let entry = Array.isArray(s.entry_stocks) ? [...s.entry_stocks] : []
  let hit = Array.isArray(s.hit_stocks) ? [...s.hit_stocks] : []
  const preview = Array.isArray(s.details_preview) ? s.details_preview : []

  if (!entry.length && preview.length) {
    entry = preview.map((d: any) => {
      let ok = d.ok
      if (ok == null) {
        if (d.return != null) ok = Number(d.return) > 0
        else ok = !!d.hit_target && !d.defense_breached
      }
      return {
        code: d.code,
        name: d.name,
        date: d.date || d.signal_date,
        ok: !!ok,
        hit_target: d.hit_target,
        defense_breached: d.defense_breached,
        exit_reason: d.exit_reason,
      }
    })
  } else if (entry.length && preview.length) {
    const byKey = new Map(
      preview.map((d: any) => [`${d.code}|${d.date || d.signal_date}`, d])
    )
    entry = entry.map((e: any) => {
      const extra: Record<string, any> = byKey.get(`${e.code}|${e.date}`) || {}
      return { ...extra, ...e, date: e.date || extra.date || extra.signal_date }
    })
  }

  if (!hit.length) {
    hit = entry.filter((e: any) => e.ok)
  }
  return { entry, hit }
}

async function viewStocks(taskId: string) {
  try {
    const data = await sbbrApi.getBacktest(taskId)
    const rows = deriveDetailRows(data?.summary)
    stockEntryRows.value = rows.entry
    stockHitRows.value = rows.hit
    const name = data?.name || taskId
    stocksDialogTitle.value = `入场/命中股票 · ${name}`
    showStocks.value = true
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e.message || '加载股票明细失败')
  }
}

async function viewBt(taskId: string) {
  try {
    const data = await sbbrApi.getBacktest(taskId)
    detailTask.value = data
    detailText.value = JSON.stringify(data, null, 2)
    showDetail.value = true
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e.message || '加载回测报告失败')
  }
}

onMounted(() => {
  loadConfigs()
  loadBacktests()
})

onUnmounted(() => {
  stopBtPoll()
})
</script>

<style scoped>
.sbbr-management { padding: 16px; }
.page-header { margin-bottom: 16px; }
.page-title { margin: 0; font-size: 22px; }
.page-subtitle { margin: 4px 0 0; color: #666; }
.toolbar { margin-bottom: 12px; display: flex; gap: 8px; }
.toolbar.inline { margin-bottom: 0; }
.card-header { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.history-card { border: 1px solid #e5e7eb; }
.form-hint { margin-left: 8px; color: #64748b; font-size: 12px; }
.sub-hint { display: block; font-size: 11px; color: #94a3b8; line-height: 1.2; }
.precompute-hint { margin: 4px 0 0; color: #64748b; font-size: 12px; }
.detail-panels { display: flex; flex-direction: column; gap: 8px; }
.detail-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 12px 16px;
  color: #475569;
  font-size: 13px;
  margin-bottom: 4px;
}
.detail-title {
  margin: 8px 0 4px;
  font-size: 14px;
  color: #0f172a;
}
.detail-raw { margin-top: 12px; }
.report-container { display: flex; flex-direction: column; gap: 12px; }
.report-alert { margin-bottom: 4px; }
.report-desc { margin-bottom: 4px; }
.report-section { margin-top: 4px; }
.reason-tags { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 6px; }
.suggestion-list { display: flex; flex-direction: column; gap: 10px; margin-top: 6px; }
.suggestion-card {
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  padding: 10px 12px;
  background: #f8fafc;
}
.suggestion-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
}
.suggestion-title { font-weight: 600; color: #0f172a; font-size: 13px; }
.suggestion-finding,
.suggestion-action {
  margin: 4px 0 0;
  font-size: 12.5px;
  line-height: 1.5;
  color: #334155;
}
.pnl-up { color: #dc2626; font-weight: 600; }
.pnl-down { color: #16a34a; font-weight: 600; }
.json-pre {
  max-height: 480px;
  overflow: auto;
  background: #0f172a;
  color: #e2e8f0;
  padding: 12px;
  border-radius: 8px;
  font-size: 12px;
}
</style>
