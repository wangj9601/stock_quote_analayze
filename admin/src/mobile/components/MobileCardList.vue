<script setup lang="ts">
import { computed } from 'vue'

interface Props {
  loading?: boolean
  empty?: boolean
  emptyText?: string
  error?: string
  page?: number
  pageSize?: number
  total?: number
}

const props = withDefaults(defineProps<Props>(), {
  loading: false,
  empty: false,
  emptyText: '暂无数据',
  error: '',
  page: 1,
  pageSize: 20,
  total: 0,
})

const emit = defineEmits<{
  (e: 'retry'): void
  (e: 'page-change', nextPage: number): void
}>()

const totalPages = computed(() => {
  const safeSize = Math.max(1, props.pageSize)
  return Math.max(1, Math.ceil(Math.max(0, props.total) / safeSize))
})

const showPagination = computed(() => {
  return !props.loading && !props.error && props.total > props.pageSize
})

function goToPage(nextPage: number): void {
  if (nextPage < 1 || nextPage > totalPages.value || nextPage === props.page) return
  emit('page-change', nextPage)
}
</script>

<template>
  <div class="m-card-list">
    <div v-if="loading" class="m-card-list-stack" aria-busy="true" aria-label="加载中">
      <div v-for="idx in 3" :key="`card-sk-${idx}`" class="m-card-sk">
        <div class="m-card-sk-line is-title" />
        <div class="m-card-sk-line is-sub" />
        <div class="m-card-sk-line is-meta" />
      </div>
    </div>

    <div v-else-if="error" class="m-card-state is-error" role="alert">
      <p class="m-card-state-title">加载失败</p>
      <p class="m-card-state-desc">{{ error }}</p>
      <button type="button" class="m-card-retry-btn" @click="emit('retry')">
        重新加载
      </button>
    </div>

    <div v-else-if="empty" class="m-card-state">
      <p class="m-card-state-desc">{{ emptyText }}</p>
    </div>

    <div v-else class="m-card-list-stack">
      <slot />
    </div>

    <nav
      v-if="showPagination"
      class="m-card-pager"
      aria-label="分页导航"
    >
      <button
        type="button"
        class="m-pager-btn"
        :disabled="page <= 1"
        @click="goToPage(page - 1)"
      >
        上一页
      </button>

      <div class="m-pager-info">
        <span class="m-pager-pages">{{ page }} / {{ totalPages }}</span>
        <span class="m-pager-total">({{ total }})</span>
      </div>

      <button
        type="button"
        class="m-pager-btn"
        :disabled="page >= totalPages"
        @click="goToPage(page + 1)"
      >
        下一页
      </button>
    </nav>
  </div>
</template>

<style scoped>
.m-card-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  width: 100%;
}

.m-card-list-stack {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.m-card-sk {
  padding: 14px 12px;
  border-radius: var(--m-radius-md, 10px);
  border: 1px solid var(--m-border, #d8d2c7);
  background: var(--m-surface, #ffffff);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

@keyframes m-card-shimmer {
  0% {
    background-position: 200% 0;
  }
  100% {
    background-position: -200% 0;
  }
}

.m-card-sk-line {
  height: 14px;
  border-radius: 4px;
  background: linear-gradient(
    90deg,
    var(--m-skeleton-from, #e7e2d9) 25%,
    var(--m-skeleton-to, #f5f2eb) 50%,
    var(--m-skeleton-from, #e7e2d9) 75%
  );
  background-size: 200% 100%;
  animation: m-card-shimmer 1.4s ease-in-out infinite;
}

.m-card-sk-line.is-title {
  width: 58%;
  height: 16px;
}

.m-card-sk-line.is-sub {
  width: 86%;
}

.m-card-sk-line.is-meta {
  width: 42%;
  height: 12px;
}

.m-card-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 28px 16px;
  border-radius: var(--m-radius-md, 10px);
  border: 1px dashed var(--m-border, #d8d2c7);
  background: var(--m-surface, #ffffff);
  text-align: center;
}

.m-card-state.is-error {
  border-style: solid;
  border-color: var(--m-rise, #c23b3b);
  background: var(--m-rise-soft, rgba(194, 59, 59, 0.12));
}

.m-card-state-title {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  color: var(--m-rise, #c23b3b);
}

.m-card-state-desc {
  margin: 0;
  font-size: 13px;
  line-height: 1.5;
  color: var(--m-muted, #4b5866);
  word-break: break-word;
}

.m-card-state.is-error .m-card-state-desc {
  color: var(--m-ink, #1a2332);
}

.m-card-retry-btn {
  margin-top: 4px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 108px;
  min-height: 44px;
  padding: 0 16px;
  border-radius: var(--m-radius-sm, 6px);
  border: 1px solid var(--m-brand, #234e70);
  background: var(--m-brand, #234e70);
  color: #ffffff;
  font-size: 14px;
  font-weight: 500;
  cursor: pointer;
}

.m-card-pager {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding-top: 4px;
}

.m-pager-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 80px;
  min-height: 44px;
  padding: 0 14px;
  border-radius: var(--m-radius-sm, 6px);
  border: 1px solid var(--m-border, #d8d2c7);
  background: var(--m-surface, #ffffff);
  color: var(--m-ink, #1a2332);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
}

.m-pager-btn:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.m-pager-info {
  display: inline-flex;
  align-items: baseline;
  gap: 4px;
  font-size: 13px;
  color: var(--m-ink, #1a2332);
  font-variant-numeric: tabular-nums;
  font-feature-settings: "tnum" 1;
}

.m-pager-pages {
  font-weight: 600;
}

.m-pager-total {
  font-size: 12px;
  color: var(--m-muted, #4b5866);
}

@media (prefers-reduced-motion: reduce) {
  .m-card-sk-line {
    animation: none;
  }
}
</style>
