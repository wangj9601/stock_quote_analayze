<script setup lang="ts">
import { ref } from 'vue'
import MobileFundFlowTab from '@/mobile/views/dashboard/MobileFundFlowTab.vue'
import MobileDailyReviewTab from '@/mobile/views/dashboard/MobileDailyReviewTab.vue'
import MobilePeriodReviewTab from '@/mobile/views/dashboard/MobilePeriodReviewTab.vue'
import MobileDragonTigerTab from '@/mobile/views/dashboard/MobileDragonTigerTab.vue'

type DashboardTabKey = 'fund-flow' | 'daily' | 'period' | 'dragon-tiger'

const TABS: { key: DashboardTabKey; label: string }[] = [
  { key: 'fund-flow', label: '资金流向' },
  { key: 'daily', label: '每日复盘' },
  { key: 'period', label: '周月复盘' },
  { key: 'dragon-tiger', label: '龙虎榜' },
]

const activeTab = ref<DashboardTabKey>('fund-flow')
</script>

<template>
  <div class="m-page m-dashboard-page">
    <div class="m-dash-tabs" role="tablist" aria-label="仪表板栏目">
      <button
        v-for="tab in TABS"
        :key="tab.key"
        type="button"
        role="tab"
        class="m-dash-tab"
        :class="{ 'is-active': activeTab === tab.key }"
        :aria-selected="activeTab === tab.key"
        @click="activeTab = tab.key"
      >
        {{ tab.label }}
      </button>
    </div>

    <MobileFundFlowTab v-if="activeTab === 'fund-flow'" />
    <MobileDailyReviewTab v-else-if="activeTab === 'daily'" />
    <MobilePeriodReviewTab v-else-if="activeTab === 'period'" />
    <MobileDragonTigerTab v-else />
  </div>
</template>

<style scoped>
.m-dashboard-page {
  gap: 10px;
}

.m-dash-tabs {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 4px;
  padding: 4px;
  border-radius: var(--m-radius-md);
  border: 1px solid var(--m-border);
  background: var(--m-surface);
}

.m-dash-tab {
  min-height: 40px;
  padding: 0 4px;
  border: none;
  border-radius: var(--m-radius-sm);
  background: transparent;
  color: var(--m-muted);
  font-size: 13px;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
  transition: background-color 0.15s ease, color 0.15s ease;
}

.m-dash-tab.is-active {
  background: var(--m-brand);
  color: #ffffff;
  font-weight: 600;
}
</style>
