<template>
  <StrategyOpsShell
    ref="shellRef"
    v-model:tab="activeTab"
    code="SMC"
    title="聪明钱结构策略"
    subtitle="参数版本、信号预计算、三模式回测（命中率 / 纪律止损 / SMC结构出场）与因子归因"
    trace-name="smc_signal_trace"
    :api="smcStrategyApiService"
  >
    <!-- 1. 策略参数 -->
    <el-tab-pane label="策略参数" name="config">
      <div class="smc-toolbar">
        <el-button type="primary" size="small" @click="openCreateConfig">新建参数版本</el-button>
        <el-button size="small" :loading="loadingConfigs" @click="loadConfigs">刷新</el-button>
      </div>
      <el-table :data="configs" border stripe size="small" v-loading="loadingConfigs">
        <el-table-column prop="id" label="ID" width="64" />
        <el-table-column prop="name" label="版本名称" min-width="150" />
        <el-table-column prop="version_label" label="标签" width="90" />
        <el-table-column label="状态" width="160">
          <template #default="{ row }">
            <el-tag v-if="row.is_default" type="danger" size="small" class="mr-1">默认</el-tag>
            <el-tag v-if="row.precompute_enabled" type="success" size="small" class="mr-1">预计算</el-tag>
            <el-tag v-if="!row.is_active" type="info" size="small">停用</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="核心阈值" min-width="260">
          <template #default="{ row }">
            <span class="mono-txt">
              min_score={{ row.config_params?.min_score ?? 70 }} · min_rr={{ row.config_params?.min_rr_tp2 ?? 1.5 }}
              · bos_pullback={{ row.config_params?.enable_bos_pullback ? '开' : '关' }}
              · confirm={{ row.config_params?.require_retest_confirmation ? '开' : '关' }}
            </span>
          </template>
        </el-table-column>
        <el-table-column prop="description" label="说明" min-width="180" show-overflow-tooltip />
        <el-table-column label="操作" width="210" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click="openEditConfig(row)">编辑</el-button>
            <el-button link type="warning" size="small" @click="onNeedPrecompute(row.id)">预计算</el-button>
            <el-button
              v-if="!row.is_default"
              link
              type="danger"
              size="small"
              @click="handleDeleteConfig(row)"
            >
              删除
            </el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-tab-pane>

    <!-- 2. 信号结果 -->
    <el-tab-pane label="信号结果" name="signals" lazy>
      <StrategySignalResultsPanel
        strategy-code="SMC"
        :list-signals="listSmcSignals"
        :list-configs="listSmcConfigs"
        :columns="smcSignalColumns"
      />
    </el-tab-pane>

    <!-- 3. 回测管理 -->
    <el-tab-pane label="回测管理" name="backtest">
      <el-card shadow="never" class="mb-3">
        <el-form :inline="true" size="small" :model="btForm">
          <el-form-item label="日期区间">
            <el-date-picker
              v-model="btForm.range"
              type="daterange"
              value-format="YYYY-MM-DD"
              range-separator="至"
              start-placeholder="开始日"
              end-placeholder="结束日"
              style="width: 240px"
            />
          </el-form-item>
          <el-form-item label="参数版本">
            <el-select v-model="btForm.strategy_config_id" clearable placeholder="默认版本" style="width: 170px">
              <el-option v-for="c in configs" :key="c.id" :label="c.name" :value="c.id" />
            </el-select>
          </el-form-item>
          <el-form-item label="出场模式">
            <el-select v-model="btForm.exit_mode" style="width: 150px">
              <el-option label="SMC结构出场" value="structure_exit" />
              <el-option label="纪律止损出场" value="risk_exit" />
              <el-option label="命中率(不止损)" value="hit_rate" />
            </el-select>
          </el-form-item>
          <el-form-item label="持仓天数">
            <el-input-number v-model="btForm.horizon_days" :min="5" :max="60" style="width: 100px" />
          </el-form-item>
          <el-form-item label="最低分">
            <el-input-number v-model="btForm.min_score" :min="0" :max="100" style="width: 100px" />
          </el-form-item>
          <el-form-item>
            <el-checkbox v-model="btForm.use_trace">优先读预计算</el-checkbox>
          </el-form-item>
          <el-form-item>
            <el-checkbox v-model="btForm.compare_hit_rate">伴生命中率对照</el-checkbox>
          </el-form-item>
          <el-form-item>
            <el-button type="primary" :loading="creatingBt" @click="submitBacktest">发起回测</el-button>
            <el-button :loading="loadingBt" @click="loadBacktests">刷新列表</el-button>
          </el-form-item>
        </el-form>
      </el-card>

      <el-table :data="backtests" border stripe size="small" v-loading="loadingBt">
        <el-table-column prop="task_id" label="任务ID" width="150" />
        <el-table-column prop="name" label="名称" min-width="200" show-overflow-tooltip />
        <el-table-column label="状态" width="110">
          <template #default="{ row }">
            <el-tag :type="statusTagType(row.status)" size="small">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="progress" label="进度%" width="76" align="right" />
        <el-table-column label="交易笔数" width="88" align="right">
          <template #default="{ row }">{{ row.summary?.total_trades ?? '--' }}</template>
        </el-table-column>
        <el-table-column label="胜率%" width="88" align="right">
          <template #default="{ row }">{{ fmtPct(row.summary?.win_rate) }}</template>
        </el-table-column>
        <el-table-column label="均收益%" width="88" align="right">
          <template #default="{ row }">{{ fmtPct(row.summary?.avg_return_pct) }}</template>
        </el-table-column>
        <el-table-column label="盈亏比PF" width="88" align="right">
          <template #default="{ row }">{{ row.summary?.profit_factor ?? '--' }}</template>
        </el-table-column>
        <el-table-column prop="created_at" label="创建时间" width="160" />
        <el-table-column label="操作" width="210" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click="openTaskDetail(row)">因子报告</el-button>
            <el-button
              v-if="row.has_csv"
              link
              type="success"
              size="small"
              @click="downloadCsv(row.task_id)"
            >
              导出CSV
            </el-button>
            <el-button
              v-if="row.status === 'running'"
              link
              type="warning"
              size="small"
              @click="handleCancelBt(row.task_id)"
            >
              取消
            </el-button>
            <el-button link type="danger" size="small" @click="handleDeleteBt(row.task_id)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-tab-pane>

    <!-- 4. 因子归因报告详情抽屉 -->
    <el-drawer v-model="reportDrawer" title="SMC 回测因子归因报告" size="680px">
      <template v-if="activeTask?.summary">
        <el-descriptions :column="3" border size="small" class="mb-3">
          <el-descriptions-item label="总交易笔数">{{ activeTask.summary.total_trades }}</el-descriptions-item>
          <el-descriptions-item label="总体胜率">{{ fmtPct(activeTask.summary.win_rate) }}</el-descriptions-item>
          <el-descriptions-item label="平均收益">{{ fmtPct(activeTask.summary.avg_return_pct) }}</el-descriptions-item>
          <el-descriptions-item label="中位收益">{{ fmtPct(activeTask.summary.median_return_pct) }}</el-descriptions-item>
          <el-descriptions-item label="盈亏比(PF)">{{ activeTask.summary.profit_factor ?? '--' }}</el-descriptions-item>
          <el-descriptions-item label="平均持仓">{{ activeTask.summary.avg_hold_days ?? '--' }}天</el-descriptions-item>
        </el-descriptions>

        <h4 class="sec-title">按买点类型拆解</h4>
        <el-table :data="bucketRows(activeTask.summary.by_signal_type)" size="small" border class="mb-3">
          <el-table-column prop="key" label="买点类型" min-width="150" />
          <el-table-column prop="count" label="笔数" width="70" align="right" />
          <el-table-column prop="win_rate" label="胜率%" width="84" align="right" />
          <el-table-column prop="avg_return_pct" label="均收益%" width="88" align="right" />
          <el-table-column prop="profit_factor" label="PF" width="76" align="right" />
        </el-table>

        <h4 class="sec-title">按 SMC 等级（S / A / B）拆解</h4>
        <el-table :data="bucketRows(activeTask.summary.by_trade_grade)" size="small" border class="mb-3">
          <el-table-column prop="key" label="等级" width="90" />
          <el-table-column prop="count" label="笔数" width="70" align="right" />
          <el-table-column prop="win_rate" label="胜率%" width="84" align="right" />
          <el-table-column prop="avg_return_pct" label="均收益%" width="88" align="right" />
          <el-table-column prop="profit_factor" label="PF" width="76" align="right" />
        </el-table>

        <h4 class="sec-title">按 post_sweep_idm 与回踩确认形态拆解</h4>
        <el-table :data="bucketRows(activeTask.summary.by_idm)" size="small" border class="mb-3">
          <el-table-column prop="key" label="IDM分组" min-width="140" />
          <el-table-column prop="count" label="笔数" width="70" align="right" />
          <el-table-column prop="win_rate" label="胜率%" width="84" align="right" />
          <el-table-column prop="avg_return_pct" label="均收益%" width="88" align="right" />
          <el-table-column prop="profit_factor" label="PF" width="76" align="right" />
        </el-table>
        <el-table :data="bucketRows(activeTask.summary.by_retest_pattern)" size="small" border class="mb-3">
          <el-table-column prop="key" label="回踩形态" min-width="140" />
          <el-table-column prop="count" label="笔数" width="70" align="right" />
          <el-table-column prop="win_rate" label="胜率%" width="84" align="right" />
          <el-table-column prop="avg_return_pct" label="均收益%" width="88" align="right" />
          <el-table-column prop="profit_factor" label="PF" width="76" align="right" />
        </el-table>

        <h4 class="sec-title">按折价/溢价区与周线看跌拆解</h4>
        <el-table :data="bucketRows(activeTask.summary.by_pd_zone)" size="small" border class="mb-3">
          <el-table-column prop="key" label="折溢价区" min-width="140" />
          <el-table-column prop="count" label="笔数" width="70" align="right" />
          <el-table-column prop="win_rate" label="胜率%" width="84" align="right" />
          <el-table-column prop="avg_return_pct" label="均收益%" width="88" align="right" />
          <el-table-column prop="profit_factor" label="PF" width="76" align="right" />
        </el-table>
        <el-table :data="bucketRows(activeTask.summary.by_weekly_bear)" size="small" border class="mb-3">
          <el-table-column prop="key" label="周线状态" min-width="140" />
          <el-table-column prop="count" label="笔数" width="70" align="right" />
          <el-table-column prop="win_rate" label="胜率%" width="84" align="right" />
          <el-table-column prop="avg_return_pct" label="均收益%" width="88" align="right" />
          <el-table-column prop="profit_factor" label="PF" width="76" align="right" />
        </el-table>

        <h4 class="sec-title">按位移轨道与大盘环境拆解</h4>
        <el-table :data="bucketRows(activeTask.summary.by_displacement_kind)" size="small" border class="mb-3">
          <el-table-column prop="key" label="位移轨道" min-width="140" />
          <el-table-column prop="count" label="笔数" width="70" align="right" />
          <el-table-column prop="win_rate" label="胜率%" width="84" align="right" />
          <el-table-column prop="avg_return_pct" label="均收益%" width="88" align="right" />
          <el-table-column prop="profit_factor" label="PF" width="76" align="right" />
        </el-table>
        <el-table :data="bucketRows(activeTask.summary.by_market_regime)" size="small" border class="mb-3">
          <el-table-column prop="key" label="大盘环境" min-width="140" />
          <el-table-column prop="count" label="笔数" width="70" align="right" />
          <el-table-column prop="win_rate" label="胜率%" width="84" align="right" />
          <el-table-column prop="avg_return_pct" label="均收益%" width="88" align="right" />
          <el-table-column prop="profit_factor" label="PF" width="76" align="right" />
        </el-table>
      </template>
      <el-empty v-else description="暂无回测汇总数据" />
    </el-drawer>

    <!-- 参数编辑弹窗 -->
    <el-dialog v-model="cfgDialogVisible" :title="cfgForm.id ? '编辑 SMC 参数版本' : '新建 SMC 参数版本'" width="560px">
      <el-form label-width="130px" size="small">
        <el-form-item label="版本名称" required>
          <el-input v-model="cfgForm.name" />
        </el-form-item>
        <el-form-item label="版本标签">
          <el-input v-model="cfgForm.version_label" placeholder="如 v1.1" />
        </el-form-item>
        <el-form-item label="说明">
          <el-input v-model="cfgForm.description" type="textarea" :rows="2" />
        </el-form-item>
        <el-form-item label="选项">
          <el-checkbox v-model="cfgForm.is_default">设为默认</el-checkbox>
          <el-checkbox v-model="cfgForm.precompute_enabled">启用日终预计算</el-checkbox>
          <el-checkbox v-model="cfgForm.is_active">启用</el-checkbox>
        </el-form-item>
        <el-form-item label="最低选股分">
          <el-input-number v-model="cfgForm.params.min_score" :min="0" :max="100" />
        </el-form-item>
        <el-form-item label="最低盈亏比(TP2)">
          <el-input-number v-model="cfgForm.params.min_rr_tp2" :min="0.5" :max="10" :step="0.1" />
        </el-form-item>
        <el-form-item label="最大止损风险%">
          <el-input-number v-model="cfgForm.params.max_risk_pct" :min="2" :max="20" :step="0.5" />
        </el-form-item>
        <el-form-item label="回踩需日线形态确认">
          <el-switch v-model="cfgForm.params.require_retest_confirmation" />
        </el-form-item>
        <el-form-item label="启用BOS延续回踩">
          <el-switch v-model="cfgForm.params.enable_bos_pullback" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="cfgDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="savingCfg" @click="saveConfig">保存</el-button>
      </template>
    </el-dialog>
  </StrategyOpsShell>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import StrategyOpsShell from '@/components/layout/StrategyOpsShell.vue'
