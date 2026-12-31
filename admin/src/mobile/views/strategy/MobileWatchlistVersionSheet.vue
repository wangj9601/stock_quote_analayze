<script setup lang="ts">
import { reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import MobileBottomSheet from '@/mobile/components/MobileBottomSheet.vue'
import {
  gmsApiService,
  type GMSPenaltyRule,
  type GMSPenaltyRuleType,
  type GMSScoringMechanism,
} from '@/services/gmsApi'

interface Props {
  modelValue: boolean
  scoringMechanisms: GMSScoringMechanism[]
  penaltyRuleTypes: GMSPenaltyRuleType[]
}

const props = defineProps<Props>()

const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
  (e: 'created'): void
}>()

const saving = ref(false)
const form = reactive({
  strategy_code: 'GMS',
  version_name: '',
  version_no: 1,
  description: '',
  is_active: true,
  scoring_mechanism: 'tiered_dual_max',
  penalty_rules: [] as GMSPenaltyRule[],
})

watch(
  () => props.modelValue,
  (open) => {
    if (!open) return
    form.strategy_code = 'GMS'
    form.version_name = ''
    form.version_no = 1
    form.description = ''
    form.is_active = true
    form.scoring_mechanism = 'tiered_dual_max'
    form.penalty_rules = []
  }
)

function onMechanismChange(): void {
  if (form.scoring_mechanism === 'tiered_dual_penalty') {
    const base = props.penaltyRuleTypes.length
      ? props.penaltyRuleTypes
      : [
          { id: 'close_below_ma60', label: '收盘低于 MA60', default_points: 10 },
          {
            id: 'observation_range_amplitude',
            label: '观察周期振幅过大',
            default_points: 10,
            default_amplitude_threshold_pct: 0.3,
          },
        ]
    form.penalty_rules = base.map((t) => ({
      id: t.id,
      label: t.label,
      enabled: true,
      points: t.default_points ?? 10,
      ...(t.id === 'observation_range_amplitude'
        ? { amplitude_threshold_pct: t.default_amplitude_threshold_pct ?? 0.3 }
        : {}),
    }))
  } else {
    form.penalty_rules = []
  }
}

async function handleSave(): Promise<void> {
  if (!form.strategy_code.trim() || !form.version_name.trim()) {
    ElMessage.warning('请填写策略编码与版本名称')
    return
  }
  saving.value = true
  try {
    await gmsApiService.createStrategyVersion({
      strategy_code: form.strategy_code.trim(),
      version_name: form.version_name.trim(),
      version_no: Number(form.version_no) || 1,
      description: form.description,
      is_active: form.is_active,
      created_by: 'admin',
      auto_create_config: true,
      scoring_mechanism: form.scoring_mechanism,
      penalty_rules: form.penalty_rules,
    })
    ElMessage.success('版本保存成功')
    emit('update:modelValue', false)
    emit('created')
  } catch (e: unknown) {
    ElMessage.error(e instanceof Error ? e.message : '保存失败')
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <MobileBottomSheet
    :model-value="modelValue"
    title="新增 GMS 策略版本"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <div class="m-wv-form">
      <div class="m-wv-row">
        <label class="m-field">
          <span>策略编码</span>
          <input v-model="form.strategy_code" class="m-input" placeholder="GMS" />
        </label>
        <label class="m-field">
          <span>版本序号</span>
          <input v-model.number="form.version_no" type="number" min="1" class="m-input" />
        </label>
      </div>

      <label class="m-field">
        <span>版本名称</span>
        <input v-model="form.version_name" class="m-input" placeholder="输入版本名称" />
      </label>

      <label class="m-field">
        <span>打分机制</span>
        <select v-model="form.scoring_mechanism" class="m-input" @change="onMechanismChange">
          <option v-for="m in scoringMechanisms" :key="m.id" :value="m.id">
            {{ m.label }}
          </option>
        </select>
      </label>

      <div v-if="form.scoring_mechanism === 'tiered_dual_penalty' && form.penalty_rules.length" class="m-wv-rules">
        <div v-for="r in form.penalty_rules" :key="r.id" class="m-wv-rule-item">
          <label class="m-wv-check">
            <input v-model="r.enabled" type="checkbox" />
            <span>{{ r.label || r.id }}</span>
          </label>
          <input v-model.number="r.points" type="number" min="1" max="100" class="m-input m-wv-pts" />
        </div>
      </div>

      <label class="m-wv-check-box">
        <input v-model="form.is_active" type="checkbox" />
        <span>立即启用该版本</span>
      </label>

      <label class="m-field">
        <span>版本描述</span>
        <textarea v-model="form.description" rows="3" class="m-textarea" placeholder="可选" />
      </label>
    </div>

    <template #footer>
      <div class="m-wv-footer">
        <button type="button" class="m-btn" :disabled="saving" @click="emit('update:modelValue', false)">
          取消
        </button>
        <button type="button" class="m-btn m-btn--primary" :disabled="saving" @click="handleSave">
          {{ saving ? '保存中…' : '创建版本' }}
        </button>
      </div>
    </template>
  </MobileBottomSheet>
</template>

<style scoped>
.m-wv-form {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.m-wv-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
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

.m-wv-rules {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px;
  border: 1px solid var(--m-border);
  border-radius: var(--m-radius-sm);
  background: var(--m-surface-2);
}

.m-wv-rule-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.m-wv-check,
.m-wv-check-box {
  display: flex;
  align-items: center;
  gap: 10px;
  min-height: 44px;
  font-size: 14px;
}

.m-wv-check input,
.m-wv-check-box input {
  width: 22px;
  height: 22px;
  flex-shrink: 0;
}

.m-wv-pts {
  width: 84px;
  flex-shrink: 0;
}

.m-wv-footer {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}
</style>
