<script setup lang="ts">
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  extractCollectErrorMessage,
  formatCollectTime,
  getTaskStatusText,
  getTaskStatusType,
  type CollectTask,
  type CurrentCollectTask,
} from '@/composables/useDataCollect'
import MobileBottomSheet from '@/mobile/components/MobileBottomSheet.vue'

interface Props {
  modelValue: boolean
  tasks: CollectTask[]
  currentTask: CurrentCollectTask | null
  currentTaskIsRunning: boolean
  loading: boolean
  error?: string
  onRefresh: () => Promise<void>
  onCancel: (taskId: string) => Promise<void>
}

const props = defineProps<Props>()

const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
}>()

async function handleCancel(taskId: string): Promise<void> {
  try {
    await ElMessageBox.confirm('确定要取消这个任务吗？', '确认取消', {
      confirmButtonText: '确定',
      cancelButtonText: '取消',
      type: 'warning',
    })
  } catch {
    return
  }

  try {
    await props.onCancel(taskId)
    ElMessage.success('任务已取消')
  } catch (err: unknown) {
    ElMessage.error(extractCollectErrorMessage(err, '取消任务失败'))
  }
}
</script>

<template>
  <MobileBottomSheet
    :model-value="modelValue"
    title="采集任务状态"
    full-height
    @update:model-value="emit('update:modelValue', $event)"
  >
    <div class="m-tasks-wrap">
      <div class="m-tasks-top">
        <span class="m-tasks-summary">
          共 {{ tasks.length }} 条任务
        </span>
        <button
          type="button"
          class="m-btn m-tasks-refresh"
          :disabled="loading"
          @click="onRefresh()"
        >
          {{ loading ? '刷新中...' : '刷新状态' }}
        </button>
      </div>

      <div v-if="currentTaskIsRunning && currentTask" class="m-running-alert">
        <strong>当前有任务正在运行</strong>
        <span class="m-num">ID: {{ currentTask.task_id }}</span>
        <span class="m-num">开始: {{ formatCollectTime(currentTask.start_time) }}</span>
      </div>

      <div v-if="error" class="m-tasks-error" role="alert">
        <span class="m-tasks-error-text">{{ error }}</span>
        <button
          type="button"
          class="m-btn m-tasks-retry-btn"
          :disabled="loading"
          @click="onRefresh()"
        >
          {{ loading ? '重试中...' : '重试' }}
        </button>
      </div>

      <div v-if="tasks.length === 0 && !error" class="m-tasks-empty">
        暂无采集任务记录
      </div>

      <div v-else-if="tasks.length > 0" class="m-tasks-list">
        <article v-for="task in tasks" :key="task.task_id" class="m-task-card">
          <div class="m-task-head">
            <div class="m-task-id-wrap">
              <strong class="m-task-id m-code">任务 {{ task.task_id }}</strong>
              <span class="m-task-time m-num">
                {{ formatCollectTime(task.start_time) }} -
                {{ task.end_time ? formatCollectTime(task.end_time) : '进行中' }}
              </span>
            </div>
            <el-tag :type="getTaskStatusType(task.status)" size="small">
              {{ getTaskStatusText(task.status) }}
            </el-tag>
          </div>

          <div v-if="task.status === 'running'" class="m-task-progress">
            <div class="m-task-progress-head m-num">
              <span>执行进度</span>
              <span>{{ task.progress ?? 0 }}%</span>
            </div>
            <div class="m-progress-track">
              <div class="m-progress-fill" :style="{ width: `${task.progress ?? 0}%` }" />
            </div>
          </div>

          <div class="m-task-metrics m-num">
            <div class="m-metric">
              <span class="m-metric-lbl">总股票/已处理</span>
              <span class="m-metric-val">{{ task.processed_stocks ?? 0 }} / {{ task.total_stocks ?? 0 }}</span>
            </div>
            <div class="m-metric">
              <span class="m-metric-lbl">成功</span>
              <span class="m-metric-val m-tone-fall">{{ task.success_count ?? 0 }}</span>
            </div>
            <div class="m-metric">
              <span class="m-metric-lbl">失败</span>
              <span class="m-metric-val m-tone-rise">{{ task.failed_count ?? 0 }}</span>
            </div>
            <div class="m-metric">
              <span class="m-metric-lbl">新增数据</span>
              <span class="m-metric-val m-tone-brand">{{ task.collected_count ?? 0 }}</span>
            </div>
          </div>

          <div v-if="task.error_message" class="m-task-error">
            {{ task.error_message }}
          </div>

          <details v-if="task.failed_details && task.failed_details.length > 0" class="m-task-details">
            <summary>失败详情（{{ task.failed_details.length }} 条）</summary>
            <ul>
              <li v-for="(detail, idx) in task.failed_details" :key="idx">{{ detail }}</li>
            </ul>
          </details>

          <div v-if="task.status === 'running'" class="m-task-actions">
            <button
              type="button"
              class="m-btn m-btn--danger m-task-cancel-btn"
              @click="handleCancel(task.task_id)"
            >
              取消任务
            </button>
          </div>
        </article>
      </div>
    </div>
  </MobileBottomSheet>
