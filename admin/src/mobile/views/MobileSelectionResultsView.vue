<script setup lang="ts">
import { ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import MobileGmsStrategyPane from '@/mobile/views/strategy/MobileGmsStrategyPane.vue'
import MobileSimpleStrategyPane, {
  type SimpleStrategyKind,
} from '@/mobile/views/strategy/MobileSimpleStrategyPane.vue'
import MobileTripleVolumePane from '@/mobile/views/strategy/MobileTripleVolumePane.vue'

type MainMode = 'strategies' | 'triple-volume'
type StrategyKey = 'gms' | SimpleStrategyKind

const route = useRoute()
const router = useRouter()

const activeMode = ref<MainMode>('strategies')
const activeStrategy = ref<StrategyKey>('gms')

const STRATEGY_TABS: Array<{ key: StrategyKey; label: string }> = [
  { key: 'gms', label: 'GMS均值引力' },
  { key: 'cyb', label: '创业板中线' },
  { key: 'oneYang', label: '一阳穿三线' },
]

watch(
  () => route.query.tab,
  (tab) => {
    activeMode.value = tab === 'triple-volume' ? 'triple-volume' : 'strategies'
  },
  { immediate: true }
)

function switchMode(mode: MainMode): void {
  if (activeMode.value === mode) return
  activeMode.value = mode
  void router
    .replace({
      path: '/m/selection-results',
      query: { ...route.query, tab: mode },
    })
    .catch(() => {})
}
</script>

<template>
  <div class="m-page m-sr-page">
    <div class="m-sr-mode-bar" role="tablist" aria-label="选股主模式">
      <button
        type="button"
        role="tab"
        class="m-sr-mode-btn"
        :class="{ 'is-active': activeMode === 'strategies' }"
        :aria-selected="activeMode === 'strategies'"
        @click="switchMode('strategies')"
      >
        策略选股
      </button>
      <button
        type="button"
        role="tab"
        class="m-sr-mode-btn"
        :class="{ 'is-active': activeMode === 'triple-volume' }"
        :aria-selected="activeMode === 'triple-volume'"
        @click="switchMode('triple-volume')"
      >
        3倍量观察股
      </button>
    </div>

    <template v-if="activeMode === 'strategies'">
      <div class="m-sr-strategy-bar m-scroll-x" role="tablist" aria-label="选股策略切换">
        <button
          v-for="item in STRATEGY_TABS"
          :key="item.key"
          type="button"
          role="tab"
          class="m-sr-strat-pill"
          :class="{ 'is-active': activeStrategy === item.key }"
          :aria-selected="activeStrategy === item.key"
          @click="activeStrategy = item.key"
        >
          {{ item.label }}
        </button>
      </div>

      <MobileGmsStrategyPane v-if="activeStrategy === 'gms'" />
      <MobileSimpleStrategyPane v-else :strategy="activeStrategy" />
    </template>

    <MobileTripleVolumePane v-else />
  </div>
</template>

<style scoped>
.m-sr-page {
  gap: 10px;
}

.m-sr-mode-bar {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 4px;
  padding: 4px;
  border-radius: var(--m-radius-md);
  border: 1px solid var(--m-border);
  background: var(--m-surface-2);
}

.m-sr-mode-btn {
  min-height: 44px;
  padding: 0 12px;
  border: none;
  border-radius: var(--m-radius-sm);
  background: transparent;
  color: var(--m-muted);
  font-size: 14px;
  font-weight: 500;
  cursor: pointer;
}

.m-sr-mode-btn.is-active {
  background: var(--m-surface);
  color: var(--m-brand);
  font-weight: 600;
  box-shadow: var(--m-shadow-sm);
}

.m-sr-strategy-bar {
  display: flex;
  align-items: center;
  gap: 6px;
}

.m-sr-strat-pill {
  flex: 1 0 auto;
  min-height: 44px;
  min-width: 44px;
  padding: 0 12px;
  border-radius: var(--m-radius-pill);
  border: 1px solid var(--m-border);
  background: var(--m-surface);
  color: var(--m-muted);
  font-size: 13px;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
}

.m-sr-strat-pill.is-active {
  background: var(--m-brand);
  border-color: var(--m-brand);
  color: #ffffff;
  font-weight: 600;
}
</style>