import StrategySignalResultsPanel, {
  type SignalColumn,
} from '@/components/strategy/StrategySignalResultsPanel.vue'
import { smcStrategyApiService, type SMCStrategyConfig } from '@/services/smcStrategyApi'

const shellRef = ref<{ openPrecompute: (configId?: number | null) => void } | null>(null)
const activeTab = ref('signals')

const configs = ref<SMCStrategyConfig[]>([])
const loadingConfigs = ref(false)
const cfgDialogVisible = ref(false)
const savingCfg = ref(false)
const cfgForm = reactive({
  id: null as number | null,
  name: '',
  version_label: '',
  description: '',
  is_active: true,
  is_default: false,
  precompute_enabled: true,
  params: {
    min_score: 70,
    min_rr_tp2: 1.5,
    max_risk_pct: 12,
    require_retest_confirmation: true,
    enable_bos_pullback: false,
  } as Record<string, any>,
})

const backtests = ref<any[]>([])
const loadingBt = ref(false)
const creatingBt = ref(false)
const reportDrawer = ref(false)
const activeTask = ref<any | null>(null)

const btForm = reactive({
  range: null as [string, string] | null,
  strategy_config_id: null as number | null,
  exit_mode: 'structure_exit',
  horizon_days: 20,
  min_score: 70,
  use_trace: true,
  compare_hit_rate: false,
})

