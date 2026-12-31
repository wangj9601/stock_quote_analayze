<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import axios from 'axios'
import { ElMessage, ElMessageBox } from 'element-plus'
import { API_BASE } from '@/config/api'
import {
  extractCollectErrorMessage,
  formatCollectTime,
  getCollectAuthHeader,
  type CalendarItem,
  type HolidayForm,
} from '@/composables/useDataCollect'
import MobileBottomSheet from '@/mobile/components/MobileBottomSheet.vue'

const calendarMarket = ref<'CN' | 'HK'>('CN')
const calendarFilterYear = ref<string>('')
const calendarList = ref<CalendarItem[]>([])
const loading = ref(false)
const loadError = ref('')

const sheetOpen = ref(false)
const dialogMode = ref<'add' | 'edit'>('add')
const saving = ref(false)
const editingId = ref<number | null>(null)
const holidayForm = reactive<HolidayForm>({
  market: 'CN',
  holiday_date: '',
  description: '',
})

const yearOptions = computed(() => {
  const y = new Date().getFullYear()
  return [String(y + 1), String(y), String(y - 1), String(y - 2), String(y - 3)]
})

async function loadCalendar(): Promise<void> {
  loading.value = true
  loadError.value = ''
  try {
    const params: Record<string, string> = { market: calendarMarket.value }
    if (calendarFilterYear.value) {
      params.start_date = `${calendarFilterYear.value}-01-01`
      params.end_date = `${calendarFilterYear.value}-12-31`
    }
    const res = await axios.get(`${API_BASE}/api/admin/trading-calendar/list`, {
      params,
      headers: getCollectAuthHeader(),
    })
    calendarList.value = Array.isArray(res.data) ? res.data : []
  } catch (err: unknown) {
    loadError.value = extractCollectErrorMessage(err, '加载采集日历失败')
    ElMessage.error(loadError.value)
  } finally {
    loading.value = false
  }
}

function switchMarket(market: 'CN' | 'HK'): void {
  if (calendarMarket.value === market) return
  calendarMarket.value = market
  void loadCalendar()
}

function openAddDialog(): void {
  dialogMode.value = 'add'
  editingId.value = null
  holidayForm.market = calendarMarket.value
  holidayForm.holiday_date = ''
  holidayForm.description = ''
  sheetOpen.value = true
}

function openEditDialog(item: CalendarItem): void {
  dialogMode.value = 'edit'
  editingId.value = item.id
  holidayForm.market = item.market
  holidayForm.holiday_date = item.holiday_date
  holidayForm.description = item.description || ''
  sheetOpen.value = true
}

async function saveHoliday(): Promise<void> {
  if (!holidayForm.holiday_date) {
    ElMessage.warning('请选择节假日日期')
    return
  }
  saving.value = true
  try {
    if (dialogMode.value === 'add') {
      await axios.post(
        `${API_BASE}/api/admin/trading-calendar/add`,
        { ...holidayForm },
        { headers: getCollectAuthHeader() }
      )
      ElMessage.success('节假日添加成功')
    } else {
      await axios.put(
        `${API_BASE}/api/admin/trading-calendar/update/${editingId.value}`,
        { ...holidayForm },
        { headers: getCollectAuthHeader() }
      )
      ElMessage.success('节假日更新成功')
    }
    sheetOpen.value = false
    await loadCalendar()
  } catch (err: unknown) {
    ElMessage.error(extractCollectErrorMessage(err, '操作失败'))
  } finally {
    saving.value = false
  }
}

