<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h2 class="page-title">用户管理</h2>
        <p class="page-desc">管理巡检系统本地账号、角色与密码</p>
      </div>
      <el-button type="primary" @click="openCreate">新增用户</el-button>
    </div>

    <el-card shadow="never" class="table-card">
      <el-table :data="users" v-loading="loading" style="width: 100%">
        <el-table-column prop="username" label="用户名" min-width="140" />
        <el-table-column label="角色" width="120">
          <template #default="{ row }">
            <el-tag :type="roleTagType(row.role)" size="small">{{ roleLabel(row.role) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-tag v-if="row.is_active" type="success" size="small">启用</el-tag>
            <el-tag v-else type="info" size="small">已禁用</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="待改密" width="90">
          <template #default="{ row }">
            <el-tag v-if="row.must_change_password" type="warning" size="small">是</el-tag>
            <span v-else>—</span>
          </template>
        </el-table-column>
        <el-table-column prop="created_at" label="创建时间" min-width="170">
          <template #default="{ row }">{{ fmt(row.created_at) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="260" fixed="right">
          <template #default="{ row }">
            <div class="cell-ops">
              <el-button link type="primary" @click="openRole(row)">改角色</el-button>
              <el-button link type="primary" @click="openReset(row)">重置密码</el-button>
              <el-button
                v-if="row.is_active"
                link type="warning"
                :disabled="row.username === authStore.username"
                @click="toggleActive(row, false)"
              >禁用</el-button>
              <el-button v-else link type="success" @click="toggleActive(row, true)">启用</el-button>
              <el-button
                link type="danger"
                :disabled="row.username === authStore.username"
                @click="remove(row)"
              >删除</el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <!-- 新增用户 -->
    <el-dialog v-model="createDialog" title="新增用户" width="440px">
      <el-form ref="createRef" :model="createForm" :rules="createRules" label-width="90px">
        <el-form-item label="用户名" prop="username">
          <el-input v-model="createForm.username" autocomplete="off" />
        </el-form-item>
        <el-form-item label="初始密码" prop="password">
          <el-input v-model="createForm.password" type="password" show-password autocomplete="off" />
        </el-form-item>
        <el-form-item label="角色" prop="role">
          <el-select v-model="createForm.role" style="width: 100%">
            <el-option label="管理员 (admin)" value="admin" />
            <el-option label="操作员 (operator)" value="operator" />
            <el-option label="只读 (viewer)" value="viewer" />
          </el-select>
        </el-form-item>
        <el-alert type="info" :closable="false" show-icon
          title="用户首次登录时将被要求修改密码" style="margin-top: 4px" />
      </el-form>
      <template #footer>
        <el-button @click="createDialog = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="submitCreate">创建</el-button>
      </template>
    </el-dialog>

    <!-- 改角色 -->
    <el-dialog v-model="roleDialog" title="修改角色" width="380px">
      <el-form label-width="80px">
        <el-form-item label="用户名">
          <span>{{ roleForm.username }}</span>
        </el-form-item>
        <el-form-item label="角色">
          <el-select v-model="roleForm.role" style="width: 100%">
            <el-option label="管理员 (admin)" value="admin" />
            <el-option label="操作员 (operator)" value="operator" />
            <el-option label="只读 (viewer)" value="viewer" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="roleDialog = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="submitRole">保存</el-button>
      </template>
    </el-dialog>

    <!-- 重置密码 -->
    <el-dialog v-model="resetDialog" title="重置密码" width="400px">
      <el-form ref="resetRef" :model="resetForm" :rules="resetRules" label-width="90px">
        <el-form-item label="用户名">
          <span>{{ resetForm.username }}</span>
        </el-form-item>
        <el-form-item label="新密码" prop="new_password">
          <el-input v-model="resetForm.new_password" type="password" show-password autocomplete="off" />
        </el-form-item>
        <el-alert type="warning" :closable="false" show-icon
          title="重置后该用户下次登录需修改密码，且旧登录态立即失效" style="margin-top: 4px" />
      </el-form>
      <template #footer>
        <el-button @click="resetDialog = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="submitReset">确定</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ref, reactive, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import type { FormInstance, FormRules } from 'element-plus'
import { userAPI } from '@/api'
import type { PatrolUser } from '@/api/types'
import { useAuthStore } from '@/store/auth'

const authStore = useAuthStore()
const users = ref<PatrolUser[]>([])
const loading = ref(false)
const submitting = ref(false)

function fmt(v?: string) {
  return v ? new Date(v).toLocaleString('zh-CN') : '—'
}
function roleLabel(r: string) {
  return { admin: '管理员', operator: '操作员', viewer: '只读' }[r] || r
}
function roleTagType(r: string) {
  return { admin: 'danger', operator: 'warning', viewer: 'info' }[r] || 'info'
}

async function load() {
  loading.value = true
  try {
    users.value = await userAPI.list()
  } catch (err: any) {
    ElMessage.error(err.response?.data?.detail || '加载失败')
  } finally {
    loading.value = false
  }
}

// 新增
const createDialog = ref(false)
const createRef = ref<FormInstance>()
const createForm = reactive({ username: '', password: '', role: 'viewer' })
const createRules: FormRules = {
  username: [{ required: true, message: '请输入用户名', trigger: 'blur' }],
  password: [
    { required: true, message: '请输入初始密码', trigger: 'blur' },
    { min: 8, message: '密码长度至少 8 位', trigger: 'blur' },
  ],
  role: [{ required: true, message: '请选择角色', trigger: 'change' }],
}
function openCreate() {
  createForm.username = ''
  createForm.password = ''
  createForm.role = 'viewer'
  createDialog.value = true
}
async function submitCreate() {
  const valid = await createRef.value?.validate().catch(() => false)
  if (!valid) return
  submitting.value = true
  try {
    await userAPI.create({ ...createForm })
    ElMessage.success('创建成功')
    createDialog.value = false
    load()
  } catch (err: any) {
    ElMessage.error(err.response?.data?.detail || '创建失败')
  } finally {
    submitting.value = false
  }
}

// 改角色
const roleDialog = ref(false)
const roleForm = reactive({ username: '', role: 'viewer' })
function openRole(row: PatrolUser) {
  roleForm.username = row.username
  roleForm.role = row.role
  roleDialog.value = true
}
async function submitRole() {
  submitting.value = true
  try {
    await userAPI.updateRole(roleForm.username, roleForm.role)
    ElMessage.success('角色已更新')
    roleDialog.value = false
    load()
  } catch (err: any) {
    ElMessage.error(err.response?.data?.detail || '更新失败')
  } finally {
    submitting.value = false
  }
}

// 重置密码
const resetDialog = ref(false)
const resetRef = ref<FormInstance>()
const resetForm = reactive({ username: '', new_password: '' })
const resetRules: FormRules = {
  new_password: [
    { required: true, message: '请输入新密码', trigger: 'blur' },
    { min: 8, message: '密码长度至少 8 位', trigger: 'blur' },
  ],
}
function openReset(row: PatrolUser) {
  resetForm.username = row.username
  resetForm.new_password = ''
  resetDialog.value = true
}
async function submitReset() {
  const valid = await resetRef.value?.validate().catch(() => false)
  if (!valid) return
  submitting.value = true
  try {
    await userAPI.resetPassword(resetForm.username, resetForm.new_password)
    ElMessage.success('密码已重置')
    resetDialog.value = false
    load()
  } catch (err: any) {
    ElMessage.error(err.response?.data?.detail || '重置失败')
  } finally {
    submitting.value = false
  }
}

// 禁用 / 启用
async function toggleActive(row: PatrolUser, enable: boolean) {
  try {
    await ElMessageBox.confirm(
      `确定要${enable ? '启用' : '禁用'}用户「${row.username}」吗？`,
      '提示', { type: 'warning' })
  } catch { return }
  try {
    enable ? await userAPI.enable(row.username) : await userAPI.disable(row.username)
    ElMessage.success(enable ? '已启用' : '已禁用')
    load()
  } catch (err: any) {
    ElMessage.error(err.response?.data?.detail || '操作失败')
  }
}

// 删除
async function remove(row: PatrolUser) {
  try {
    await ElMessageBox.confirm(
      `确定要删除用户「${row.username}」吗？此操作不可恢复。`,
      '删除确认', { type: 'warning' })
  } catch { return }
  try {
    await userAPI.remove(row.username)
    ElMessage.success('已删除')
    load()
  } catch (err: any) {
    ElMessage.error(err.response?.data?.detail || '删除失败')
  }
}

onMounted(load)
</script>

<style scoped>
.page { padding: 20px; }
.page-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  margin-bottom: 16px;
}
.page-title { font-size: 20px; font-weight: 700; letter-spacing: -0.02em; font-family: 'Outfit', 'Inter', sans-serif; color: var(--c-text); margin: 0; }
.page-desc { font-size: 13px; color: var(--c-text-muted); margin: 4px 0 0; }
.table-card { border: 1px solid var(--c-border); }
</style>