const smcSignalColumns: SignalColumn[] = [
  { prop: 'code', label: '代码', width: 92 },
  { prop: 'name', label: '名称', minWidth: 110, showOverflowTooltip: true },
  { prop: 'signal_type_label', label: '买点/观察', width: 136 },
  { prop: 'trade_grade', label: '等级', width: 68 },
  { prop: 'score', label: '总分', width: 76, align: 'right' },
  { prop: 'close', label: '收盘', width: 82, align: 'right' },
  { prop: 'stop_loss', label: '止损SL', width: 84, align: 'right' },
  { prop: 'tp2', label: '目标TP2', width: 84, align: 'right' },
  { prop: 'rr_tp2', label: '盈亏比', width: 76, align: 'right' },
  { prop: 'retest_pattern', label: '确认形态', width: 120 },
  { prop: 'updated_at', label: '写入时间', minWidth: 156 },
]

const listSmcSignals = (query: any) => smcStrategyApiService.listSignals(query)
const listSmcConfigs = () => smcStrategyApiService.listStrategyConfigs()

function onNeedPrecompute(configId?: number | null) {
  shellRef.value?.openPrecompute(configId)
}

function fmtPct(v: any) {
  if (v == null || Number.isNaN(Number(v))) return '--'
  return `${Number(v).toFixed(2)}%`
}

