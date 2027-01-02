<template>
  <el-dialog
    v-model="visible"
    :title="dialogTitle"
    width="min(560px, calc(100vw - 24px))"
    :show-close="!deleteConfirmOpen && !saving && !deleting"
    :before-close="handleBeforeClose"
    :close-on-press-escape="!deleteConfirmOpen && !saving && !deleting"
    :close-on-click-modal="!deleteConfirmOpen && !saving && !deleting"
    @closed="emit('closed')"
  >
    <el-form label-width="100px" @submit.prevent>
      <el-form-item label="组名称" required>
        <el-input v-model="name" maxlength="50" show-word-limit placeholder="如：2025 追番、补番、本季新番" />
      </el-form-item>

      <el-form-item label="描述">
        <el-input v-model="description" type="textarea" :rows="2" placeholder="可选，仅用于备注" />
      </el-form-item>

      <el-divider content-position="left">组默认过滤规则</el-divider>
      <p class="field-hint">
        组内选择「继承组规则」的订阅会使用这些条件；选择「自定义规则」的订阅不受影响。
        条件全部留空 = 不过滤。
      </p>

      <FilterRuleForm v-model="form" />
    </el-form>

    <div v-if="isEdit" class="group-danger-zone" aria-label="危险操作">
      <div class="group-danger-zone__info">
        <p class="group-danger-zone__title">危险操作</p>
        <p :id="deleteHintId" class="group-danger-zone__desc">{{ deleteHint }}</p>
      </div>
      <button
        type="button"
        class="group-danger-btn"
        :disabled="saving || deleting || !canDeleteGroup"
        :aria-busy="deleting"
        :aria-describedby="deleteHintId"
        :title="canDeleteGroup ? '删除订阅组' : '至少保留一个订阅组'"
        @click="handleDelete"
      >
        <el-icon aria-hidden="true"><Delete /></el-icon>
        <span>{{ deleting ? '删除中…' : '删除订阅组' }}</span>
      </button>
      <p v-if="deleteError" class="group-danger-error" role="alert">{{ deleteError }}</p>
    </div>

    <template #footer>
      <el-button :disabled="saving || deleting" @click="visible = false">取消</el-button>
      <el-button type="primary" :loading="saving" :disabled="deleting" @click="handleSave">
        {{ isEdit ? '保存' : '创建订阅组' }}
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, ref, useId, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { groupApi } from '@/api'
import FilterRuleForm from '@/components/FilterRuleForm.vue'
import type { SubscriptionGroup } from '@/types'
import { emptyFilterForm, filterToForm, formToRulePayload, type FilterFormData } from '@/utils/filter'

const props = defineProps<{
  modelValue: boolean
  group?: SubscriptionGroup | null
  canDelete?: boolean
  subscriptionCount?: number
}>()

const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
  (e: 'saved', group: SubscriptionGroup): void
  (e: 'deleted', group: SubscriptionGroup): void
  (e: 'closed'): void
}>()

const visible = computed({
  get: () => props.modelValue,
  set: (value) => emit('update:modelValue', value),
})

const deleteHintId = `group-delete-hint-${useId()}`
const saving = ref(false)
const deleting = ref(false)
const deleteConfirmOpen = ref(false)
const deleteError = ref('')
const name = ref('')
const description = ref('')
const form = ref<FilterFormData>(emptyFilterForm())

const isEdit = computed(() => Boolean(props.group))
const dialogTitle = computed(() => (isEdit.value ? '编辑订阅组' : '新建订阅组'))
const canDeleteGroup = computed(() => props.canDelete !== false)
const deleteHint = computed(() => {
  if (!isEdit.value) return ''
  if (!canDeleteGroup.value) return '至少保留一个订阅组，当前组不可删除。'
  const count = props.subscriptionCount || 0
  return count > 0
    ? `删除后不可恢复，组内 ${count} 个订阅也会一并取消。`
    : '删除后不可恢复，组默认规则与配置将一并移除。'
})

