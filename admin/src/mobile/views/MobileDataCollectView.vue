<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import {
  DATA_COLLECT_MARKETS,
  useDataCollectTasks,
  type DataCollectMarketKey,
} from '@/composables/useDataCollect'
import MobileCollectAShareTab from '@/mobile/views/datacollect/MobileCollectAShareTab.vue'
import MobileCollectHKTab from '@/mobile/views/datacollect/MobileCollectHKTab.vue'
import MobileCollectRealtimeTab from '@/mobile/views/datacollect/MobileCollectRealtimeTab.vue'
import MobileCollectEtfTab from '@/mobile/views/datacollect/MobileCollectEtfTab.vue'
import MobileCollectCalendarTab from '@/mobile/views/datacollect/MobileCollectCalendarTab.vue'
import MobileCollectTasksSheet from '@/mobile/views/datacollect/MobileCollectTasksSheet.vue'

const router = useRouter()

const activeMarket = ref<DataCollectMarketKey>('ashare')
const tasksSheetOpen = ref(false)

const {
  tasks,
  currentTask,
  currentTaskIsRunning,
  tasksLoading,
  tasksError,
  refreshAll,
  cancelTask,
} = useDataCollectTasks()

const taskBadgeText = computed(() => {
  if (currentTaskIsRunning.value) {
    const running = tasks.value.find((t) => t.status === 'running')
    const pct = running?.progress ?? 0
    return `运行中 ${pct}%`
  }
  return `任务 (${tasks.value.length})`
})

onMounted(() => {
  void refreshAll()
})
</script>

<template>
  <div class="m-page m-datacollect-page">
    <!-- 顶部紧凑状态与任务抽屉入口 -->
    <div class="m-dc-head">
      <button
        type="button"
        class="m-dc-task-pill"
        :class="{ 'is-running': currentTaskIsRunning }"
        @click="tasksSheetOpen = true"
      >
        <span class="m-dc-dot" aria-hidden="true" />
        <span class="m-num">{{ taskBadgeText }}</span>
      </button>

      <button
        type="button"
        class="m-dc-workflow-link"
        @click="router.push('/m/collection-workflows')"
      >
        采集流程 →
      </button>
    </div>

    <!-- 单行市场渠道胶囊 -->
    <div class="m-dc-markets m-scroll-x" role="tablist" aria-label="采集市场频道">
      <button
        v-for="item in DATA_COLLECT_MARKETS"
        :key="item.key"
        type="button"
        role="tab"
        class="m-dc-market-pill"
        :class="{ 'is-active': activeMarket === item.key }"
        :aria-selected="activeMarket === item.key"
        @click="activeMarket = item.key"
      >
        {{ item.label }}
      </button>
    </div>

    <!-- 市场频道内容 -->
    <MobileCollectAShareTab
      v-if="activeMarket === 'ashare'"
      :current-task-is-running="currentTaskIsRunning"
      @started="refreshAll"
    />
    <MobileCollectRealtimeTab
      v-else-if="activeMarket === 'ashare_realtime'"
      market="CN"
      :current-task-is-running="currentTaskIsRunning"
      @started="refreshAll"
    />
    <MobileCollectHKTab
      v-else-if="activeMarket === 'hkshare'"
      :current-task-is-running="currentTaskIsRunning"
      @started="refreshAll"
    />
    <MobileCollectRealtimeTab
      v-else-if="activeMarket === 'hkshare_realtime'"
      market="HK"
      :current-task-is-running="currentTaskIsRunning"
      @started="refreshAll"
    />
    <MobileCollectEtfTab v-else-if="activeMarket === 'etf'" />
    <MobileCollectCalendarTab v-else />

    <!-- 任务状态底部抽屉 -->
    <MobileCollectTasksSheet
      v-model="tasksSheetOpen"
      :tasks="tasks"
      :current-task="currentTask"
      :current-task-is-running="currentTaskIsRunning"
      :loading="tasksLoading"
      :error="tasksError"
      :on-refresh="refreshAll"
      :on-cancel="cancelTask"
    />
  </div>
</template>

<style scoped>
.m-datacollect-page {
  gap: 10px;
  padding-bottom: 20px;
}

.m-dc-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.m-dc-task-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 36px;
  padding: 0 12px;
  border: 1px solid var(--m-border);
  border-radius: var(--m-radius-pill);
  background: var(--m-surface);
  color: var(--m-ink);
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
}

.m-dc-task-pill.is-running {
  border-color: var(--m-warn);
  background: var(--m-warn-soft);
  color: var(--m-warn);
}

.m-dc-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--m-fall);
}

.m-dc-task-pill.is-running .m-dc-dot {
  background: var(--m-warn);
}

.m-dc-workflow-link {
  min-height: 36px;
  padding: 0 10px;
  border: 1px solid var(--m-border);
  border-radius: var(--m-radius-pill);
  background: var(--m-surface);
  color: var(--m-brand);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  white-space: nowrap;
}

.m-dc-markets {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 2px 0;
  white-space: nowrap;
}

.m-dc-market-pill {
  flex-shrink: 0;
  min-height: 38px;
  padding: 0 12px;
  border: 1px solid var(--m-border);
  border-radius: var(--m-radius-pill);
  background: var(--m-surface);
  color: var(--m-muted);
  font-size: 13px;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
  transition: background-color 0.15s ease, border-color 0.15s ease, color 0.15s ease;
}

.m-dc-market-pill.is-active {
  background: var(--m-brand);
  border-color: var(--m-brand);
  color: #ffffff;
  font-weight: 600;
}
</style>
