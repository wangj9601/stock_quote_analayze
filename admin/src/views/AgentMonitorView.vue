<template>
  <div class="p-4 space-y-4">
    <div class="flex flex-wrap items-center justify-between gap-3">
      <div>
        <h1 class="text-2xl font-bold text-gray-900">AI 助手监控</h1>
        <p class="text-sm text-gray-500 mt-1">
          内置投研 Agent（DeepSeek）调用统计、Token 消耗与工具审计日志
        </p>
      </div>
      <div class="flex items-center gap-2">
        <el-select v-model="days" style="width: 120px" @change="loadAll">
          <el-option :value="1" label="近 1 天" />
          <el-option :value="7" label="近 7 天" />
          <el-option :value="30" label="近 30 天" />
        </el-select>
        <el-button type="primary" :loading="loading" @click="loadAll">刷新</el-button>
      </div>
    </div>

    <div class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
      <el-card shadow="never">
        <div class="text-xs text-gray-500">当前模型 / 状态</div>
        <div class="text-lg font-semibold mt-1 flex items-center gap-2">
          <span>{{ stats.model || '-' }}</span>
          <el-tag :type="stats.enabled && stats.configured ? 'success' : 'danger'" size="small">
            {{ stats.enabled && stats.configured ? '已启用' : '未就绪' }}
          </el-tag>
        </div>
      </el-card>
      <el-card shadow="never">
        <div class="text-xs text-gray-500">会话数 / 回复数</div>
        <div class="text-2xl font-bold mt-1">
          {{ stats.conversations }} <span class="text-sm font-normal text-gray-400">/ {{ stats.assistant_messages }}</span>
        </div>
      </el-card>
      <el-card shadow="never">
        <div class="text-xs text-gray-500">Token 消耗（输入 / 输出）</div>
        <div class="text-lg font-bold mt-1">
          {{ stats.prompt_tokens.toLocaleString() }} / {{ stats.completion_tokens.toLocaleString() }}
        </div>
        <div class="text-xs text-gray-400 mt-1">平均耗时 {{ (stats.avg_latency_ms / 1000).toFixed(2) }}s</div>
      </el-card>
      <el-card shadow="never">
        <div class="text-xs text-gray-500">用户反馈（赞 / 踩）</div>
        <div class="text-2xl font-bold mt-1">
          <span class="text-green-600">{{ stats.feedback_up }}</span>
          <span class="text-gray-300 mx-1">/</span>
          <span class="text-red-500">{{ stats.feedback_down }}</span>
        </div>
      </el-card>
    </div>

    <el-card shadow="never">
      <template #header>
        <span class="font-semibold">工具调用分布</span>
      </template>
      <el-table :data="stats.tool_breakdown" size="small" empty-text="暂无调用记录">
        <el-table-column prop="tool_name" label="工具名称" min-width="220" />
        <el-table-column prop="status" label="状态" width="110">
          <template #default="{ row }">
            <el-tag :type="row.status === 'ok' ? 'success' : 'danger'" size="small">
              {{ row.status }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="count" label="调用次数" width="110" />
        <el-table-column prop="avg_duration_ms" label="平均耗时 (ms)" width="140" />
      </el-table>
    </el-card>

    <el-card shadow="never">
      <template #header>
        <div class="flex items-center justify-between">
          <span class="font-semibold">最近工具审计日志</span>
          <div class="flex items-center gap-2">
            <el-input
              v-model="filterTool"
              placeholder="按工具名筛选"
              clearable
              size="small"
              style="width: 180px"
              @clear="loadLogs"
              @keyup.enter="loadLogs"
            />
            <el-select
              v-model="filterStatus"
              placeholder="全部状态"
              clearable
              size="small"
              style="width: 120px"
              @change="loadLogs"
            >
              <el-option value="ok" label="ok" />
              <el-option value="error" label="error" />
              <el-option value="timeout" label="timeout" />
            </el-select>
          </div>
        </div>
      </template>
      <el-table :data="logs" size="small" empty-text="暂无审计日志">
        <el-table-column prop="created_at" label="时间" width="165" />
        <el-table-column prop="user_id" label="用户ID" width="80" />
        <el-table-column prop="tool_name" label="工具名称" min-width="200" />
        <el-table-column prop="status" label="状态" width="90">
          <template #default="{ row }">
            <el-tag :type="row.status === 'ok' ? 'success' : 'danger'" size="small">
              {{ row.status }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="duration_ms" label="耗时(ms)" width="95" />
        <el-table-column label="参数/错误" min-width="260" show-overflow-tooltip>
          <template #default="{ row }">
            <span v-if="row.error_message" class="text-red-600">{{ row.error_message }}</span>
            <span v-else class="text-gray-600">{{ JSON.stringify(row.args_json || {}) }}</span>
          </template>
        </el-table-column>
      </el-table>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { apiService } from '@/services/api'

interface ToolBreakdownItem {
  tool_name: string
  status: string
  count: number
  avg_duration_ms: number
}

interface AgentLogItem {
  id: number
  conversation_id: string
  user_id: number
  tool_name: string
  args_json: Record<string, unknown> | null
  status: string
  duration_ms: number | null
  error_message: string | null
  created_at: string
}

const days = ref(7)
const loading = ref(false)
const filterTool = ref('')
const filterStatus = ref('')
const logs = ref<AgentLogItem[]>([])

const stats = reactive({
  enabled: false,
  configured: false,
  model: '',
  conversations: 0,
  assistant_messages: 0,
  prompt_tokens: 0,
  completion_tokens: 0,
  avg_latency_ms: 0,
  feedback_up: 0,
  feedback_down: 0,
  tool_breakdown: [] as ToolBreakdownItem[],
})

async function loadStats() {
  // apiService.baseURL 已是 /api/admin，这里只能写相对路径，否则会拼成 /api/admin/api/admin/...
  const res = await apiService.get<Record<string, any>>('/agent/stats', { params: { days: days.value } })
  const data = (res && typeof res === 'object' && 'data' in res && res.data) ? res.data : res
  Object.assign(stats, data)
}

async function loadLogs() {
  const params: Record<string, unknown> = { limit: 50 }
  if (filterTool.value.trim()) params.tool_name = filterTool.value.trim()
  if (filterStatus.value) params.status = filterStatus.value
  const res = await apiService.get<AgentLogItem[] | { data?: AgentLogItem[] }>('/agent/logs', { params })
  logs.value = Array.isArray(res) ? res : (Array.isArray(res?.data) ? res.data : [])
}

async function loadAll() {
  loading.value = true
  try {
    await Promise.all([loadStats(), loadLogs()])
  } catch (err: unknown) {
    const msg = err instanceof Error ? err.message : '加载 AI 助手监控数据失败'
    ElMessage.error(msg)
  } finally {
    loading.value = false
  }
}

onMounted(loadAll)
</script>
