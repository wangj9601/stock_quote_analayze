<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { rolesService, type FrontendRole } from '@/services/roles.service'
import MobileBottomSheet from '@/mobile/components/MobileBottomSheet.vue'
import MobileCardList from '@/mobile/components/MobileCardList.vue'

const router = useRouter()

const loading = ref(false)
const error = ref('')
const saving = ref(false)
const roles = ref<FrontendRole[]>([])

const sheetOpen = ref(false)
const editingRole = ref<FrontendRole | null>(null)
const form = reactive({
  code: '',
  name: '',
  description: '',
})

function formatTime(raw?: string): string {
  if (!raw) return '—'
  return raw.replace('T', ' ').slice(0, 19)
}

async function loadRoles(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    roles.value = await rolesService.listRoles()
  } catch (e: any) {
    error.value = e?.response?.data?.detail || e?.message || '加载角色列表失败'
    roles.value = []
  } finally {
    loading.value = false
  }
}

function openCreate(): void {
  editingRole.value = null
  form.code = ''
  form.name = ''
  form.description = ''
  sheetOpen.value = true
}

function openEdit(role: FrontendRole): void {
  editingRole.value = role
  form.code = role.code
  form.name = role.name
  form.description = role.description || ''
  sheetOpen.value = true
}

async function saveRole(): Promise<void> {
  if (!editingRole.value && !form.code.trim()) {
    ElMessage.warning('请输入角色 Code')
    return
  }
  if (!form.name.trim()) {
    ElMessage.warning('请输入角色名称')
    return
  }
  saving.value = true
  try {
    if (editingRole.value) {
      await rolesService.updateRole(editingRole.value.id, {
        name: form.name.trim(),
        description: form.description.trim(),
      })
      ElMessage.success('更新成功')
    } else {
      await rolesService.createRole({
        code: form.code.trim(),
        name: form.name.trim(),
        description: form.description.trim(),
      })
      ElMessage.success('创建成功')
    }
    sheetOpen.value = false
    await loadRoles()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '保存失败')
  } finally {
    saving.value = false
  }
}

async function removeRole(role: FrontendRole): Promise<void> {
  if (role.is_system) return
  try {
    await ElMessageBox.confirm(`确定删除角色「${role.name}」吗？此操作不可恢复。`, '删除角色确认', {
      type: 'warning',
      confirmButtonText: '确认删除',
      cancelButtonText: '取消',
    })
  } catch {
    return
  }
  try {
    await rolesService.deleteRole(role.id)
    ElMessage.success('角色已删除')
    await loadRoles()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '删除角色失败')
  }
}

function goPermissions(role: FrontendRole): void {
  void router.push(`/m/roles/${role.id}/permissions`)
}

onMounted(() => {
  void loadRoles()
})
</script>

<template>
  <div class="m-roles-pane">
    <div class="m-pane-toolbar">
      <button type="button" class="m-btn m-btn--primary m-grow-btn" @click="openCreate">
        + 新建角色
      </button>
      <button type="button" class="m-btn" :disabled="loading" @click="loadRoles">
        刷新
      </button>
    </div>

    <MobileCardList
      :loading="loading"
      :error="error"
      :empty="roles.length === 0"
      empty-text="暂无角色数据"
      @retry="loadRoles"
    >
      <article v-for="role in roles" :key="role.id" class="m-card m-role-card">
        <div class="m-role-top">
          <div class="m-role-title-wrap">
            <span class="m-role-name">{{ role.name }}</span>
            <span class="m-role-code m-code">{{ role.code }}</span>
          </div>
          <el-tag :type="role.is_system ? 'info' : 'success'" size="small">
            {{ role.is_system ? '系统内置' : '自定义' }}
          </el-tag>
        </div>

        <p class="m-role-desc">{{ role.description || '暂无描述' }}</p>

        <div class="m-role-meta">
          <span>创建于 <span class="m-num">{{ formatTime(role.created_at) }}</span></span>
        </div>

        <div class="m-role-actions">
          <button type="button" class="m-action-btn is-brand" @click="goPermissions(role)">
            配置权限
          </button>
          <button type="button" class="m-action-btn" @click="openEdit(role)">
            编辑
          </button>
          <button
            type="button"
            class="m-action-btn is-danger"
            :disabled="role.is_system"
            @click="removeRole(role)"
          >
            {{ role.is_system ? '内置不可删' : '删除' }}
          </button>
        </div>
      </article>
    </MobileCardList>

    <MobileBottomSheet v-model="sheetOpen" :title="editingRole ? '编辑角色' : '新建角色'">
      <div class="m-sheet-form">
        <label v-if="!editingRole" class="m-field">
          <span class="m-field-label">角色 Code *</span>
          <input
            v-model="form.code"
            type="text"
            class="m-input"
            placeholder="例如 vip"
            autocomplete="off"
          />
        </label>
        <label class="m-field">
          <span class="m-field-label">名称 *</span>
          <input v-model="form.name" type="text" class="m-input" placeholder="请输入角色名称" />
        </label>
        <label class="m-field">
          <span class="m-field-label">描述</span>
          <textarea
            v-model="form.description"
            rows="3"
            class="m-input m-textarea"
            placeholder="角色用途说明（可选）"
          />
        </label>
      </div>
      <template #footer>
        <div class="m-sheet-footer-row">
          <button type="button" class="m-btn" @click="sheetOpen = false">取消</button>
          <button type="button" class="m-btn m-btn--primary" :disabled="saving" @click="saveRole">
            {{ saving ? '保存中...' : '保存' }}
          </button>
        </div>
      </template>
    </MobileBottomSheet>
  </div>
</template>

<style scoped>
.m-roles-pane {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.m-pane-toolbar {
  display: flex;
  gap: 8px;
}

.m-grow-btn {
  flex: 1 1 auto;
}

.m-role-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.m-role-top {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.m-role-title-wrap {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 6px;
  min-width: 0;
}

.m-role-name {
  font-size: 15px;
  font-weight: 600;
  color: var(--m-ink);
}

.m-role-code {
  font-size: 12px;
  color: var(--m-muted);
  padding: 1px 6px;
  border-radius: var(--m-radius-sm);
  background: var(--m-surface-2);
}

.m-role-desc {
  margin: 0;
  font-size: 13px;
  color: var(--m-muted);
  line-height: 1.45;
}

.m-role-meta {
  font-size: 12px;
  color: var(--m-muted);
}

.m-role-actions {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 6px;
  padding-top: 6px;
  border-top: 1px solid var(--m-divider);
}

.m-action-btn {
  min-height: 44px;
  min-width: 44px;
  padding: 0 8px;
  border-radius: var(--m-radius-sm);
  border: 1px solid var(--m-border);
  background: var(--m-surface-2);
  color: var(--m-ink);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
}

.m-action-btn:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.m-action-btn.is-brand {
  border-color: var(--m-brand);
  background: var(--m-brand-soft);
  color: var(--m-brand);
}

.m-action-btn.is-danger {
  border-color: var(--m-rise);
  background: var(--m-rise-soft);
  color: var(--m-rise);
}

.m-sheet-form {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.m-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.m-field-label {
  font-size: 13px;
  font-weight: 500;
  color: var(--m-muted);
}

.m-input {
  width: 100%;
  min-height: 44px;
  padding: 8px 12px;
  border-radius: var(--m-radius-sm);
  border: 1px solid var(--m-border);
  background: var(--m-surface);
  color: var(--m-ink);
  font-size: 16px;
  box-sizing: border-box;
}

.m-textarea {
  min-height: 84px;
  resize: vertical;
}

.m-sheet-footer-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}
</style>
