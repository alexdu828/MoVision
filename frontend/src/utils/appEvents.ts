/** 跨组件通信：系统设置保存成功后通知 Layout 重新拉取顶栏状态。 */
export const SETTINGS_UPDATED_EVENT = 'patrol:settings-updated'

export function notifySettingsUpdated() {
  window.dispatchEvent(new Event(SETTINGS_UPDATED_EVENT))
}
