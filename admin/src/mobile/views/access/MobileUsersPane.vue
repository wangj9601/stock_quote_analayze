<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { usersService } from '@/services/users.service'
import { rolesService, type FrontendRole } from '@/services/roles.service'
import type { CreateUserRequest, UpdateUserRequest, User } from '@/types/users.types'
import MobileBottomSheet from '@/mobile/components/MobileBottomSheet.vue'
import MobileCardList from '@/mobile/components/MobileCardList.vue'
import MobileFilterBar, { type MobileFilterQuickItem } from '@/mobile/components/MobileFilterBar.vue'
import MobileStatStrip, { type MobileStatItem } from '@/mobile/components/MobileStatStrip.vue'

const STATUS_QUICK_ITEMS: MobileFilterQuickItem[] = [
  { value: '', label: '全部' },
  { value: 'active', label: '活跃' },
  { value: 'disabled', label: '禁用' },
  { value: 'suspended', label: '暂停' },
]

const PAGE_SIZE = 20

const router = useRouter()

const loading = ref(false)
const error = ref('')
const saving = ref(false)
const users = ref<User[]>([])
const roles = ref<FrontendRole[]>([])
const total = ref(0)
const page = ref(1)

const stats = reactive({
  total: 0,
  active: 0,
  disabled: 0,
  suspended: 0,
})

const keyword = ref('')
const statusFilter = ref('')
const roleFilter = ref('')

const filterSheetOpen = ref(false)
const draftFilter = reactive({
  keyword: '',
  status: '',
  role: '',
})

const createSheetOpen = ref(false)
const createForm = reactive<CreateUserRequest>({
  username: '',
  email: '',
  password: '',
  role_id: undefined,
})

const editSheetOpen = ref(false)
const editingUser = ref<User | null>(null)
const editForm = reactive<UpdateUserRequest & { username: string }>({
  username: '',
  email: '',
  role_id: undefined,
  status: 'active',
  wechat_userid: '',
})

const pwdSheetOpen = ref(false)
const pwdTargetUser = ref<User | null>(null)
const newPassword = ref('')

const statItems = computed<MobileStatItem[]>(() => [
  { key: 'total', label: '总用户', value: stats.total, tone: 'brand', clickable: false },
  {
    key: 'active',
    label: '活跃',
    value: stats.active,
    tone: 'fall',
    active: statusFilter.value === 'active',
    clickable: true,
  },
  {
    key: 'disabled',
    label: '禁用',
    value: stats.disabled,
    tone: stats.disabled > 0 ? 'rise' : 'neutral',
    active: statusFilter.value === 'disabled',
    clickable: true,
  },
  {
    key: 'suspended',
    label: '暂停',
    value: stats.suspended,
    tone: stats.suspended > 0 ? 'warn' : 'neutral',
    active: statusFilter.value === 'suspended',
    clickable: true,
  },
])

const activeFilterCount = computed(() => {
  let count = 0
  if (keyword.value.trim()) count += 1
  if (statusFilter.value) count += 1
  if (roleFilter.value) count += 1
  return count
})

const hasLocalFilter = computed(() => Boolean(statusFilter.value || roleFilter.value))

const visibleUsers = computed(() => {
  return users.value.filter((u) => {
    if (statusFilter.value && u.status !== statusFilter.value) return false
    if (roleFilter.value && u.role !== roleFilter.value) return false
    return true
  })
})

const pagedUsers = computed(() => {
  if (!hasLocalFilter.value) return visibleUsers.value
  const start = (page.value - 1) * PAGE_SIZE
  return visibleUsers.value.slice(start, start + PAGE_SIZE)
})

const effectiveTotal = computed(() => {
  return hasLocalFilter.value ? visibleUsers.value.length : total.value
})

function formatTime(raw?: string | null): string {
  if (!raw) return '—'
  return raw.replace('T', ' ').slice(0, 19)
}

function getRoleName(roleCode: string, roleId?: number | null): string {
  if (roleId != null) {
    const found = roles.value.find((r) => r.id === roleId)
    if (found) return found.name
  }
  const fallback: Record<string, string> = {
    admin: '前台管理员',
    standard: '标准用户',
    user: '标准用户',
    guest: '访客',
  }
  return fallback[roleCode] || roleCode || '未知角色'
}

