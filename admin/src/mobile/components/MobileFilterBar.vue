<script setup lang="ts">
export interface MobileFilterQuickItem {
  value: string
  label: string
}

interface Props {
  quickItems?: MobileFilterQuickItem[]
  modelValue?: string
  filterCount?: number
  showFilterButton?: boolean
}

const props = withDefaults(defineProps<Props>(), {
  quickItems: () => [],
  modelValue: '',
  filterCount: 0,
  showFilterButton: true,
})

const emit = defineEmits<{
  (e: 'update:modelValue', value: string): void
  (e: 'open-filter'): void
}>()

function selectQuickItem(value: string): void {
  if (value !== props.modelValue) {
    emit('update:modelValue', value)
  }
}
</script>

<template>
  <div class="m-filter-bar">
    <div class="m-filter-scroll" role="tablist" aria-label="快捷筛选">
      <button
        v-for="item in quickItems"
        :key="item.value"
        type="button"
        role="tab"
        class="m-filter-pill"
        :class="{ 'is-active': item.value === modelValue }"
        :aria-selected="item.value === modelValue"
        @click="selectQuickItem(item.value)"
      >
        <span class="m-filter-pill-inner">{{ item.label }}</span>
      </button>
      <slot />
    </div>

    <div v-if="showFilterButton" class="m-filter-action-wrap">
      <button
        type="button"
        class="m-filter-btn"
        :class="{ 'has-active': filterCount > 0 }"
        aria-label="打开筛选条件"
        @click="emit('open-filter')"
      >
        <svg
          class="m-filter-icon"
          viewBox="0 0 20 20"
          fill="none"
          aria-hidden="true"
        >
          <path
            d="M3 4.5h14l-5.2 6.1v4.4l-3.6 1.5v-5.9L3 4.5Z"
            stroke="currentColor"
            stroke-width="1.6"
            stroke-linejoin="round"
          />
        </svg>
        <span>筛选</span>
        <span v-if="filterCount > 0" class="m-filter-badge">{{ filterCount }}</span>
      </button>
    </div>
  </div>
</template>

<style scoped>
.m-filter-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  max-width: 100%;
  min-height: 44px;
}

.m-filter-scroll {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 6px;
  overflow-x: auto;
  overflow-y: hidden;
  -webkit-overflow-scrolling: touch;
  scrollbar-width: none;
}

.m-filter-scroll::-webkit-scrollbar {
  display: none;
}

.m-filter-pill {
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 44px;
  min-height: 44px;
  padding: 5px 0;
  border: none;
  background: transparent;
  cursor: pointer;
}

.m-filter-pill-inner {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 34px;
  padding: 0 12px;
  border-radius: var(--m-radius-pill, 999px);
  border: 1px solid var(--m-border, #d8d2c7);
  background: var(--m-surface, #ffffff);
  color: var(--m-muted, #4b5866);
  font-size: 13px;
  font-weight: 500;
  white-space: nowrap;
  transition: background-color 0.15s ease, color 0.15s ease, border-color 0.15s ease;
}

.m-filter-pill.is-active .m-filter-pill-inner {
  background: var(--m-brand, #234e70);
  border-color: var(--m-brand, #234e70);
  color: #ffffff;
  font-weight: 600;
}

.m-filter-action-wrap {
  position: sticky;
  right: 0;
  flex-shrink: 0;
  display: flex;
  align-items: center;
  padding-left: 6px;
  border-left: 1px solid var(--m-divider, #e7e2d9);
  background: var(--m-bg, #f3f1ec);
}

.m-filter-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  min-width: 44px;
  min-height: 44px;
  padding: 0 10px;
  border-radius: var(--m-radius-sm, 6px);
  border: 1px solid var(--m-border, #d8d2c7);
  background: var(--m-surface, #ffffff);
  color: var(--m-ink, #1a2332);
  font-size: 13px;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
}

.m-filter-btn.has-active {
  border-color: var(--m-brand, #234e70);
  background: var(--m-brand-soft, rgba(35, 78, 112, 0.1));
  color: var(--m-brand, #234e70);
}

.m-filter-icon {
  width: 15px;
  height: 15px;
  flex-shrink: 0;
}

.m-filter-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 18px;
  height: 18px;
  padding: 0 5px;
  border-radius: var(--m-radius-pill, 999px);
  background: var(--m-brand, #234e70);
  color: #ffffff;
  font-size: 11px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}
</style>
