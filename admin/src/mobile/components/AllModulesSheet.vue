<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessageBox } from 'element-plus'
import MobileBottomSheet from './MobileBottomSheet.vue'
import {
  ADMIN_MENU_SECTIONS,
  getAllAdminMenuEntries,
  searchAdminMenuEntries,
  type AdminMenuEntry,
  type AdminMenuSection,
} from '@/navigation/adminMenu'
import { archiveForPath } from '@/archive/catalog'
import { toDesktopAppPath, toMobileAppPath } from '@/utils/viewportRouter'

interface Props {
  modelValue: boolean
  username?: string
  isDark?: boolean
  autoFocusSearch?: boolean
}

const props = withDefaults(defineProps<Props>(), {
  username: '',
  isDark: false,
  autoFocusSearch: false,
})

const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
  (e: 'toggle-theme'): void
  (e: 'switch-desktop'): void
  (e: 'logout'): void
}>()

const route = useRoute()
const router = useRouter()

const query = ref('')
const searchInputRef = ref<HTMLInputElement | null>(null)

const totalEntries = computed(() => getAllAdminMenuEntries().length)
const sheetTitle = computed(() => `全部功能 (${totalEntries.value})`)
const currentDesktopPath = computed(() => toDesktopAppPath(route.path))

const filteredSections = computed<AdminMenuSection[]>(() => {
  const trimmed = query.value.trim()
  if (!trimmed) return ADMIN_MENU_SECTIONS

  const matched = new Set(searchAdminMenuEntries(trimmed).map((entry) => entry.path))
  return ADMIN_MENU_SECTIONS.map((section) => ({
    ...section,
    items: section.items.filter((item) => matched.has(item.path)),
  })).filter((section) => section.items.length > 0)
})

watch(
  () => props.modelValue,
  async (open) => {
    if (open) {
      query.value = ''
      if (props.autoFocusSearch) {
        await nextTick()
        searchInputRef.value?.focus()
      }
    }
  }
)

function closeSheet(): void {
  emit('update:modelValue', false)
}

function isCurrentEntry(entry: AdminMenuEntry): boolean {
  return currentDesktopPath.value === entry.path || route.path === toMobileAppPath(entry.path)
}

function getArchiveCode(path: string): string {
  return archiveForPath(path).code
}

function handleNavigate(entry: AdminMenuEntry): void {
  closeSheet()
  const target = toMobileAppPath(entry.path)
  if (route.path !== target) {
    void router.push(target)
  }
}

async function handleLogoutClick(): Promise<void> {
  try {
    await ElMessageBox.confirm('确定要退出当前登录吗？', '退出确认', {
      confirmButtonText: '确定退出',
      cancelButtonText: '取消',
      type: 'warning',
    })
    closeSheet()
    emit('logout')
  } catch {
    // 用户取消退出
  }
}
</script>

<template>
  <MobileBottomSheet
    :model-value="modelValue"
    :title="sheetTitle"
    :full-height="true"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <div class="m-all-search-wrap">
      <input
        ref="searchInputRef"
        v-model="query"
        type="search"
        class="m-all-search-input"
        placeholder="搜索功能名称、路径或档案短码..."
        aria-label="搜索全部管理功能"
      />
      <button
        v-if="query"
        type="button"
        class="m-all-search-clear"
        aria-label="清空搜索"
        @click="query = ''"
      >
        &times;
      </button>
    </div>

    <div v-if="filteredSections.length === 0" class="m-all-empty">
      未找到匹配「{{ query.trim() }}」的功能模块
    </div>

    <div v-else class="m-all-sections">
      <section
        v-for="section in filteredSections"
        :key="section.group"
        class="m-all-section"
      >
        <header class="m-all-section-head">
          <h3 class="m-all-section-title">{{ section.name }}</h3>
          <span class="m-all-section-count">{{ section.items.length }}</span>
        </header>

        <div class="m-all-grid">
          <button
            v-for="entry in section.items"
            :key="entry.path"
            type="button"
            class="m-all-entry"
            :class="{ 'is-current': isCurrentEntry(entry) }"
            :aria-current="isCurrentEntry(entry) ? 'page' : undefined"
            @click="handleNavigate(entry)"
          >
            <span class="m-all-entry-name">{{ entry.name }}</span>
            <span class="m-all-entry-code">{{ getArchiveCode(entry.path) }}</span>
          </button>
        </div>
      </section>
    </div>

    <template #footer>
      <div class="m-all-footer">
        <div class="m-all-user">
          <span class="m-all-user-label">当前账号</span>
          <span class="m-all-user-name">{{ username || '管理员' }}</span>
        </div>

        <div class="m-all-actions">
          <button
            type="button"
            class="m-all-action-btn"
            @click="emit('toggle-theme')"
          >
            {{ isDark ? '切换浅色' : '切换深色' }}
          </button>

          <button
            type="button"
            class="m-all-action-btn"
            @click="emit('switch-desktop')"
          >
            切换桌面版
          </button>

          <button
            type="button"
            class="m-all-action-btn is-danger"
            @click="handleLogoutClick"
          >
            退出登录
          </button>
        </div>
      </div>
    </template>
  </MobileBottomSheet>