function getStatusText(status: string): string {
  if (status === 'active') return '活跃'
  if (status === 'disabled' || status === 'inactive') return '禁用'
  if (status === 'suspended') return '暂停'
  return status
}

function getStatusTagType(status: string): 'success' | 'danger' | 'warning' | 'info' {
  if (status === 'active') return 'success'
  if (status === 'disabled' || status === 'inactive') return 'danger'
  if (status === 'suspended') return 'warning'
  return 'info'
}

async function loadRoles(): Promise<void> {
  try {
    roles.value = await rolesService.listRoles()
  } catch {
    // 角色名称可回退显示，不阻塞用户列表
  }
}

async function loadStats(): Promise<void> {
  try {
    const s = await usersService.getUserStats()
    stats.total = s.total
    stats.active = s.active
    stats.disabled = s.disabled
    stats.suspended = s.suspended
  } catch {
    // 统计接口失败时不覆盖已有数据
  }
}

async function loadUsers(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    const reqPage = hasLocalFilter.value ? 1 : page.value
    const reqSize = hasLocalFilter.value ? 500 : PAGE_SIZE
    const res = await usersService.getUsers(reqPage, reqSize, keyword.value.trim() || undefined)
    users.value = Array.isArray(res.data) ? res.data : []
    total.value = res.total ?? users.value.length
  } catch (e: any) {
    error.value = e?.response?.data?.detail || e?.message || '加载用户列表失败'
    users.value = []
    total.value = 0
  } finally {
    loading.value = false
  }
}

async function refreshAll(): Promise<void> {
  await Promise.all([loadRoles(), loadStats(), loadUsers()])
}

function handleStatSelect(key: string): void {
  if (key !== 'active' && key !== 'disabled' && key !== 'suspended') return
  statusFilter.value = statusFilter.value === key ? '' : key
  page.value = 1
  void loadUsers()
}

function handleQuickStatusChange(nextStatus: string): void {
  statusFilter.value = nextStatus
  page.value = 1
  void loadUsers()
}

function openFilterSheet(): void {
  draftFilter.keyword = keyword.value
  draftFilter.status = statusFilter.value
  draftFilter.role = roleFilter.value
  filterSheetOpen.value = true
}

function applyFilter(): void {
  keyword.value = draftFilter.keyword
  statusFilter.value = draftFilter.status
  roleFilter.value = draftFilter.role
  filterSheetOpen.value = false
  page.value = 1
  void loadUsers()
}

function resetFilter(): void {
  draftFilter.keyword = ''
  draftFilter.status = ''
  draftFilter.role = ''
  keyword.value = ''
  statusFilter.value = ''
  roleFilter.value = ''
  filterSheetOpen.value = false
  page.value = 1
  void loadUsers()
}

function handlePageChange(nextPage: number): void {
  page.value = nextPage
  if (!hasLocalFilter.value) {
    void loadUsers()
  }
}

function openCreateSheet(): void {
  const defaultRole = roles.value.find((r) => r.code === 'standard') ?? roles.value[0]
  createForm.username = ''
  createForm.email = ''
  createForm.password = ''
  createForm.role_id = defaultRole?.id
  createSheetOpen.value = true
}

async function submitCreate(): Promise<void> {
  if (!createForm.username.trim() || createForm.username.trim().length < 3) {
    ElMessage.warning('用户名至少需要 3 个字符')
    return
  }
  if (!createForm.email.trim()) {
    ElMessage.warning('请输入邮箱地址')
    return
  }
  if (!createForm.password || createForm.password.length < 6) {
    ElMessage.warning('密码长度不能少于 6 位')
    return
  }
  saving.value = true
  try {
    await usersService.createUser({
      username: createForm.username.trim(),
      email: createForm.email.trim(),
      password: createForm.password,
      role_id: createForm.role_id,
    })
    ElMessage.success('用户创建成功')
    createSheetOpen.value = false
    await refreshAll()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '创建用户失败')
  } finally {
    saving.value = false
  }
}

function openEditSheet(user: User): void {
  editingUser.value = user
  editForm.username = user.username
  editForm.email = user.email
  editForm.role_id = user.role_id ?? roles.value.find((r) => r.code === user.role)?.id
  editForm.status = user.status === 'active' || user.status === 'suspended' ? user.status : 'disabled'
  editForm.wechat_userid = user.wechat_userid ?? ''
  editSheetOpen.value = true
}

