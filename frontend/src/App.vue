<template>
  <el-config-provider :locale="zhCn">
    <router-view />
  </el-config-provider>
</template>

<script setup lang="ts">
import zhCn from 'element-plus/es/locale/lang/zh-cn'
// 登录态恢复已在 main.ts 中调用 useAuthStore().restoreSession() 完成，无需在此挂载钩子
</script>
