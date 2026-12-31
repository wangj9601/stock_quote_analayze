<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import MobileBottomSheet from '@/mobile/components/MobileBottomSheet.vue'
import { gmsApiService, type GMSStrategyVersionStock } from '@/services/gmsApi'
import { stockDetailUrl, stockGmsTraceUrl } from '@/utils/publicStockLinks'

interface Props {
  modelValue: boolean
  versionId?: number
  stock: GMSStrategyVersionStock | null
}

const props = defineProps<Props>()

const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
  (e: 'saved'): void
  (e: 'deleted'): void
}>()

const saving = ref(false)
const deleting = ref(false)

const form = reactive({
  market: 'A' as 'A' | 'HK',
  stock_code: '',
  stock_name: '',
  status: 'active',
  is_verified: false,
  sort_order: 0,
  remark: '',
})

const isEdit = computed(() => Boolean(props.stock?.id))
const title = computed(() =>
  isEdit.value
    ? `编辑观察股 · ${props.stock?.stock_code || ''}`
    : '新增观察股'
)

watch(
  () => [props.modelValue, props.stock] as const,
  ([open, stock]) => {
    if (!open) return
    if (stock) {
      form.market = (stock.market as 'A' | 'HK') || 'A'
      form.stock_code = stock.stock_code != null ? String(stock.stock_code) : ''
      form.stock_name = stock.stock_name || ''
      form.status = stock.status || 'active'
      form.is_verified = Boolean(stock.is_verified)
      form.sort_order = stock.sort_order ?? 0
      form.remark = stock.remark || ''
    } else {
      form.market = 'A'
      form.stock_code = ''
      form.stock_name = ''
      form.status = 'active'
      form.is_verified = false
      form.sort_order = 0
      form.remark = ''
    }
  },
  { immediate: true }
)

async function handleSave(): Promise<void> {
  if (!props.versionId) return
  const code = form.stock_code.trim()
  if (!code) {
    ElMessage.warning('请输入股票代码')
    return
  }
  saving.value = true
  try {
    const payload = {
      market: form.market,
      stock_code: code,
      stock_name: form.stock_name.trim(),
      status: form.status,
      is_verified: form.is_verified,
      sort_order: Number(form.sort_order) || 0,
      remark: form.remark,
    }
    if (props.stock?.id) {
      await gmsApiService.updateStrategyVersionStock(props.stock.id, payload)
    } else {
      await gmsApiService.createStrategyVersionStock({
        version_id: props.versionId,
        ...payload,
      })
    }
    ElMessage.success('观察股保存成功')
    emit('update:modelValue', false)
    emit('saved')
  } catch (e: unknown) {
    ElMessage.error(e instanceof Error ? e.message : '保存失败')
  } finally {
    saving.value = false
  }
}

async function handleDelete(): Promise<void> {
  if (!props.stock?.id) return
  try {
    await ElMessageBox.confirm(`确认删除观察股 ${props.stock.stock_code} 吗？`, '删除确认', {
      type: 'warning',
    })
  } catch {
    return
  }
  deleting.value = true
  try {
    await gmsApiService.deleteStrategyVersionStock(props.stock.id)
    ElMessage.success('已删除')
    emit('update:modelValue', false)
    emit('deleted')
  } catch (e: unknown) {
    ElMessage.error(e instanceof Error ? e.message : '删除失败')
  } finally {
    deleting.value = false
  }
}
</script>

<template>
  <MobileBottomSheet
    :model-value="modelValue"
    :title="title"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <div class="m-ws-form">
      <div v-if="isEdit && stock" class="m-ws-links">
        <a
          class="m-btn m-ws-link"
          :href="stockDetailUrl(stock.stock_code, stock.stock_name)"
          target="_blank"
          rel="noopener"
        >
          个股详情
        </a>
        <a
          class="m-btn m-ws-link"
          :href="stockGmsTraceUrl(stock.stock_code, stock.stock_name)"
          target="_blank"
          rel="noopener"
        >
          GMS 信号历史
        </a>
      </div>

      <div class="m-ws-row">
        <label class="m-field">
          <span>市场</span>
          <select v-model="form.market" class="m-input">
            <option value="A">A股</option>
            <option value="HK">港股</option>
          </select>
        </label>
        <label class="m-field">
          <span>状态</span>
          <select v-model="form.status" class="m-input">
            <option value="active">启用 (active)</option>
            <option value="inactive">停用 (inactive)</option>
          </select>
        </label>
      </div>

      <label class="m-field">
        <span>股票代码</span>
        <input v-model="form.stock_code" class="m-input" placeholder="如 000001 或 00700" />
      </label>

      <label class="m-field">
        <span>股票名称</span>
        <input v-model="form.stock_name" class="m-input" placeholder="可选" />
      </label>

      <div class="m-ws-row">
        <label class="m-field">
          <span>排序权重</span>
          <input v-model.number="form.sort_order" type="number" class="m-input" />
        </label>
        <label class="m-check-box">
          <input v-model="form.is_verified" type="checkbox" />
          <span>已审核</span>
        </label>
      </div>

      <label class="m-field">
        <span>备注</span>
        <textarea v-model="form.remark" rows="3" class="m-textarea" placeholder="观察逻辑或备注" />
      </label>
    </div>

    <template #footer>
      <div class="m-ws-footer" :class="{ 'has-delete': isEdit }">
        <button
          v-if="isEdit"
          type="button"
          class="m-btn m-btn--danger"
          :disabled="deleting || saving"
          @click="handleDelete"
        >
          {{ deleting ? '删除中…' : '删除' }}
        </button>
        <button
          type="button"
          class="m-btn"
          :disabled="saving || deleting"
          @click="emit('update:modelValue', false)"
        >
          取消
        </button>
        <button
          type="button"
          class="m-btn m-btn--primary"
          :disabled="saving || deleting"
          @click="handleSave"
        >
          {{ saving ? '保存中…' : '保存' }}
        </button>
      </div>
    </template>
  </MobileBottomSheet>
</template>

<style scoped>
.m-ws-form {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.m-ws-links {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}

.m-ws-link {
  text-decoration: none;
  box-sizing: border-box;
}

.m-ws-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
  align-items: end;
}

.m-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 13px;
  color: var(--m-muted);
}

.m-input,
.m-textarea {
  width: 100%;
  box-sizing: border-box;
  font-size: 16px;
  border: 1px solid var(--m-border);
  border-radius: var(--m-radius-sm);
  background: var(--m-surface);
  color: var(--m-ink);
}

.m-input {
  min-height: 44px;
  padding: 0 10px;
}

.m-textarea {
  padding: 10px;
  font-family: inherit;
}

.m-check-box {
  display: flex;
  align-items: center;
  gap: 10px;
  min-height: 44px;
  padding: 0 8px;
  border: 1px solid var(--m-border);
  border-radius: var(--m-radius-sm);
  font-size: 14px;
}

.m-check-box input {
  width: 22px;
  height: 22px;
}

.m-ws-footer {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}

.m-ws-footer.has-delete {
  grid-template-columns: 1fr 1fr 1.2fr;
}
</style>