async function submitEdit(): Promise<void> {
  if (!editingUser.value) return
  if (!editForm.email?.trim()) {
    ElMessage.warning('请输入邮箱地址')
    return
  }
  saving.value = true
  try {
    await usersService.updateUser(editingUser.value.id, {
      email: editForm.email.trim(),
      role_id: editForm.role_id,
      status: editForm.status,
      wechat_userid: editForm.wechat_userid?.trim() || '',
    })
    ElMessage.success('用户信息更新成功')
    editSheetOpen.value = false
    await refreshAll()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '更新用户失败')
  } finally {
    saving.value = false
  }
}

async function toggleUserStatus(user: User): Promise<void> {
  const isActive = user.status === 'active'
  const nextStatus = isActive ? 'disabled' : 'active'
  const actionText = isActive ? '禁用' : '启用'
  try {
    await ElMessageBox.confirm(
      `确认${actionText}用户「${user.username}」吗？${isActive ? '禁用后该用户将无法登录。' : ''}`,
      `${actionText}确认`,
      { type: 'warning', confirmButtonText: `确认${actionText}`, cancelButtonText: '取消' }
    )
  } catch {
    return
  }

  try {
    await usersService.updateUserStatus(user.id, nextStatus)
    ElMessage.success(`已${actionText}用户`)
    await refreshAll()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || `${actionText}失败`)
  }
}

async function handleDeleteUser(user: User): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确定要删除用户「${user.username}」吗？此操作不可恢复。`,
      '确认删除',
      { type: 'warning', confirmButtonText: '确认删除', cancelButtonText: '取消' }
    )
  } catch {
    return
  }

  try {
    await usersService.deleteUser(user.id)
    ElMessage.success('用户删除成功')
    await refreshAll()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '删除用户失败')
  }
}

function openPasswordSheet(user: User): void {
  pwdTargetUser.value = user
  newPassword.value = ''
  pwdSheetOpen.value = true
}

async function submitChangePassword(): Promise<void> {
  if (!pwdTargetUser.value) return
  if (!newPassword.value || newPassword.value.length < 6) {
    ElMessage.warning('新密码长度不能少于 6 位')
    return
  }
  saving.value = true
  try {
    await usersService.changePassword(pwdTargetUser.value.id, newPassword.value)
    ElMessage.success('密码修改成功')
    pwdSheetOpen.value = false
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '修改密码失败')
  } finally {
    saving.value = false
  }
}

async function handleResetPassword(user: User): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确认将用户「${user.username}」的密码重置为默认密码？`,
      '初始化密码',
      { type: 'warning', confirmButtonText: '确认重置', cancelButtonText: '取消' }
    )
  } catch {
    return
  }

  try {
    const res = await usersService.resetPassword(user.id)
    ElMessage.success(res.default ? `密码已重置为 ${res.default}` : '密码已重置为默认值')
    pwdSheetOpen.value = false
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '重置密码失败')
  }
}

function goUserPermissions(user: User): void {
  void router.push({
    path: `/m/users/${user.id}/permissions`,
    query: { username: user.username },
  })
}

onMounted(() => {
  void refreshAll()
})
</script>