async function deleteHoliday(item: CalendarItem): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确认删除 [${item.market}] ${item.holiday_date}${item.description ? ' (' + item.description + ')' : ''} 的节假日设置？`,
      '删除确认',
      { type: 'warning', confirmButtonText: '确认删除', cancelButtonText: '取消' }
    )
  } catch {
    return
  }

  try {
    await axios.delete(`${API_BASE}/api/admin/trading-calendar/delete/${item.id}`, {
      headers: getCollectAuthHeader(),
    })
    ElMessage.success('删除成功')
    await loadCalendar()
  } catch (err: unknown) {
    ElMessage.error(extractCollectErrorMessage(err, '删除失败'))
  }
}

function exportCalendar(): void {
  if (calendarList.value.length === 0) {
    ElMessage.warning('当前列表无节假日数据可导出')
    return
  }
  const lines = calendarList.value.map(
    (item) => `${item.market},${item.holiday_date},${item.description || ''}`
  )
  const blob = new Blob([lines.join('\n')], { type: 'text/csv;charset=utf-8;' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  const currentDate = new Date().toISOString().split('T')[0]
  link.download = `trading_calendar_${calendarMarket.value}_${currentDate}.csv`
  link.style.visibility = 'hidden'
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  URL.revokeObjectURL(url)
  ElMessage.success('导出成功')
}

onMounted(() => {
  void loadCalendar()
})
</script>

<template>
  <section class="m-collect-section">
    <!-- 市场切换 + 年份筛选 -->
    <div class="m-card m-cal-toolbar">
      <div class="m-cal-top-row">
        <div class="m-seg-row" role="tablist" aria-label="日历市场">
          <button
            type="button"
            role="tab"
            class="m-seg-btn"
            :class="{ 'is-active': calendarMarket === 'CN' }"
            :aria-selected="calendarMarket === 'CN'"
            @click="switchMarket('CN')"
          >
            A股 (CN)
          </button>
          <button
            type="button"
            role="tab"
            class="m-seg-btn"
            :class="{ 'is-active': calendarMarket === 'HK' }"
            :aria-selected="calendarMarket === 'HK'"
            @click="switchMarket('HK')"
          >
            港股 (HK)
          </button>
        </div>

        <select
          v-model="calendarFilterYear"
          class="m-year-select"
          aria-label="筛选年份"
          @change="loadCalendar"
        >
          <option value="">全部年份</option>
          <option v-for="yr in yearOptions" :key="yr" :value="yr">{{ yr }}年</option>
        </select>
      </div>

      <div class="m-cal-btn-row">
        <button type="button" class="m-btn m-btn--primary m-cal-add-btn" @click="openAddDialog">
          新增节假日
        </button>
        <button type="button" class="m-btn" :disabled="loading" @click="loadCalendar">
          刷新
        </button>
        <button type="button" class="m-btn" @click="exportCalendar">
          导出
        </button>
      </div>
    </div>

    <!-- 状态提示 -->
    <div v-if="loading" class="m-card m-cal-empty">正在加载节假日...</div>
    <div v-else-if="loadError" class="m-card m-cal-error">{{ loadError }}</div>
    <div v-else-if="calendarList.length === 0" class="m-card m-cal-empty">
      暂无节假日数据（采集任务会自动跳过此处设置的节假日）
    </div>

    <!-- 节假日卡片列表 -->
    <div v-else class="m-cal-list">
      <div class="m-cal-count">共 {{ calendarList.length }} 条节假日记录</div>
      <article v-for="item in calendarList" :key="item.id" class="m-card m-cal-item">
        <div class="m-cal-item-head">
          <div class="m-cal-item-title">
            <span
              class="m-cal-tag"
              :class="item.market === 'CN' ? 'is-cn' : 'is-hk'"
            >
              {{ item.market === 'CN' ? 'A股' : '港股' }}
            </span>
            <strong class="m-cal-date m-num">{{ item.holiday_date }}</strong>
          </div>
          <div class="m-cal-item-actions">
            <button type="button" class="m-cal-link-btn" @click="openEditDialog(item)">编辑</button>
            <button type="button" class="m-cal-link-btn is-danger" @click="deleteHoliday(item)">删除</button>
          </div>
        </div>
        <p class="m-cal-desc">{{ item.description || '未填写说明' }}</p>
        <span v-if="item.created_at" class="m-cal-time m-num">
          添加于 {{ formatCollectTime(item.created_at) }}
        </span>
      </article>
    </div>

    <!-- 新增/编辑节假日抽屉 -->
    <MobileBottomSheet
      v-model="sheetOpen"
      :title="dialogMode === 'add' ? '新增节假日' : '编辑节假日'"
    >
      <form class="m-sheet-form" @submit.prevent="saveHoliday">
        <div class="m-field">
          <span class="m-field-label">市场 <em class="m-req">*</em></span>
          <div class="m-seg-row">
            <button
              type="button"
              class="m-seg-btn"
              :class="{ 'is-active': holidayForm.market === 'CN' }"
              @click="holidayForm.market = 'CN'"
            >
              A股 (CN)
            </button>
            <button
              type="button"
              class="m-seg-btn"
              :class="{ 'is-active': holidayForm.market === 'HK' }"
              @click="holidayForm.market = 'HK'"
            >
              港股 (HK)
            </button>
          </div>
        </div>

        <label class="m-field">
          <span class="m-field-label">节假日日期 <em class="m-req">*</em></span>
          <input v-model="holidayForm.holiday_date" type="date" class="m-input" required />
        </label>

        <label class="m-field">
          <span class="m-field-label">说明</span>
          <input
            v-model="holidayForm.description"
            type="text"
            class="m-input"
            placeholder="例如：春节假期、国庆节等"
          />
        </label>
      </form>

      <template #footer>
        <div class="m-sheet-footer-actions">
          <button type="button" class="m-btn" @click="sheetOpen = false">取消</button>
          <button
            type="button"
            class="m-btn m-btn--primary m-sheet-save-btn"
            :disabled="saving"
            @click="saveHoliday"
          >
            {{ saving ? '保存中...' : dialogMode === 'add' ? '添加' : '保存' }}
          </button>
        </div>
      </template>
    </MobileBottomSheet>
  </section>
</template>

<style scoped>
.m-collect-section {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.m-cal-toolbar {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.m-cal-top-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.m-seg-row {
  flex: 1 1 auto;
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 4px;
  padding: 4px;
  border: 1px solid var(--m-border);
  border-radius: var(--m-radius-md);
  background: var(--m-surface-2);
}

.m-seg-btn {
  min-height: 38px;
  padding: 0 8px;
  border: none;
  border-radius: var(--m-radius-sm);
  background: transparent;
  color: var(--m-muted);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
}

.m-seg-btn.is-active {
  background: var(--m-brand);
  color: #ffffff;
  font-weight: 600;
}

.m-year-select {
  flex: 0 0 112px;
  min-height: 44px;
  padding: 0 8px;
  border: 1px solid var(--m-border);
  border-radius: var(--m-radius-sm);
  background: var(--m-surface-2);
  color: var(--m-ink);
  font-size: 16px;
}

.m-cal-btn-row {
  display: flex;
  gap: 8px;
}

.m-cal-add-btn {
  flex: 1 1 auto;
}

.m-cal-empty,
.m-cal-error {
  text-align: center;
  font-size: 13px;
  color: var(--m-muted);
  padding: 20px 12px;
}

.m-cal-error {
  color: var(--m-rise);
}

.m-cal-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.m-cal-count {
  font-size: 12px;
  color: var(--m-muted);
  padding: 0 2px;
}

.m-cal-item {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.m-cal-item-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.m-cal-item-title {
  display: flex;
  align-items: center;
  gap: 8px;
}

.m-cal-tag {
  padding: 2px 6px;
  border-radius: var(--m-radius-sm);
  font-size: 11px;
  font-weight: 600;
}

.m-cal-tag.is-cn {
  background: var(--m-brand-soft);
  color: var(--m-brand);
}

.m-cal-tag.is-hk {
  background: var(--m-warn-soft);
  color: var(--m-warn);
}

.m-cal-date {
  font-size: 15px;
  color: var(--m-ink);
}

.m-cal-item-actions {
  display: flex;
  gap: 6px;
}

.m-cal-link-btn {
  min-height: 34px;
  padding: 0 10px;
  border: 1px solid var(--m-border);
  border-radius: var(--m-radius-sm);
  background: var(--m-surface-2);
  color: var(--m-brand);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.m-cal-link-btn.is-danger {
  color: var(--m-rise);
  border-color: var(--m-rise-soft);
  background: var(--m-rise-soft);
}

.m-cal-desc {
  margin: 0;
  font-size: 13px;
  color: var(--m-ink);
}

.m-cal-time {
  font-size: 11px;
  color: var(--m-muted);
}

.m-sheet-form {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.m-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.m-field-label {
  font-size: 13px;
  font-weight: 600;
  color: var(--m-ink);
}

.m-req {
  font-style: normal;
  color: var(--m-rise);
}

.m-input {
  width: 100%;
  min-height: 44px;
  padding: 8px 10px;
  border: 1px solid var(--m-border);
  border-radius: var(--m-radius-sm);
  background: var(--m-surface-2);
  color: var(--m-ink);
  font-size: 16px;
  box-sizing: border-box;
}

.m-sheet-footer-actions {
  display: flex;
  gap: 8px;
}

.m-sheet-save-btn {
  flex: 1 1 auto;
}
</style>
