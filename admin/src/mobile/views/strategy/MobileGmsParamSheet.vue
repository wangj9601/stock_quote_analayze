<script setup lang="ts">
import MobileBottomSheet from '@/mobile/components/MobileBottomSheet.vue'
import type { GMSStrategyConfig } from '@/services/gmsApi'
import './strategy-mobile.css'

export interface GmsOverrideField {
  k: string
  label: string
  step?: number
}

interface Props {
  modelValue: boolean
  scope: 'cn' | 'hk' | 'etf' | 'watchlist' | 'gms_watchlist'
  cnBoardSegment: 'ALL' | 'MAIN' | 'CYB' | 'SZ_SME' | 'KCB' | 'BJ'
  gmsWatchlistMarket: 'all' | 'cn' | 'hk'
  watchlistUserId?: number
  watchlistUsers: Array<{ user_id: number; username: string; watchlist_count: number }>
  strategyConfigs: GMSStrategyConfig[]
  selectedConfigId?: number
  paramOverride: boolean
  gmsForm: Record<string, string | number | undefined>
  overrideFields: GmsOverrideField[]
  boardLabels: Record<string, string>
}

defineProps<Props>()

const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
  (e: 'update:scope', value: 'cn' | 'hk' | 'etf' | 'watchlist' | 'gms_watchlist'): void
  (e: 'update:cnBoardSegment', value: 'ALL' | 'MAIN' | 'CYB' | 'SZ_SME' | 'KCB' | 'BJ'): void
  (e: 'update:gmsWatchlistMarket', value: 'all' | 'cn' | 'hk'): void
  (e: 'update:watchlistUserId', value: number | undefined): void
  (e: 'update:selectedConfigId', value: number | undefined): void
  (e: 'update:paramOverride', value: boolean): void
  (e: 'scope-change'): void
  (e: 'config-change'): void
  (e: 'save-prefs'): void
  (e: 'apply-query'): void
}>()

function configOptionLabel(c: GMSStrategyConfig): string {
  const nameLabels: Record<string, string> = { default: '标准版', gms_penalty: '减分版' }
  let label = nameLabels[c.name] || c.name
  if (c.scoring_mechanism_label) label += ` · ${c.scoring_mechanism_label}`
  if (c.is_default) label += ' [默认]'
  return label
}
</script>

<template>
  <MobileBottomSheet
    :model-value="modelValue"
    title="GMS 策略参数"
    full-height
    @update:model-value="emit('update:modelValue', $event)"
  >
    <div class="m-strat-form">
      <label class="m-strat-field">
        <span>数据来源</span>
        <select
          :value="scope"
          class="m-strat-input"
          @change="
            emit('update:scope', ($event.target as HTMLSelectElement).value as any);
            emit('scope-change')
          "
        >
          <option value="cn">全部A股</option>
          <option value="hk">全部港股</option>
          <option value="etf">全部ETF</option>
          <option value="watchlist">我的自选</option>
          <option value="gms_watchlist">GMS观察股</option>
        </select>
      </label>

      <label v-if="scope === 'cn'" class="m-strat-field">
        <span>A股板块</span>
        <select
          :value="cnBoardSegment"
          class="m-strat-input"
          @change="emit('update:cnBoardSegment', ($event.target as HTMLSelectElement).value as any)"
        >
          <option v-for="(label, key) in boardLabels" :key="key" :value="key">{{ label }}</option>
        </select>
      </label>

      <label v-if="scope === 'gms_watchlist'" class="m-strat-field">
        <span>观察股市场</span>
        <select
          :value="gmsWatchlistMarket"
          class="m-strat-input"
          @change="
            emit('update:gmsWatchlistMarket', ($event.target as HTMLSelectElement).value as any);
            emit('scope-change')
          "
        >
          <option value="all">全部</option>
          <option value="cn">仅A股</option>
          <option value="hk">仅港股</option>
        </select>
      </label>

      <label v-if="scope === 'watchlist'" class="m-strat-field">
        <span>自选用户（可选）</span>
        <select
          :value="watchlistUserId ?? ''"
          class="m-strat-input"
          @change="
            emit(
              'update:watchlistUserId',
              ($event.target as HTMLSelectElement).value
                ? Number(($event.target as HTMLSelectElement).value)
                : undefined
            );
            emit('scope-change')
          "
        >
          <option value="">当前登录账号对应用户</option>
          <option v-for="u in watchlistUsers" :key="u.user_id" :value="u.user_id">
            {{ u.username }} ({{ u.watchlist_count }}只)
          </option>
        </select>
      </label>

      <label class="m-strat-field">
        <span>GMS 策略参数版本</span>
        <select
          :value="selectedConfigId ?? ''"
          class="m-strat-input"
          @change="
            emit(
              'update:selectedConfigId',
              ($event.target as HTMLSelectElement).value
                ? Number(($event.target as HTMLSelectElement).value)
                : undefined
            );
            emit('config-change')
          "
        >
          <option v-for="c in strategyConfigs" :key="c.id" :value="c.id">
            {{ configOptionLabel(c) }}
          </option>
        </select>
      </label>

      <div class="m-strat-field-row">
        <label class="m-strat-field">
          <span>限定股票代码</span>
          <input
            v-model="gmsForm.single_stock_code"
            class="m-strat-input"
            placeholder="可选，如 000001"
          />
        </label>
        <label class="m-strat-field">
          <span>起始日期</span>
          <input v-model="gmsForm.start_date" type="date" class="m-strat-input" />
        </label>
      </div>

      <label class="m-strat-check">
        <input
          :checked="paramOverride"
          type="checkbox"
          @change="emit('update:paramOverride', ($event.target as HTMLInputElement).checked)"
        />
        <span>临时用下方参数覆盖服务端版本</span>
      </label>

      <div v-if="paramOverride" class="m-strat-field-row m-gms-override-grid">
        <label v-for="f in overrideFields" :key="f.k" class="m-strat-field">
          <span>{{ f.label }}</span>
          <input
            v-model.number="gmsForm[f.k]"
            type="number"
            :step="f.step ?? 0.01"
            class="m-strat-input"
          />
        </label>
      </div>
    </div>

    <template #footer>
      <div class="m-strat-sheet-footer">
        <button type="button" class="m-btn" @click="emit('save-prefs')">保存偏好</button>
        <button type="button" class="m-btn m-btn--primary" @click="emit('apply-query')">
          应用并查询
        </button>
      </div>
    </template>
  </MobileBottomSheet>
</template>

<style scoped>
.m-gms-override-grid {
  grid-template-columns: 1fr 1fr;
}
</style>
