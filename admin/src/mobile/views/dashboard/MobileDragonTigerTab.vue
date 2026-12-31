<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import {
  getDragonTiger,
  type DragonTigerBoardType,
  type DragonTigerData,
  type DragonTigerStockItem,
} from '@/services/dragonTiger.service'
import { formatPct, formatYi, netClass } from '@/composables/useFundFlowDashboard'
import { stockDetailUrl } from '@/utils/publicStockLinks'
import MobileBottomSheet from '@/mobile/components/MobileBottomSheet.vue'
import MobileCardList from '@/mobile/components/MobileCardList.vue'
import MobileStatStrip, { type MobileStatItem } from '@/mobile/components/MobileStatStrip.vue'

const PAGE_SIZE = 20

const BOARD_TYPE_OPTIONS: { value: DragonTigerBoardType; label: string }[] = [
  { value: 'all', label: '全部' },
  { value: 'org', label: '机构' },
  { value: 'hot_money', label: '游资' },
]

const loading = ref(false)
const error = ref('')
const boardType = ref<DragonTigerBoardType>('all')
const tradeDate = ref('')
const data = ref<DragonTigerData | null>(null)
const page = ref(1)

const detailOpen = ref(false)
const selectedItem = ref<DragonTigerStockItem | null>(null)

const items = computed(() => data.value?.items || [])

const pagedItems = computed(() => {
  const start = (page.value - 1) * PAGE_SIZE
  return items.value.slice(start, start + PAGE_SIZE)
})

function sumField(key: 'net_value' | 'org_net_value' | 'hot_money_net_value'): number | null {
  let total = 0
  let any = false
  for (const row of items.value) {
    const v = row[key]
    if (v == null || !Number.isFinite(Number(v))) continue
    total += Number(v)
    any = true
  }
  return any ? total : null
}

function toneFor(val: number | null | undefined): 'rise' | 'fall' | 'neutral' {
  const cls = netClass(val)
  if (cls === 'is-rise') return 'rise'
  if (cls === 'is-fall') return 'fall'
  return 'neutral'
}

const statItems = computed<MobileStatItem[]>(() => {
  const d = data.value
  if (!d) return []
  const sumNet = sumField('net_value')
  const sumOrg = sumField('org_net_value')
  const sumHot = sumField('hot_money_net_value')
  const hasOrg = items.value.some((r) => r.org_net_value != null)
  const hasHot = items.value.some((r) => r.hot_money_net_value != null)

  return [
    {
      key: 'count',
      label: '上榜股票',
      value: d.stock_count ?? 0,
      tone: 'brand',
      clickable: false,
    },
    {
      key: 'net',
      label: '净额(亿)',
      value: formatYi(sumNet),
      tone: toneFor(sumNet),
      clickable: false,
    },
    {
      key: 'org',
      label: '机构(亿)',
      value: hasOrg ? formatYi(sumOrg) : '--',
      tone: hasOrg ? toneFor(sumOrg) : 'neutral',
      clickable: false,
    },
    {
      key: 'hot',
      label: '游资(亿)',
      value: hasHot ? formatYi(sumHot) : '--',
      tone: hasHot ? toneFor(sumHot) : 'neutral',
      clickable: false,
    },
  ]
})

const metaText = computed(() => {
  const d = data.value
  if (!d) return ''
  return [d.trade_date || '', d.source_label ? `来源 ${d.source_label}` : ''].filter(Boolean).join(' · ')
})

const hintText = computed(() => data.value?.fallback_reason || data.value?.board_type_note || '')

function formatPrice(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(Number(v))) return '--'
  return Number(v).toFixed(2)
}

function selectBoardType(next: DragonTigerBoardType): void {
  if (boardType.value === next) return
  boardType.value = next
  void load()
}

function openDetail(row: DragonTigerStockItem): void {
  selectedItem.value = row
  detailOpen.value = true
}

async function load(): Promise<void> {
  loading.value = true
  error.value = ''
  page.value = 1
  try {
    const res = await getDragonTiger({
      board_type: boardType.value,
      date: tradeDate.value || undefined,
    })
    if (!res.success || !res.data) {
      data.value = null
      error.value = res.message || '龙虎榜加载失败'
      return
    }
    data.value = res.data
    if (res.data.trade_date && !tradeDate.value) {
      tradeDate.value = res.data.trade_date
    }
  } catch (e: unknown) {
    data.value = null
    error.value = e instanceof Error ? e.message : '龙虎榜请求异常'
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  void load()
})
</script>