<template>
  <div class="m-access-pane">
    <MobileStatStrip
      :items="statItems"
      :columns="4"
      @select="handleStatSelect"
    />

    <div class="m-pane-toolbar">
      <button type="button" class="m-btn m-btn--primary m-grow-btn" @click="openCreateSheet">
        + 新建用户
      </button>
      <button type="button" class="m-btn" :disabled="loading" @click="refreshAll">
        刷新
      </button>
    </div>

    <MobileFilterBar
      :quick-items="STATUS_QUICK_ITEMS"
      :model-value="statusFilter"
      :filter-count="activeFilterCount"
      @update:model-value="handleQuickStatusChange"
      @open-filter="openFilterSheet"
    />

    <MobileCardList
      :loading="loading"
      :error="error"
      :empty="pagedUsers.length === 0"
      empty-text="暂无符合条件的用户"
      :page="page"
      :page-size="PAGE_SIZE"
      :total="effectiveTotal"
      @retry="loadUsers"
      @page-change="handlePageChange"
    >
      <article v-for="user in pagedUsers" :key="user.id" class="m-card m-user-card">
        <div class="m-user-top">
          <div class="m-user-ident">
            <span class="m-user-name">{{ user.username }}</span>
            <span class="m-user-id m-num">#{{ user.id }}</span>
          </div>
          <div class="m-user-badges">
            <el-tag size="small" effect="plain">
              {{ getRoleName(user.role, user.role_id) }}
            </el-tag>
            <el-tag :type="getStatusTagType(user.status)" size="small">
              {{ getStatusText(user.status) }}
            </el-tag>
          </div>
        </div>

        <p class="m-user-email">{{ user.email || '—' }}</p>

        <div class="m-user-meta">
          <span>创建 <span class="m-num">{{ formatTime(user.created_at) }}</span></span>
          <span v-if="user.wechat_userid">企微 {{ user.wechat_userid }}</span>
        </div>

        <div class="m-user-actions">
          <button
            type="button"
            class="m-action-btn"
            :class="user.status === 'active' ? 'is-warn' : 'is-safe'"
            @click="toggleUserStatus(user)"
          >
            {{ user.status === 'active' ? '禁用' : '启用' }}
          </button>
          <button type="button" class="m-action-btn" @click="openEditSheet(user)">
            编辑
          </button>
          <button type="button" class="m-action-btn is-brand" @click="goUserPermissions(user)">
            配置权限
          </button>
          <button type="button" class="m-action-btn is-danger" @click="handleDeleteUser(user)">
            删除
          </button>
        </div>
      </article>
    </MobileCardList>

    <!-- 筛选抽屉 -->
    <MobileBottomSheet v-model="filterSheetOpen" title="筛选用户">
      <div class="m-sheet-form">
        <label class="m-field">
          <span class="m-field-label">关键词（用户名 / 邮箱）</span>
          <input
            v-model="draftFilter.keyword"
            type="text"
            class="m-input"
            placeholder="输入用户名或邮箱搜索"
          />
        </label>
        <label class="m-field">
          <span class="m-field-label">状态</span>
          <select v-model="draftFilter.status" class="m-input">
            <option value="">全部状态</option>
            <option value="active">活跃</option>
            <option value="disabled">禁用</option>
            <option value="suspended">暂停</option>
          </select>
        </label>
        <label class="m-field">
          <span class="m-field-label">角色</span>
          <select v-model="draftFilter.role" class="m-input">
            <option value="">全部角色</option>
            <option v-for="r in roles" :key="r.id" :value="r.code">
              {{ r.name }} ({{ r.code }})
            </option>
          </select>
        </label>
      </div>
      <template #footer>
        <div class="m-sheet-footer-row">
          <button type="button" class="m-btn" @click="resetFilter">重置</button>
          <button type="button" class="m-btn m-btn--primary" @click="applyFilter">应用筛选</button>
        </div>
      </template>
    </MobileBottomSheet>

    <!-- 新建用户 -->
    <MobileBottomSheet v-model="createSheetOpen" title="新建用户">
      <div class="m-sheet-form">
        <label class="m-field">
          <span class="m-field-label">用户名 *</span>
          <input
            v-model="createForm.username"
            type="text"
            class="m-input"
            placeholder="3-20 个字符"
            autocomplete="off"
          />
        </label>
        <label class="m-field">
          <span class="m-field-label">邮箱 *</span>
          <input
            v-model="createForm.email"
            type="email"
            class="m-input"
            placeholder="请输入邮箱地址"
          />
        </label>
        <label class="m-field">
          <span class="m-field-label">初始密码 *</span>
          <input
            v-model="createForm.password"
            type="password"
            class="m-input"
            placeholder="至少 6 位字符"
            autocomplete="new-password"
          />
        </label>
        <label class="m-field">
          <span class="m-field-label">角色</span>
          <select v-model="createForm.role_id" class="m-input">
            <option v-for="r in roles" :key="r.id" :value="r.id">
              {{ r.name }}
            </option>
          </select>
        </label>
      </div>
      <template #footer>
        <div class="m-sheet-footer-row">
          <button type="button" class="m-btn" @click="createSheetOpen = false">取消</button>
          <button type="button" class="m-btn m-btn--primary" :disabled="saving" @click="submitCreate">
            {{ saving ? '提交中...' : '确定创建' }}
          </button>
        </div>
      </template>
    </MobileBottomSheet>

    <!-- 编辑用户 -->
    <MobileBottomSheet v-model="editSheetOpen" title="编辑用户">
      <div class="m-sheet-form">
        <label class="m-field">
          <span class="m-field-label">用户名</span>
          <input :value="editForm.username" type="text" class="m-input" disabled />
        </label>
        <label class="m-field">
          <span class="m-field-label">邮箱 *</span>
          <input v-model="editForm.email" type="email" class="m-input" placeholder="请输入邮箱地址" />
        </label>
        <label class="m-field">
          <span class="m-field-label">角色</span>
          <select v-model="editForm.role_id" class="m-input">
            <option v-for="r in roles" :key="r.id" :value="r.id">
              {{ r.name }}
            </option>
          </select>
        </label>
        <label class="m-field">
          <span class="m-field-label">状态</span>
          <select v-model="editForm.status" class="m-input">
            <option value="active">活跃</option>
            <option value="disabled">禁用</option>
            <option value="suspended">暂停</option>
          </select>
        </label>
        <label class="m-field">
          <span class="m-field-label">企业微信 UserID</span>
          <input
            v-model="editForm.wechat_userid"
            type="text"
            class="m-input"
            placeholder="可选，用于微信通知"
          />
        </label>
        <div v-if="editingUser" class="m-extra-links">
          <button type="button" class="m-btn" @click="openPasswordSheet(editingUser)">
            修改密码
          </button>
          <button type="button" class="m-btn m-btn--danger" @click="handleResetPassword(editingUser)">
            初始化密码
          </button>
        </div>
      </div>
      <template #footer>
        <div class="m-sheet-footer-row">
          <button type="button" class="m-btn" @click="editSheetOpen = false">取消</button>
          <button type="button" class="m-btn m-btn--primary" :disabled="saving" @click="submitEdit">
            {{ saving ? '保存中...' : '保存修改' }}
          </button>
        </div>
      </template>
    </MobileBottomSheet>

    <!-- 修改密码 -->
    <MobileBottomSheet v-model="pwdSheetOpen" title="修改用户密码">
      <div class="m-sheet-form">
        <p class="m-muted m-pwd-tip">
          用户：<strong>{{ pwdTargetUser?.username }}</strong>（初始化默认密码为 bingfengtang$91）
        </p>
        <label class="m-field">
          <span class="m-field-label">新密码 *</span>
          <input
            v-model="newPassword"
            type="password"
            class="m-input"
            placeholder="请输入至少 6 位新密码"
            autocomplete="new-password"
          />
        </label>
      </div>
      <template #footer>
        <div class="m-sheet-footer-row">
          <button type="button" class="m-btn" @click="pwdSheetOpen = false">取消</button>
          <button
            type="button"
            class="m-btn m-btn--primary"
            :disabled="saving || newPassword.length < 6"
            @click="submitChangePassword"
          >
            {{ saving ? '提交中...' : '确定修改' }}
          </button>
        </div>
      </template>
    </MobileBottomSheet>
  </div>
