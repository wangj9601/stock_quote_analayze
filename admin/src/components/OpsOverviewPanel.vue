<template>
  <div class="ops-overview-panel">
    <div class="ops-notice-strip">
      <span>
        <strong>双端职责说明：</strong>
        日常投研看盘的资金流向、复盘与龙虎榜已收敛至用户站，本页聚焦系统运维与任务排障（原投研标签页暂保留供过渡）。
      </span>
    </div>

    <div class="ops-shortcut-grid">
      <button type="button" class="ops-shortcut-card" @click="go('/datacollect')">
        <span class="ops-sc-code">采-06</span>
        <span class="ops-sc-title">数据采集</span>
      </button>
      <button type="button" class="ops-shortcut-card" @click="go('/collection-workflows')">
        <span class="ops-sc-code">采-07</span>
        <span class="ops-sc-title">采集流程</span>
      </button>
      <button type="button" class="ops-shortcut-card" @click="go('/scheduled-jobs')">
        <span class="ops-sc-code">审-04</span>
        <span class="ops-sc-title">定时任务</span>
      </button>
      <button type="button" class="ops-shortcut-card" @click="go('/monitoring')">
        <span class="ops-sc-code">审-03</span>
        <span class="ops-sc-title">系统监控</span>
      </button>
      <button type="button" class="ops-shortcut-card" @click="go('/env-sync')">
        <span class="ops-sc-code">采-05</span>
        <span class="ops-sc-title">环境同步</span>
      </button>
      <button type="button" class="ops-shortcut-card" @click="go('/access-management')">
        <span class="ops-sc-code">审-01</span>
        <span class="ops-sc-title">用户与权限</span>
      </button>
    </div>

    <el-card class="ops-queue-card" shadow="never">
      <template #header>
        <div class="ops-queue-header">
          <div>
            <span class="ops-queue-title">PostgreSQL 异步任务队列（最近 20 条）</span>
            <span class="ops-queue-meta">
              排队 {{ counts.queued }} · 运行中 {{ counts.running }} · 成功 {{ counts.succeeded }} · 失败 {{ counts.failed }}
            </span>
          </div>
          <div class="ops-queue-actions">
            <el-select v-model="statusFilter" size="small" clearable placeholder="全部状态" style="width: 120px" @change="loadTasks">
              <el-option label="排队中" value="queued" />
              <el-option label="运行中" value="running" />
              <el-option label="已成功" value="succeeded" />
              <el-option label="已失败" value="failed" />
              <el-option label="已取消" value="cancelled" />
            </el-select>
            <el-button size="small" type="primary" :loading="loading" @click="loadTasks">刷新队列</el-button>
          </div>
        </div>
      </template>

      <el-table :data="tasks" size="small" stripe v-loading="loading" empty-text="当前队列暂无异步任务记录">
        <el-table-column prop="task_id" label="任务 ID" min-width="190" show-overflow-tooltip />
        <el-table-column prop="task_type" label="类型" width="140" show-overflow-tooltip />
        <el-table-column label="状态" width="96">
          <template #default="{ row }">
            <el-tag size="small" :type="statusTagType(row.status)">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="进度" width="110">
          <template #default="{ row }">
            <span>{{ row.progress ?? 0 }}%</span>
          </template>
        </el-table-column>
        <el-table-column prop="worker_id" label="执行节点" width="140" show-overflow-tooltip />
        <el-table-column prop="created_at" label="创建时间" width="165" show-overflow-tooltip />
        <el-table-column prop="error_message" label="备注/错误" min-width="160" show-overflow-tooltip />
        <el-table-column label="操作" width="90" align="center">
          <template #default="{ row }">
            <el-button
              v-if="row.status === 'queued'"
              size="small"
              link
              type="danger"
              @click="cancelTask(row.task_id)"
            >
              取消
            </el-button>
            <span v-else class="ops-muted">--</span>
          </template>
        </el-table-column>
      </el-table>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { apiService } from '@/services/api'

interface AsyncTaskItem {
  task_id: string
  task_type: string
  status: string
  progress?: number
  progress_message?: string | null
  worker_id?: string | null
  created_at?: string | null
  error_message?: string | null
}

const router = useRouter()
const loading = ref(false)
const statusFilter = ref<string>('')
const tasks = ref<AsyncTaskItem[]>([])

const counts = computed(() => {
  const c = { queued: 0, running: 0, succeeded: 0, failed: 0 }
  for (const t of tasks.value) {
    if (t.status === 'queued') c.queued++
    else if (t.status === 'running') c.running++
    else if (t.status === 'succeeded') c.succeeded++
    else if (t.status === 'failed') c.failed++
  }
  return c
})

function go(path: string) {
  router.push(path)
}

function statusTagType(st: string): 'info' | 'warning' | 'success' | 'danger' {
  if (st === 'succeeded') return 'success'
  if (st === 'failed') return 'danger'
  if (st === 'running') return 'warning'
  return 'info'
}

async function loadTasks() {
  loading.value = true
  try {
    const params: Record<string, any> = { limit: 20 }
    if (statusFilter.value) params.status = statusFilter.value
    const res: any = await apiService.get('/api/admin/async-tasks', { params })
    tasks.value = Array.isArray(res?.data) ? res.data : []
  } catch (e: any) {
    ElMessage.warning(e?.response?.data?.detail || '获取异步任务队列失败')
  } finally {
    loading.value = false
  }
}

async function cancelTask(taskId: string) {
  try {
    await apiService.post(`/api/admin/async-tasks/${encodeURIComponent(taskId)}/cancel`)
    ElMessage.success('任务已取消')
    await loadTasks()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '取消任务失败')
  }
}

onMounted(() => {
  loadTasks()
})
</script>

<style scoped>
.ops-overview-panel {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.ops-notice-strip {
  padding: 10px 14px;
  background: #ebe7de;
  border-left: 3px solid var(--admin-index, #234e70);
  border-radius: 2px;
  color: var(--admin-ink, #1a2332);
  font-size: 13px;
}

.ops-shortcut-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
  gap: 10px;
}

.ops-shortcut-card {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
  padding: 12px 14px;
  background: #ffffff;
  border: 1px solid #d5d0c5;
  border-radius: 2px;
  cursor: pointer;
  text-align: left;
  transition: border-color 0.15s ease, background-color 0.15s ease;
}

.ops-shortcut-card:hover {
  border-color: var(--admin-index, #234e70);
  background: #f9f7f2;
}

.ops-sc-code {
  font-size: 12px;
  font-weight: 600;
  color: var(--admin-index, #234e70);
}

.ops-sc-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--admin-ink, #1a2332);
}

.ops-queue-card {
  border-radius: 2px;
  border: 1px solid #d5d0c5;
}

.ops-queue-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
}

.ops-queue-title {
  font-weight: 600;
  color: var(--admin-ink, #1a2332);
  margin-right: 12px;
}

.ops-queue-meta {
  font-size: 12px;
  color: var(--admin-ink-muted, #3e4c59);
}

.ops-queue-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.ops-muted {
  color: #8b9aab;
}
</style>