<template>
  <section class="m-lhb-tab">
    <div class="m-card m-lhb-toolbar">
      <div class="m-lhb-toggle" role="group" aria-label="龙虎榜口径">
        <button
          v-for="opt in BOARD_TYPE_OPTIONS"
          :key="opt.value"
          type="button"
          class="m-lhb-mode-btn"
          :class="{ 'is-active': boardType === opt.value }"
          @click="selectBoardType(opt.value)"
        >
          {{ opt.label }}
        </button>
      </div>

      <div class="m-lhb-query-row">
        <input v-model="tradeDate" type="date" class="m-lhb-date" aria-label="龙虎榜交易日" />
        <button type="button" class="m-btn m-btn--primary" :disabled="loading" @click="load">
          查询
        </button>
      </div>

      <div v-if="metaText" class="m-lhb-meta">{{ metaText }}</div>
    </div>

    <div v-if="hintText" class="m-card m-lhb-hint">{{ hintText }}</div>

    <MobileStatStrip v-if="loading || data" :items="statItems" :loading="loading" :columns="4" />

    <MobileCardList
      :loading="loading"
      :empty="!loading && !error && items.length === 0"
      empty-text="暂无龙虎榜数据"
      :error="error"
      :page="page"
      :page-size="PAGE_SIZE"
      :total="items.length"
      @retry="load"
      @page-change="(next) => (page = next)"
    >
      <button
        v-for="row in pagedItems"
        :key="row.code"
        type="button"
        class="m-card m-lhb-item-card"
        @click="openDetail(row)"
      >
        <div class="m-lhb-item-top">
          <div class="m-lhb-item-title">
            <span class="m-lhb-name">{{ row.name || row.code }}</span>
            <span class="m-lhb-code m-code">{{ row.code }}</span>
          </div>
          <span class="m-lhb-net m-num" :class="netClass(row.net_value)">
            净 {{ formatYi(row.net_value) }} 亿
          </span>
        </div>

        <div class="m-lhb-item-nums m-num">
          <span>收盘 {{ formatPrice(row.close) }}</span>
          <span :class="netClass(row.change_percent)">{{ formatPct(row.change_percent) }}</span>
          <span v-if="row.org_net_value != null" :class="netClass(row.org_net_value)">
            机构 {{ formatYi(row.org_net_value) }} 亿
          </span>
        </div>

        <p v-if="row.reason || row.interpretation" class="m-lhb-reason">
          {{ row.reason || row.interpretation }}
        </p>
      </button>
    </MobileCardList>

    <MobileBottomSheet
      v-model="detailOpen"
      :title="selectedItem ? `${selectedItem.name || selectedItem.code} (${selectedItem.code})` : '龙虎榜详情'"
    >
      <div v-if="selectedItem" class="m-lhb-detail">
        <div class="m-lhb-kv-grid">
          <div class="m-lhb-kv">
            <span class="m-lhb-kv-label">收盘 / 涨跌幅</span>
            <span class="m-lhb-kv-val m-num" :class="netClass(selectedItem.change_percent)">
              {{ formatPrice(selectedItem.close) }} · {{ formatPct(selectedItem.change_percent) }}
            </span>
          </div>
          <div class="m-lhb-kv">
            <span class="m-lhb-kv-label">净占比</span>
            <span class="m-lhb-kv-val m-num" :class="netClass(selectedItem.net_rate)">
              {{ formatPct(selectedItem.net_rate) }}
            </span>
          </div>
          <div class="m-lhb-kv">
            <span class="m-lhb-kv-label">买入金额</span>
            <span class="m-lhb-kv-val m-num">{{ formatYi(selectedItem.buy_value) }} 亿</span>
          </div>
          <div class="m-lhb-kv">
            <span class="m-lhb-kv-label">卖出金额</span>
            <span class="m-lhb-kv-val m-num">{{ formatYi(selectedItem.sell_value) }} 亿</span>
          </div>
          <div class="m-lhb-kv">
            <span class="m-lhb-kv-label">净额合计</span>
            <span class="m-lhb-kv-val m-num" :class="netClass(selectedItem.net_value)">
              {{ formatYi(selectedItem.net_value) }} 亿
            </span>
          </div>
          <div class="m-lhb-kv">
            <span class="m-lhb-kv-label">机构净额</span>
            <span class="m-lhb-kv-val m-num" :class="netClass(selectedItem.org_net_value)">
              {{ formatYi(selectedItem.org_net_value) }} 亿
            </span>
          </div>
          <div class="m-lhb-kv m-lhb-kv--full">
            <span class="m-lhb-kv-label">游资净额</span>
            <span class="m-lhb-kv-val m-num" :class="netClass(selectedItem.hot_money_net_value)">
              {{ formatYi(selectedItem.hot_money_net_value) }} 亿
            </span>
          </div>
        </div>

        <div v-if="selectedItem.reason" class="m-lhb-text-block">
          <div class="m-lhb-kv-label">上榜原因</div>
          <p class="m-lhb-text-body">{{ selectedItem.reason }}</p>
        </div>

        <div v-if="selectedItem.interpretation" class="m-lhb-text-block">
          <div class="m-lhb-kv-label">解读</div>
          <p class="m-lhb-text-body">{{ selectedItem.interpretation }}</p>
        </div>

        <a
          :href="stockDetailUrl(selectedItem.code, selectedItem.name || '')"
          target="_blank"
          rel="noopener noreferrer"
          class="m-btn m-btn--primary m-lhb-cta"
        >
          查看个股详情 ↗
        </a>
      </div>
    </MobileBottomSheet>
  </section>