watch(
  () => props.modelValue,
  (open) => {
    if (!open) {
      deleteConfirmOpen.value = false
      return
    }
    name.value = props.group?.name || ''
    description.value = props.group?.description || ''
    form.value = props.group ? filterToForm(props.group) : emptyFilterForm()
    deleteError.value = ''
    deleting.value = false
    deleteConfirmOpen.value = false
  },
)

function handleBeforeClose(done: () => void) {
  if (saving.value || deleting.value || deleteConfirmOpen.value) return
  done()
}

async function handleSave() {
  if (saving.value || deleting.value) return
  const trimmedName = name.value.trim()
  if (!trimmedName) {
    ElMessage.warning('请填写订阅组名称')
    return
  }

  const payload = {
    name: trimmedName,
    description: description.value.trim() || null,
    ...formToRulePayload(form.value),
  }

  saving.value = true
  try {
    const response = props.group
      ? await groupApi.update(props.group.id, payload)
      : await groupApi.create(payload)
    ElMessage.success(props.group ? '订阅组已保存' : '订阅组已创建')
    emit('saved', response.data)
    visible.value = false
  } catch {
    // Error handled by interceptor
  } finally {
    saving.value = false
  }
}

async function handleDelete() {
  const group = props.group
  if (!group || saving.value || deleting.value) return
  if (!canDeleteGroup.value) {
    ElMessage.warning('至少保留一个订阅组')
    return
  }

  const count = props.subscriptionCount || 0
  const message = count
    ? `订阅组「${group.name}」还有 ${count} 个订阅，删除后将一并取消这些订阅，且不可恢复。`
    : `确定删除订阅组「${group.name}」？`

  deleteError.value = ''
  deleteConfirmOpen.value = true
  try {
    await ElMessageBox.confirm(message, '删除订阅组', {
      type: 'warning',
      confirmButtonText: '删除',
      cancelButtonText: '取消',
    })
  } catch {
    return
  } finally {
    deleteConfirmOpen.value = false
  }

  deleting.value = true
  try {
    const response = await groupApi.delete(group.id, count > 0)
    ElMessage.success(
      response.data?.message || (count ? `订阅组已删除，同时取消 ${count} 个订阅` : '订阅组已删除'),
    )
    emit('deleted', group)
    visible.value = false
  } catch {
    deleteError.value = '删除订阅组失败，请稍后重试'
  } finally {
    deleting.value = false
  }
}
</script>

<style scoped lang="scss">
.field-hint {
  flex-basis: 100%;
  width: 100%;
  margin: 0 0 12px;
  font-size: 12px;
  line-height: 1.6;
  color: #909399;
}

.group-danger-zone {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: center;
  gap: 10px 16px;
  margin-top: 4px;
  padding-top: 14px;
  border-top: 1px solid var(--el-border-color-lighter);
}

.group-danger-zone__info {
  min-width: 0;
}

.group-danger-zone__title {
  margin: 0 0 2px;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  font-weight: 600;
  line-height: 1.5;
}

.group-danger-zone__desc {
  margin: 0;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.group-danger-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  min-height: 36px;
  padding: 0 12px;
  border: 1px solid var(--el-color-danger-light-5);
  border-radius: 8px;
  background: transparent;
  color: var(--el-color-danger);
  font-family: inherit;
  font-size: 13px;
  line-height: 1;
  white-space: nowrap;
  cursor: pointer;
  transition: background 0.16s, border-color 0.16s, color 0.16s;

  &:hover:not(:disabled) {
    border-color: var(--el-color-danger-light-3);
    background: var(--el-color-danger-light-9);
    color: var(--el-color-danger-dark-2);
  }

  &:focus-visible {
    outline: 2px solid var(--el-color-danger-light-5);
    outline-offset: 2px;
  }

  &:disabled {
    cursor: not-allowed;
    opacity: 0.55;
  }
}

.group-danger-error {
  grid-column: 1 / -1;
  margin: 0;
  color: var(--el-color-danger);
  font-size: 12px;
  line-height: 1.5;
}

@media (max-width: 767px) {
  .group-danger-zone {
    grid-template-columns: minmax(0, 1fr);
  }

  .group-danger-btn {
    width: 100%;
    min-height: 44px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .group-danger-btn {
    transition: none !important;
  }
}
</style>