function statusTagType(st: string) {
  if (st === 'completed') return 'success'
  if (st === 'running') return 'warning'
  if (st === 'failed') return 'danger'
  return 'info'
}

function bucketRows(map: Record<string, any> | undefined) {
  if (!map) return []
  return Object.entries(map).map(([key, st]) => ({ key, ...(st || {}) }))
}

async function loadConfigs() {
  loadingConfigs.value = true
  try {
    configs.value = await smcStrategyApiService.listStrategyConfigs()
  } catch (e: any) {
    ElMessage.error(e?.message || '加载参数版本失败')
  } finally {
    loadingConfigs.value = false
  }
}

function openCreateConfig() {
  cfgForm.id = null
  cfgForm.name = ''
  cfgForm.version_label = 'v1.1'
  cfgForm.description = ''
  cfgForm.is_active = true
  cfgForm.is_default = false
  cfgForm.precompute_enabled = true
  cfgForm.params = {
    min_score: 70,
    min_rr_tp2: 1.5,
    max_risk_pct: 12,
    require_retest_confirmation: true,
    enable_bos_pullback: false,
  }
  cfgDialogVisible.value = true
}

function openEditConfig(row: SMCStrategyConfig) {
  cfgForm.id = row.id
  cfgForm.name = row.name
  cfgForm.version_label = row.version_label || ''
  cfgForm.description = row.description || ''
  cfgForm.is_active = row.is_active
  cfgForm.is_default = row.is_default
  cfgForm.precompute_enabled = !!row.precompute_enabled
  cfgForm.params = { ...(row.config_params || {}) }
  cfgDialogVisible.value = true
}

