<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { permissionsService, type PermissionTreeNode } from '@/services/roles.service'
import MobileCardList from '@/mobile/components/MobileCardList.vue'

interface FlattenedChild {
  node: PermissionTreeNode
  depth: number
}

const loading = ref(false)
const syncing = ref(false)
const error = ref('')
const tree = ref<PermissionTreeNode[]>([])
const keyword = ref('')
const collapsedCodes = ref<Record<string, boolean>>({})

function matchesKeyword(node: PermissionTreeNode, kw: string): boolean {
  const lower = kw.toLowerCase()
  return (
    node.name.toLowerCase().includes(lower) ||
    node.code.toLowerCase().includes(lower) ||
    (node.channel_code ? node.channel_code.toLowerCase().includes(lower) : false)
  )
}

function filterTreeNodes(nodes: PermissionTreeNode[], kw: string): PermissionTreeNode[] {
  if (!kw) return nodes
  const result: PermissionTreeNode[] = []
  for (const node of nodes) {
    const filteredChildren = node.children ? filterTreeNodes(node.children, kw) : []
    if (matchesKeyword(node, kw) || filteredChildren.length > 0) {
      result.push({
        ...node,
        children: filteredChildren,
      })
    }
  }
  return result
}

function flattenChildren(children: PermissionTreeNode[] | undefined, depth = 0): FlattenedChild[] {
  if (!children?.length) return []
  const out: FlattenedChild[] = []
  for (const child of children) {
    out.push({ node: child, depth })
    if (child.children?.length) {
      out.push(...flattenChildren(child.children, depth + 1))
    }
  }
  return out
}

const filteredGroups = computed(() => {
  const kw = keyword.value.trim()
  return filterTreeNodes(tree.value, kw)
})

function isExpanded(code: string): boolean {
  if (keyword.value.trim()) return true
  return !collapsedCodes.value[code]
}

function toggleGroup(code: string): void {
  collapsedCodes.value = {
    ...collapsedCodes.value,
    [code]: isExpanded(code),
  }
}

async function loadTree(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    const resp = await permissionsService.getTree()
    tree.value = resp.tree || []
  } catch (e: any) {
    error.value =
      e?.response?.data?.detail ||
      e?.message ||
      '加载权限树失败，请确认后端 /api/admin/permissions 路由可用'
    tree.value = []
  } finally {
    loading.value = false
  }
}

async function syncRegistry(): Promise<void> {
  syncing.value = true
  try {
    const result = await permissionsService.sync()
    ElMessage.success(`同步完成：新增 ${result.created}，更新 ${result.updated}`)
    await loadTree()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '同步失败')
  } finally {
    syncing.value = false
  }
}

onMounted(() => {
  void loadTree()
})
</script>

<template>
  <div class="m-perms-pane">
    <div class="m-perms-toolbar">
      <div class="m-search-wrap">
        <input
          v-model="keyword"
          type="search"
          class="m-input"
          placeholder="搜索权限名称或编码"
        />
        <button
          v-if="keyword"
          type="button"
          class="m-clear-btn"
          aria-label="清除搜索"
          @click="keyword = ''"
        >
          &times;
        </button>
      </div>
      <button
        type="button"
        class="m-btn m-btn--primary"
        :disabled="syncing"
        @click="syncRegistry"
      >
        {{ syncing ? '同步中...' : '从注册表同步' }}
      </button>
    </div>

    <MobileCardList
      :loading="loading"
      :error="error"
      :empty="filteredGroups.length === 0"
      empty-text="暂无匹配的权限资源"
      @retry="loadTree"
    >
      <article v-for="group in filteredGroups" :key="group.code" class="m-card m-perm-group">
        <button
          type="button"
          class="m-perm-header"
          :aria-expanded="isExpanded(group.code)"
          @click="toggleGroup(group.code)"
        >
          <div class="m-perm-header-main">
            <span class="m-perm-group-name">{{ group.name }}</span>
            <span class="m-perm-code m-code">{{ group.code }}</span>
          </div>
          <div class="m-perm-header-right">
            <span class="m-perm-count m-num">
              {{ flattenChildren(group.children).length }} 项
            </span>
            <span class="m-perm-chevron" :class="{ 'is-open': isExpanded(group.code) }">
              ▾
            </span>
          </div>
        </button>

        <div v-if="isExpanded(group.code)" class="m-perm-body">
          <p v-if="!group.children?.length" class="m-perm-empty">无子权限项</p>
          <div
            v-for="item in flattenChildren(group.children)"
            :key="item.node.code"
            class="m-perm-item"
            :style="{ paddingLeft: `${10 + item.depth * 14}px` }"
          >
            <div class="m-perm-item-main">
              <span class="m-perm-item-name">{{ item.node.name }}</span>
              <span class="m-perm-item-code m-code">{{ item.node.code }}</span>
            </div>
            <el-tag v-if="item.node.channel_code" size="small" effect="plain">
              {{ item.node.channel_code }}
            </el-tag>
          </div>
        </div>
      </article>
    </MobileCardList>
  </div>
</template>

<style scoped>
.m-perms-pane {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.m-perms-toolbar {
  display: flex;
  gap: 8px;
  align-items: center;
}

.m-search-wrap {
  position: relative;
  flex: 1 1 auto;
  min-width: 0;
}

.m-input {
  width: 100%;
  min-height: 44px;
  padding: 8px 36px 8px 12px;
  border-radius: var(--m-radius-sm);
  border: 1px solid var(--m-border);
  background: var(--m-surface);
  color: var(--m-ink);
  font-size: 16px;
  box-sizing: border-box;
}

.m-clear-btn {
  position: absolute;
  right: 0;
  top: 0;
  width: 44px;
  height: 44px;
  border: none;
  background: transparent;
  color: var(--m-muted);
  font-size: 20px;
  cursor: pointer;
}

.m-perm-group {
  padding: 0;
  overflow: hidden;
}

.m-perm-header {
  width: 100%;
  min-height: 52px;
  padding: 10px 12px;
  border: none;
  background: transparent;
  color: var(--m-ink);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  text-align: left;
  cursor: pointer;
}

.m-perm-header-main {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.m-perm-group-name {
  font-size: 15px;
  font-weight: 600;
  color: var(--m-ink);
}

.m-perm-code {
  font-size: 12px;
  color: var(--m-muted);
  word-break: break-all;
}

.m-perm-header-right {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}

.m-perm-count {
  font-size: 12px;
  color: var(--m-muted);
}

.m-perm-chevron {
  display: inline-block;
  font-size: 14px;
  color: var(--m-muted);
  transform: rotate(-90deg);
  transition: transform 0.15s ease;
}

.m-perm-chevron.is-open {
  transform: rotate(0deg);
}

.m-perm-body {
  border-top: 1px solid var(--m-divider);
  background: var(--m-surface-2);
  padding: 6px 8px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.m-perm-empty {
  margin: 4px 6px;
  font-size: 12px;
  color: var(--m-muted);
}

.m-perm-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 10px;
  border-radius: var(--m-radius-sm);
  background: var(--m-surface);
  border: 1px solid var(--m-divider);
}

.m-perm-item-main {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.m-perm-item-name {
  font-size: 13px;
  font-weight: 500;
  color: var(--m-ink);
}

.m-perm-item-code {
  font-size: 11px;
  color: var(--m-muted);
  word-break: break-all;
}
</style>
