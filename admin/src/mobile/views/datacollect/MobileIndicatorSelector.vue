<script setup lang="ts">
import { computed } from 'vue'
import {
  DATA_COLLECT_INDICATOR_KEYS,
  DATA_COLLECT_INDICATORS,
} from '@/composables/useDataCollect'

interface Props {
  modelValue: string[]
  title?: string
  hint?: string
}

const props = withDefaults(defineProps<Props>(), {
  title: '指标数据生成',
  hint: '选择需要同时生成的技术指标数据',
})

const emit = defineEmits<{
  (e: 'update:modelValue', value: string[]): void
}>()

const selectedSet = computed(() => new Set(Array.isArray(props.modelValue) ? props.modelValue : []))
const isAllSelected = computed(
  () => selectedSet.value.size === DATA_COLLECT_INDICATOR_KEYS.length
)

function toggleAll(): void {
  if (isAllSelected.value) {
    emit('update:modelValue', [])
  } else {
    emit('update:modelValue', [...DATA_COLLECT_INDICATOR_KEYS])
  }
}

function toggleKey(key: string): void {
  const next = new Set(selectedSet.value)
  if (next.has(key)) {
    next.delete(key)
  } else {
    next.add(key)
  }
  emit('update:modelValue', Array.from(next))
}
</script>

<template>
  <div class="m-ind-block">
    <div class="m-ind-head">
      <span class="m-field-label">{{ title }}</span>
      <button
        type="button"
        class="m-ind-select-all"
        @click="toggleAll"
      >
        {{ isAllSelected ? '取消全选' : '全选指标' }}（{{ selectedSet.size }}/{{ DATA_COLLECT_INDICATOR_KEYS.length }}）
      </button>
    </div>

    <div class="m-ind-grid" role="group" :aria-label="title">
      <button
        v-for="item in DATA_COLLECT_INDICATORS"
        :key="item.key"
        type="button"
        class="m-ind-chip"
        :class="{ 'is-selected': selectedSet.has(item.key) }"
        :aria-pressed="selectedSet.has(item.key)"
        @click="toggleKey(item.key)"
      >
        <span class="m-ind-check" aria-hidden="true">
          {{ selectedSet.has(item.key) ? '✓' : '' }}
        </span>
        <span class="m-ind-label">{{ item.label }}</span>
      </button>
    </div>

    <p v-if="hint" class="m-field-hint">{{ hint }}</p>
  </div>
</template>

<style scoped>
.m-ind-block {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.m-ind-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.m-field-label {
  font-size: 13px;
  font-weight: 600;
  color: var(--m-ink);
}

.m-ind-select-all {
  min-height: 32px;
  padding: 2px 10px;
  border: 1px solid var(--m-border);
  border-radius: var(--m-radius-pill);
  background: var(--m-surface-2);
  color: var(--m-brand);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.m-ind-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.m-ind-chip {
  display: flex;
  align-items: center;
  gap: 6px;
  min-height: 44px;
  padding: 6px 10px;
  border: 1px solid var(--m-border);
  border-radius: var(--m-radius-sm);
  background: var(--m-surface-2);
  color: var(--m-ink);
  font-size: 13px;
  text-align: left;
  cursor: pointer;
  transition: border-color 0.15s ease, background-color 0.15s ease;
}

.m-ind-chip.is-selected {
  border-color: var(--m-brand);
  background: var(--m-brand-soft);
  color: var(--m-brand);
  font-weight: 600;
}

.m-ind-check {
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 16px;
  height: 16px;
  border-radius: 4px;
  border: 1px solid var(--m-border);
  background: var(--m-surface);
  font-size: 11px;
  line-height: 1;
}

.m-ind-chip.is-selected .m-ind-check {
  border-color: var(--m-brand);
  background: var(--m-brand);
  color: #ffffff;
}

.m-ind-label {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.m-field-hint {
  margin: 0;
  font-size: 12px;
  color: var(--m-muted);
  line-height: 1.4;
}
</style>
