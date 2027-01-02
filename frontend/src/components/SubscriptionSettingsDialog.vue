<template>
  <el-drawer
    v-model="visible"
    :title="drawerTitle"
    direction="rtl"
    :size="drawerSize"
    class="subscription-settings-drawer"
    :destroy-on-close="false"
    @closed="handleClosed"
  >
    <SubscriptionSettingsForm
      :open="modelValue"
      :compact="isCompact"
      :bangumi-id="bangumiId"
      :bangumi-name="bangumiName"
      :subscription-id="subscriptionId"
      :group-id="groupId"
      :groups="groups"
      :occupied-group-ids="occupiedGroupIds"
      :status="status"
      :filter-data="filterData"
      :filter-mode="filterMode"
      :subtitle-group-options="subtitleGroupOptions"
      @saved="handleSaved"
      @close="handleClose"
    />
  </el-drawer>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import SubscriptionSettingsForm from '@/components/SubscriptionSettingsForm.vue'
import type { FilterRuleFields, SubscriptionGroup } from '@/types'

const props = defineProps<{
  modelValue: boolean
  bangumiId: number
  bangumiName?: string
  // 传入即为编辑模式；为空表示新建订阅
  subscriptionId?: number | null
  // 新建时预选组；编辑时为当前所属组
  groupId?: number | null
  groups: SubscriptionGroup[]
  // 该番剧已订阅的组（用于禁止在同一组重复订阅）
  occupiedGroupIds?: number[]
  status?: number
  filterMode?: string
  filterData?: FilterRuleFields | null
  subtitleGroupOptions?: string[]
}>()

const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
  (e: 'saved'): void
  (e: 'closed'): void
}>()

const isCompact = ref(window.innerWidth <= 768)

const visible = computed({
  get: () => props.modelValue,
  set: (value) => emit('update:modelValue', value),
})

const drawerSize = computed(() => (isCompact.value ? '100%' : '576px'))

const isEdit = computed(() => Boolean(props.subscriptionId))
const drawerTitle = computed(() => {
  const suffix = props.bangumiName ? ` · ${props.bangumiName}` : ''
  return isEdit.value ? `订阅设置${suffix}` : `新建订阅${suffix}`
})

function handleResize() {
  isCompact.value = window.innerWidth <= 768
}

function handleSaved() {
  emit('saved')
  visible.value = false
}

function handleClose() {
  visible.value = false
}

function handleClosed() {
  emit('closed')
}

onMounted(() => {
  window.addEventListener('resize', handleResize)
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', handleResize)
})
</script>

<style lang="scss">
// el-drawer 会被 teleport 到 body，局部样式使用独立前缀，避免影响其它页面/弹窗。
.subscription-settings-drawer.el-drawer {
  display: flex;
  flex-direction: column;
  max-width: 100vw;

  .el-drawer__header {
    flex: 0 0 auto;
    margin-bottom: 0;
    padding: 15px 20px;
    border-bottom: 1px solid var(--el-border-color-lighter);
  }

  .el-drawer__title {
    min-width: 0;
    color: var(--el-text-color-primary);
    font-size: 16px;
    font-weight: 600;
    line-height: 1.4;
    overflow-wrap: anywhere;
  }

  .el-drawer__body {
    display: flex;
    flex: 1 1 auto;
    flex-direction: column;
    min-width: 0;
    min-height: 0;
    padding: 0;
    overflow: hidden;
  }

  .el-drawer__close-btn {
    min-width: 32px;
    min-height: 32px;
  }
}

@media (max-width: 768px) {
  .subscription-settings-drawer.el-drawer {
    .el-drawer__header {
      padding: 12px 16px;
    }

    .el-drawer__close-btn {
      min-width: 44px;
      min-height: 44px;
    }
  }
}
</style>