</template>

<style scoped>
.m-tasks-wrap {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.m-tasks-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.m-tasks-summary {
  font-size: 13px;
  color: var(--m-muted);
}

.m-tasks-refresh {
  min-height: 38px;
  padding: 0 12px;
  font-size: 13px;
}

.m-running-alert {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 10px 12px;
  border-radius: var(--m-radius-sm);
  background: var(--m-warn-soft);
  color: var(--m-warn);
  font-size: 12px;
}

.m-tasks-error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid var(--m-rise);
  border-radius: var(--m-radius-sm);
  background: var(--m-rise-soft);
  color: var(--m-rise);
  font-size: 13px;
}

.m-tasks-error-text {
  flex: 1 1 auto;
  min-width: 0;
  word-break: break-word;
}

.m-tasks-retry-btn {
  flex-shrink: 0;
  min-height: 36px;
  padding: 0 12px;
  border-color: var(--m-rise);
  color: var(--m-rise);
  font-size: 13px;
  font-weight: 600;
}

.m-tasks-empty {
  text-align: center;
  padding: 28px 12px;
  color: var(--m-muted);
  font-size: 13px;
}

.m-tasks-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.m-task-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px;
  border: 1px solid var(--m-border);
  border-radius: var(--m-radius-md);
  background: var(--m-surface-2);
}

.m-task-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.m-task-id-wrap {
  min-width: 0;
  flex: 1 1 auto;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.m-task-id {
  font-size: 13px;
  color: var(--m-ink);
  word-break: break-all;
}

.m-task-time {
  font-size: 11px;
  color: var(--m-muted);
}

.m-task-progress {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.m-task-progress-head {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  color: var(--m-muted);
}

.m-progress-track {
  width: 100%;
  height: 6px;
  border-radius: 999px;
  background: var(--m-divider);
  overflow: hidden;
}

.m-progress-fill {
  height: 100%;
  border-radius: 999px;
  background: var(--m-brand);
  transition: width 0.2s ease;
}

.m-task-metrics {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px;
}

.m-metric {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 6px 8px;
  border-radius: var(--m-radius-sm);
  background: var(--m-surface);
  font-size: 12px;
}

.m-metric-lbl {
  color: var(--m-muted);
}

.m-metric-val {
  font-weight: 600;
  color: var(--m-ink);
}

.m-task-error {
  padding: 8px 10px;
  border-radius: var(--m-radius-sm);
  background: var(--m-rise-soft);
  color: var(--m-rise);
  font-size: 12px;
  line-height: 1.4;
  word-break: break-word;
}

.m-task-details {
  font-size: 12px;
  color: var(--m-muted);
}

.m-task-details summary {
  cursor: pointer;
  color: var(--m-brand);
  font-weight: 600;
}

.m-task-details ul {
  margin: 6px 0 0;
  padding-left: 16px;
  max-height: 140px;
  overflow-y: auto;
}

.m-task-actions {
  display: flex;
  justify-content: flex-end;
}

.m-task-cancel-btn {
  min-height: 38px;
  font-size: 13px;
}
</style>