async function saveConfig() {
  if (!cfgForm.name.trim()) {
    ElMessage.warning('请填写版本名称')
    return
  }
  savingCfg.value = true
  try {
    const payload = {
      name: cfgForm.name.trim(),
      version_label: cfgForm.version_label.trim() || undefined,
      description: cfgForm.description,
      is_active: cfgForm.is_active,
      is_default: cfgForm.is_default,
      precompute_enabled: cfgForm.precompute_enabled,
      config_params: { ...cfgForm.params },
    }
    if (cfgForm.id) {
      await smcStrategyApiService.updateStrategyConfig(cfgForm.id, payload)
    } else {
      await smcStrategyApiService.createStrategyConfig(payload)
    }
    ElMessage.success('保存成功')
    cfgDialogVisible.value = false
    await loadConfigs()
  } catch (e: any) {
    ElMessage.error(e?.message || '保存失败')
  } finally {
    savingCfg.value = false
  }
}

async function handleDeleteConfig(row: SMCStrategyConfig) {
  await ElMessageBox.confirm(`确认删除参数版本「${row.name}」？`, '删除确认', { type: 'warning' })
  await smcStrategyApiService.deleteStrategyConfig(row.id)
  ElMessage.success('已删除')
  await loadConfigs()
}

async function loadBacktests() {
  loadingBt.value = true
  try {
    backtests.value = await smcStrategyApiService.listBacktests(50)
  } catch (e: any) {
    ElMessage.error(e?.message || '加载回测列表失败')
  } finally {
    loadingBt.value = false
  }
}

async function submitBacktest() {
  if (!btForm.range || btForm.range.length !== 2) {
    ElMessage.warning('请选择回测起止日期')
    return
  }
  creatingBt.value = true
  try {
    await smcStrategyApiService.createBacktest({
      start_date: btForm.range[0],
      end_date: btForm.range[1],
      strategy_config_id: btForm.strategy_config_id || undefined,
      exit_mode: btForm.exit_mode,
      horizon_days: btForm.horizon_days,
      min_score: btForm.min_score,
      use_trace: btForm.use_trace,
      compare_hit_rate: btForm.compare_hit_rate,
    })
    ElMessage.success('回测任务已提交')
    await loadBacktests()
  } catch (e: any) {
    ElMessage.error(e?.message || '提交回测失败')
  } finally {
    creatingBt.value = false
  }
}

async function openTaskDetail(row: any) {
  activeTask.value = await smcStrategyApiService.getBacktest(row.task_id)
  reportDrawer.value = true
}

async function downloadCsv(taskId: string) {
  try {
    await smcStrategyApiService.downloadBacktestCsv(taskId)
  } catch (e: any) {
    ElMessage.error(e?.message || '导出 CSV 失败')
  }
}

async function handleCancelBt(taskId: string) {
  await smcStrategyApiService.cancelBacktest(taskId)
  ElMessage.info('已发送取消请求')
  await loadBacktests()
}

async function handleDeleteBt(taskId: string) {
  await smcStrategyApiService.deleteBacktest(taskId)
  ElMessage.success('已删除')
  await loadBacktests()
}

onMounted(() => {
  void loadConfigs()
  void loadBacktests()
})
</script>

<style scoped>
.smc-toolbar {
  display: flex;
  gap: 8px;
  margin-bottom: 12px;
}
.mono-txt {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
}
.sec-title {
  margin: 12px 0 8px;
  font-size: 13px;
  font-weight: 600;
}
.mr-1 {
  margin-right: 4px;
}
.mb-3 {
  margin-bottom: 12px;
}
</style>