</template>

<style scoped>
.m-access-pane {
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

.m-user-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.m-user-top {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.m-user-ident {
  display: flex;
  align-items: baseline;
  gap: 6px;
  min-width: 0;
}

.m-user-name {
  font-size: 15px;
  font-weight: 600;
  color: var(--m-ink);
  word-break: break-all;
}

.m-user-id {
  font-size: 12px;
  color: var(--m-muted);
}

.m-user-badges {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}

.m-user-email {
  margin: 0;
  font-size: 13px;
  color: var(--m-muted);
  word-break: break-all;
}

.m-user-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  font-size: 12px;
  color: var(--m-muted);
}

.m-user-actions {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 6px;
  padding-top: 6px;
  border-top: 1px solid var(--m-divider);
}

.m-action-btn {
  min-height: 44px;
  min-width: 44px;
  padding: 0 6px;
  border-radius: var(--m-radius-sm);
  border: 1px solid var(--m-border);
  background: var(--m-surface-2);
  color: var(--m-ink);
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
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

.m-action-btn.is-warn {
  border-color: var(--m-warn);
  background: var(--m-warn-soft);
  color: var(--m-warn);
}

.m-action-btn.is-safe {
  border-color: var(--m-fall);
  background: var(--m-fall-soft);
  color: var(--m-fall);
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

.m-input:disabled {
  background: var(--m-surface-2);
  color: var(--m-muted);
}

.m-extra-links {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
  padding-top: 4px;
}

.m-pwd-tip {
  margin: 0;
  font-size: 13px;
}

.m-sheet-footer-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}
</style>