</template>

<style scoped>
.m-all-search-wrap {
  position: sticky;
  top: 0;
  z-index: 2;
  display: flex;
  align-items: center;
  margin-bottom: 12px;
  background: var(--m-surface, #ffffff);
  padding-bottom: 6px;
}

.m-all-search-input {
  width: 100%;
  min-height: 44px;
  padding: 0 44px 0 12px;
  border-radius: var(--m-radius-sm, 6px);
  border: 1px solid var(--m-border, #d8d2c7);
  background: var(--m-surface-2, #f7f4ee);
  color: var(--m-ink, #1a2332);
  font-size: 16px;
  line-height: 1.4;
  outline: none;
}

.m-all-search-input:focus {
  border-color: var(--m-brand, #234e70);
  background: var(--m-surface, #ffffff);
}

.m-all-search-clear {
  position: absolute;
  right: 0;
  top: 0;
  min-width: 44px;
  min-height: 44px;
  border: none;
  background: transparent;
  color: var(--m-muted, #4b5866);
  font-size: 20px;
  line-height: 1;
  cursor: pointer;
}

.m-all-empty {
  padding: 32px 12px;
  text-align: center;
  font-size: 14px;
  color: var(--m-muted, #4b5866);
}

.m-all-sections {
  display: flex;
  flex-direction: column;
  gap: 16px;
  padding-bottom: 8px;
}

.m-all-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
}

.m-all-section-title {
  margin: 0;
  font-size: 13px;
  font-weight: 700;
  color: var(--m-muted, #4b5866);
  letter-spacing: 0.04em;
}

.m-all-section-count {
  font-size: 12px;
  color: var(--m-muted, #4b5866);
  font-variant-numeric: tabular-nums;
}

.m-all-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.m-all-entry {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  justify-content: center;
  gap: 4px;
  min-width: 0;
  min-height: 54px;
  padding: 8px 10px;
  border-radius: var(--m-radius-sm, 6px);
  border: 1px solid var(--m-border, #d8d2c7);
  background: var(--m-surface-2, #f7f4ee);
  color: var(--m-ink, #1a2332);
  text-align: left;
  cursor: pointer;
  transition: border-color 0.15s ease, background-color 0.15s ease;
}

.m-all-entry:active {
  background: var(--m-brand-soft, rgba(35, 78, 112, 0.1));
}

.m-all-entry.is-current {
  border-color: var(--m-brand, #234e70);
  background: var(--m-brand-soft, rgba(35, 78, 112, 0.1));
}

.m-all-entry-name {
  width: 100%;
  font-size: 13px;
  font-weight: 600;
  line-height: 1.3;
  color: var(--m-ink, #1a2332);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.m-all-entry.is-current .m-all-entry-name {
  color: var(--m-brand, #234e70);
}

.m-all-entry-code {
  display: inline-flex;
  align-items: center;
  padding: 1px 6px;
  border-radius: 4px;
  background: var(--m-accent-soft, rgba(215, 181, 109, 0.2));
  color: var(--m-muted, #4b5866);
  font-size: 11px;
  font-weight: 600;
  line-height: 1.3;
  font-variant-numeric: tabular-nums;
}

.m-all-entry.is-current .m-all-entry-code {
  background: var(--m-brand, #234e70);
  color: #ffffff;
}

.m-all-footer {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.m-all-user {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 13px;
}

.m-all-user-label {
  color: var(--m-muted, #4b5866);
}

.m-all-user-name {
  font-weight: 600;
  color: var(--m-ink, #1a2332);
}

.m-all-actions {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}

.m-all-action-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 44px;
  min-height: 44px;
  padding: 0 8px;
  border-radius: var(--m-radius-sm, 6px);
  border: 1px solid var(--m-border, #d8d2c7);
  background: var(--m-surface-2, #f7f4ee);
  color: var(--m-ink, #1a2332);
  font-size: 13px;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
}

.m-all-action-btn.is-danger {
  border-color: var(--m-rise, #c23b3b);
  background: var(--m-rise-soft, rgba(194, 59, 59, 0.12));
  color: var(--m-rise, #c23b3b);
}
</style>
