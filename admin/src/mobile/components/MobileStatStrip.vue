<script setup lang="ts">
import { computed } from 'vue'

export type MobileStatTone = 'neutral' | 'rise' | 'fall' | 'brand' | 'warn'

export interface MobileStatItem {
  key: string
  label: string
  value: string | number
  hint?: string
  tone?: MobileStatTone
  active?: boolean
  clickable?: boolean
}

interface Props {
  items: MobileStatItem[]
  loading?: boolean
  columns?: 2 | 4
}

const props = withDefaults(defineProps<Props>(), {
  loading: false,
  columns: 2,
})

const emit = defineEmits<{
  (e: 'select', key: string): void
}>()

const skeletonCount = computed(() => {
  if (props.items.length > 0) return props.items.length
  return props.columns
})

function isItemInteractive(item: MobileStatItem): boolean {
  return item.clickable !== false
}

function handleSelect(item: MobileStatItem): void {
  if (!isItemInteractive(item)) return
  emit('select', item.key)
}
</script>

<template>
  <div
    class="m-stat-strip"
    :class="columns === 4 ? 'is-cols-4' : 'is-cols-2'"
  >
    <template v-if="loading">
      <div
        v-for="idx in skeletonCount"
        :key="`sk-${idx}`"
        class="m-stat-card m-stat-skeleton"
        aria-hidden="true"
      >
        <div class="m-sk-bar m-sk-label" />
        <div class="m-sk-bar m-sk-value" />
      </div>
    </template>

    <template v-else>
      <component
        :is="isItemInteractive(item) ? 'button' : 'div'"
        v-for="item in items"
        :key="item.key"
        :type="isItemInteractive(item) ? 'button' : undefined"
        class="m-stat-card"
        :class="[
          `tone-${item.tone ?? 'neutral'}`,
          { 'is-active': Boolean(item.active), 'is-clickable': isItemInteractive(item) },
        ]"
        :aria-pressed="isItemInteractive(item) ? Boolean(item.active) : undefined"
        @click="handleSelect(item)"
      >
        <span class="m-stat-label">{{ item.label }}</span>
        <span class="m-stat-value">{{ item.value }}</span>
        <span v-if="item.hint" class="m-stat-hint">{{ item.hint }}</span>
      </component>
    </template>
  </div>
</template>

<style scoped>
.m-stat-strip {
  display: grid;
  gap: 8px;
  width: 100%;
}

.m-stat-strip.is-cols-2 {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

.m-stat-strip.is-cols-4 {
  grid-template-columns: repeat(4, minmax(0, 1fr));
}

@media (max-width: 340px) {
  .m-stat-strip.is-cols-4 {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

.m-stat-card {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  justify-content: center;
  gap: 4px;
  min-width: 0;
  min-height: 62px;
  padding: 10px 12px;
  border-radius: var(--m-radius-md, 10px);
  border: 1px solid var(--m-border, #d8d2c7);
  background: var(--m-surface, #ffffff);
  color: var(--m-ink, #1a2332);
  text-align: left;
  box-shadow: var(--m-shadow-sm, 0 1px 3px rgba(26, 35, 50, 0.08));
  transition: border-color 0.15s ease, background-color 0.15s ease;
}

.m-stat-strip.is-cols-4 .m-stat-card {
  padding: 8px 8px;
  min-height: 58px;
}

.m-stat-card.is-clickable {
  cursor: pointer;
}

.m-stat-card.is-clickable:active {
  background: var(--m-surface-2, #f7f4ee);
}

.m-stat-card.is-active {
  border-color: var(--m-brand, #234e70);
  background: var(--m-brand-soft, rgba(35, 78, 112, 0.1));
}

.m-stat-label {
  width: 100%;
  font-size: 12px;
  line-height: 1.25;
  color: var(--m-muted, #4b5866);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.m-stat-value {
  width: 100%;
  font-size: 18px;
  font-weight: 700;
  line-height: 1.2;
  font-variant-numeric: tabular-nums;
  font-feature-settings: "tnum" 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.m-stat-strip.is-cols-4 .m-stat-value {
  font-size: 15px;
}

.m-stat-hint {
  width: 100%;
  font-size: 11px;
  line-height: 1.25;
  color: var(--m-muted, #4b5866);
  font-variant-numeric: tabular-nums;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.m-stat-card.tone-neutral .m-stat-value {
  color: var(--m-ink, #1a2332);
}

.m-stat-card.tone-rise .m-stat-value {
  color: var(--m-rise, #c23b3b);
}

.m-stat-card.tone-fall .m-stat-value {
  color: var(--m-fall, #2f9e6b);
}

.m-stat-card.tone-brand .m-stat-value {
  color: var(--m-brand, #234e70);
}

.m-stat-card.tone-warn .m-stat-value {
  color: var(--m-warn, #c97a16);
}

@keyframes m-stat-shimmer {
  0% {
    background-position: 200% 0;
  }
  100% {
    background-position: -200% 0;
  }
}

.m-sk-bar {
  border-radius: 4px;
  background: linear-gradient(
    90deg,
    var(--m-skeleton-from, #e7e2d9) 25%,
    var(--m-skeleton-to, #f5f2eb) 50%,
    var(--m-skeleton-from, #e7e2d9) 75%
  );
  background-size: 200% 100%;
  animation: m-stat-shimmer 1.4s ease-in-out infinite;
}

.m-sk-label {
  width: 56%;
  height: 12px;
}

.m-sk-value {
  width: 72%;
  height: 20px;
  margin-top: 4px;
}

@media (prefers-reduced-motion: reduce) {
  .m-sk-bar {
    animation: none;
  }
}
</style>