</template>

<style scoped>
.m-lhb-tab,
.m-lhb-toolbar,
.m-lhb-detail {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.m-lhb-toggle {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  border: 1px solid var(--m-border);
  border-radius: var(--m-radius-sm);
  overflow: hidden;
  background: var(--m-surface-2);
}

.m-lhb-mode-btn {
  min-height: 42px;
  border: none;
  background: transparent;
  color: var(--m-muted);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
}

.m-lhb-mode-btn.is-active {
  background: var(--m-brand);
  color: #ffffff;
  font-weight: 600;
}

.m-lhb-query-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.m-lhb-date {
  flex: 1 1 auto;
  min-width: 0;
  min-height: 44px;
  padding: 0 10px;
  border-radius: var(--m-radius-sm);
  border: 1px solid var(--m-border);
  background: var(--m-surface-2);
  color: var(--m-ink);
}

.m-lhb-meta {
  font-size: 12px;
  color: var(--m-muted);
}

.m-lhb-hint {
  border-color: var(--m-warn);
  background: var(--m-warn-soft);
  color: var(--m-ink);
  font-size: 12px;
  line-height: 1.5;
}

.m-lhb-item-card {
  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 6px;
  text-align: left;
  cursor: pointer;
}

.m-lhb-item-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.m-lhb-item-title {
  display: flex;
  align-items: baseline;
  gap: 6px;
  min-width: 0;
}

.m-lhb-name {
  font-size: 14px;
  font-weight: 600;
  color: var(--m-ink);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.m-lhb-code {
  font-size: 12px;
  color: var(--m-muted);
  flex-shrink: 0;
}

.m-lhb-net {
  font-size: 14px;
  font-weight: 700;
  flex-shrink: 0;
}

.m-lhb-item-nums {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  font-size: 12px;
  color: var(--m-muted);
}

.m-lhb-reason {
  margin: 0;
  font-size: 12px;
  color: var(--m-muted);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.is-rise {
  color: var(--m-rise);
}

.is-fall {
  color: var(--m-fall);
}

.m-lhb-kv-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.m-lhb-kv {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 10px;
  border-radius: var(--m-radius-sm);
  background: var(--m-surface-2);
}

.m-lhb-kv--full {
  grid-column: 1 / -1;
}

.m-lhb-kv-label {
  font-size: 11px;
  color: var(--m-muted);
}

.m-lhb-kv-val {
  font-size: 15px;
  font-weight: 700;
}

.m-lhb-text-block {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.m-lhb-text-body {
  margin: 0;
  font-size: 13px;
  line-height: 1.55;
  color: var(--m-ink);
}

.m-lhb-cta {
  width: 100%;
  text-decoration: none;
}
</style>
