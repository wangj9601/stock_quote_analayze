<script setup lang="ts">
import { useRoute } from 'vue-router'
import { toMobileAppPath } from '@/utils/viewportRouter'

export interface MobileSubNavTabItem {
  path: string
  label: string
  badge?: string | number
}

interface Props {
  items: MobileSubNavTabItem[]
}

defineProps<Props>()

const route = useRoute()

function splitPathParts(rawPath: string): { pathname: string; search: string; hash: string } {
  let rest = rawPath || '/'
  let hash = ''
  const hashIdx = rest.indexOf('#')
  if (hashIdx !== -1) {
    hash = rest.slice(hashIdx)
    rest = rest.slice(0, hashIdx)
  }

  let search = ''
  const queryIdx = rest.indexOf('?')
  if (queryIdx !== -1) {
    search = rest.slice(queryIdx)
    rest = rest.slice(0, queryIdx)
  }

  return {
    pathname: rest || '/',
    search,
    hash,
  }
}

function resolveMobileTo(rawPath: string): string {
  const { pathname, search, hash } = splitPathParts(rawPath)
  return `${toMobileAppPath(pathname)}${search}${hash}`
}

function isTabActive(rawPath: string): boolean {
  const { pathname, search } = splitPathParts(rawPath)
  const targetPath = toMobileAppPath(pathname)
  if (route.path !== targetPath) return false
  if (!search) return true

  const params = new URLSearchParams(search.slice(1))
  for (const [key, value] of params.entries()) {
    const current = route.query[key]
    const currentVal = Array.isArray(current) ? current[0] : current
    if (String(currentVal ?? '') !== value) return false
  }
  return true
}
</script>

<template>
  <nav class="m-subnav" aria-label="子页面切换">
    <div class="m-subnav-track">
      <router-link
        v-for="item in items"
        :key="item.path"
        :to="resolveMobileTo(item.path)"
        class="m-subnav-tab"
        :class="{ 'is-active': isTabActive(item.path) }"
        :aria-current="isTabActive(item.path) ? 'page' : undefined"
      >
        <span class="m-subnav-tab-inner">
          <span>{{ item.label }}</span>
          <span
            v-if="item.badge !== undefined && item.badge !== ''"
            class="m-subnav-badge"
          >
            {{ item.badge }}
          </span>
        </span>
      </router-link>
    </div>
  </nav>
</template>

<style scoped>
.m-subnav {
  width: 100%;
  max-width: 100%;
  min-height: 44px;
  border-bottom: 1px solid var(--m-divider, #e7e2d9);
  background: var(--m-surface, #ffffff);
}

.m-subnav-track {
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 0 10px;
  overflow-x: auto;
  overflow-y: hidden;
  white-space: nowrap;
  -webkit-overflow-scrolling: touch;
  scrollbar-width: none;
}

.m-subnav-track::-webkit-scrollbar {
  display: none;
}

.m-subnav-tab {
  position: relative;
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 44px;
  min-height: 44px;
  padding: 0 10px;
  color: var(--m-muted, #4b5866);
  text-decoration: none;
  font-size: 14px;
  font-weight: 500;
  transition: color 0.15s ease;
}

.m-subnav-tab-inner {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.m-subnav-tab.is-active {
  color: var(--m-brand, #234e70);
  font-weight: 600;
}

.m-subnav-tab.is-active::after {
  content: '';
  position: absolute;
  left: 10px;
  right: 10px;
  bottom: 0;
  height: 2px;
  border-radius: 2px 2px 0 0;
  background: var(--m-brand, #234e70);
}

.m-subnav-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 18px;
  height: 18px;
  padding: 0 5px;
  border-radius: var(--m-radius-pill, 999px);
  background: var(--m-surface-2, #f7f4ee);
  color: var(--m-muted, #4b5866);
  font-size: 11px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.m-subnav-tab.is-active .m-subnav-badge {
  background: var(--m-brand-soft, rgba(35, 78, 112, 0.1));
  color: var(--m-brand, #234e70);
}
</style>
