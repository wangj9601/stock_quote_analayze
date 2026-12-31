<script setup lang="ts">
import { ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import MobileReportLogsPane from '@/mobile/views/report/MobileReportLogsPane.vue'
import MobilePushConfigPane from '@/mobile/views/report/MobilePushConfigPane.vue'
import MobileEmailSenderPane from '@/mobile/views/report/MobileEmailSenderPane.vue'

type ReportTab = 'logs' | 'push' | 'sender'

const REPORT_TABS: Array<{ key: ReportTab; label: string }> = [
  { key: 'logs', label: '发送日志' },
  { key: 'push', label: '推送配置' },
  { key: 'sender', label: '发件邮箱' },
]

const VALID_TABS = new Set<ReportTab>(['logs', 'push', 'sender'])

const route = useRoute()
const router = useRouter()

// 未传入或无效 tab 时默认展示发送日志
const activeTab = ref<ReportTab>('logs')

watch(
  () => route.query.tab,
  (tab) => {
    const raw = Array.isArray(tab) ? tab[0] : tab
    activeTab.value =
      typeof raw === 'string' && VALID_TABS.has(raw as ReportTab) ? (raw as ReportTab) : 'logs'
  },
  { immediate: true }
)

function switchTab(tab: ReportTab): void {
  if (activeTab.value === tab && route.query.tab === tab) return
  activeTab.value = tab
  void router
    .replace({
      path: '/m/report-management',
      query: { ...route.query, tab },
    })
    .catch(() => {})
}
</script>

<template>
  <div class="m-page m-report-page">
    <div class="m-tab-capsules m-scroll-x" role="tablist" aria-label="报告管理模块切换">
      <button
        v-for="item in REPORT_TABS"
        :key="item.key"
        type="button"
        role="tab"
        class="m-tab-capsule"
        :class="{ 'is-active': activeTab === item.key }"
        :aria-selected="activeTab === item.key"
        @click="switchTab(item.key)"
      >
        {{ item.label }}
      </button>
    </div>

    <MobileReportLogsPane v-if="activeTab === 'logs'" />
    <MobilePushConfigPane v-else-if="activeTab === 'push'" />
    <MobileEmailSenderPane v-else />
  </div>
</template>

<style scoped>
.m-report-page {
  gap: 10px;
}

.m-tab-capsules {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 4px;
  padding: 4px;
  border-radius: var(--m-radius-md);
  border: 1px solid var(--m-border);
  background: var(--m-surface-2);
}

.m-tab-capsule {
  min-width: 44px;
  min-height: 44px;
  padding: 0 8px;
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

.m-tab-capsule.is-active {
  background: var(--m-brand);
  color: #ffffff;
  font-weight: 600;
  box-shadow: var(--m-shadow-sm);
}
</style>
