import { ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { bizAPI } from '@/api/business'
import type { BizChainListItem } from '@/api/types'

export function useBusinessChains(options: {
  isDirty: () => boolean
  openCanvas: (id: number) => Promise<void>
}) {
  const mode = ref<'list' | 'canvas'>('list')
  const chains = ref<BizChainListItem[]>([])
  const listLoading = ref(false)

  async function loadChains() {
    listLoading.value = true
    try { chains.value = await bizAPI.list() } catch { /* 拦截器已提示 */ }
    finally { listLoading.value = false }
  }

  function blameName(c: BizChainListItem) {
    return c.blame_node_name || '未知节点'
  }

  function chainMore(cmd: string, row: BizChainListItem) {
    if (cmd === 'remove') removeChain(row)
  }

  function confirmDiscard(message = '有未保存的修改，离开将丢弃。确定离开？') {
    if (!options.isDirty() || mode.value !== 'canvas') return Promise.resolve(true)
    return ElMessageBox.confirm(message, '未保存', { type: 'warning' })
      .then(() => true)
      .catch(() => false)
  }

  const createVisible = ref(false)
  const creating = ref(false)
  const createForm = ref({ name: '', description: '', critical: false, sort_order: 0 })

  function openCreate() {
    createForm.value = { name: '', description: '', critical: false, sort_order: 0 }
    createVisible.value = true
  }

  async function createChain() {
    if (!createForm.value.name.trim()) { ElMessage.warning('请填写链名称'); return }
    creating.value = true
    try {
      const created = await bizAPI.create({ ...createForm.value, name: createForm.value.name.trim() })
      createVisible.value = false
      ElMessage.success('已创建，开始编辑依赖图')
      await options.openCanvas(created.id)
    } catch { /* 拦截器已提示 */ }
    finally { creating.value = false }
  }

  async function removeChain(c: BizChainListItem) {
    try {
      await ElMessageBox.confirm(`删除业务链「${c.name}」？其节点与依赖边将一并删除，不影响巡检模板与计划。`, '删除业务链', { type: 'warning' })
    } catch { return /* 取消 */ }
    try {
      await bizAPI.delete(c.id)
      ElMessage.success('已删除')
      await loadChains()
    } catch { /* 拦截器已提示 */ }
  }

  return {
    mode, chains, listLoading, createVisible, creating, createForm,
    loadChains, blameName, chainMore, confirmDiscard, openCreate, createChain, removeChain,
  }
}
