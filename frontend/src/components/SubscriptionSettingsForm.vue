<template>
  <div ref="rootRef" class="subscription-settings-form">
    <div class="form-scroll">
      <el-form
        :model="form"
        :label-position="compact ? 'top' : 'right'"
        :label-width="compact ? undefined : '100px'"
        class="settings-form"
        @submit.prevent
      >
        <el-form-item label="订阅组" data-field="group" :error="groupError || undefined">
          <el-select
            v-model="selectedGroupId"
            placeholder="选择订阅组"
            style="width: 100%"
            @change="handleGroupChange"
          >
            <el-option
              v-for="group in groups"
              :key="group.id"
              :label="groupOptionLabel(group)"
              :value="group.id"
              :disabled="isGroupDisabled(group)"
            />
          </el-select>
          <div v-if="!selectedGroup || selectedGroup.status === 0" class="field-hint">
            {{ selectedGroup ? '该订阅组已暂停，启用后 RSS 才会输出。' : '请先创建订阅组。' }}
          </div>
          <div v-if="moveHint" class="field-hint field-hint--move">{{ moveHint }}</div>
        </el-form-item>

        <el-form-item v-if="isEdit" label="订阅状态">
          <el-switch v-model="enabled" active-text="启用" inactive-text="暂停" />
          <div class="field-hint">暂停后该订阅不再出现在组 RSS / 全部 RSS 中，规则与所属组保留。</div>
        </el-form-item>

        <el-form-item label="规则来源">
          <el-radio-group v-model="mode">
            <el-radio value="inherit">继承组默认规则</el-radio>
            <el-radio value="custom">自定义规则</el-radio>
          </el-radio-group>
          <div class="field-hint">
            <template v-if="mode === 'inherit'">
              使用订阅组「{{ selectedGroup?.name || '未选择' }}」的默认规则{{
                groupHasFilter ? '（已设置）' : '（未设置，等同于不过滤）'
              }}。
              <template v-if="hasSavedRule">本订阅已保存的自定义规则会保留但<b>不再生效</b>。</template>
            </template>
            <template v-else>只使用本订阅自己的规则，组规则不参与；条件全部留空即不过滤。</template>
          </div>
        </el-form-item>

        <template v-if="mode === 'custom'">
          <FilterRuleForm
            v-model="form"
            :subtitle-group-options="subtitleGroupOptions"
            :episode-error="episodeError"
          />
        </template>
      </el-form>
    </div>

    <div class="form-footer">
      <el-button
        v-if="isEdit"
        type="danger"
        plain
        :loading="saving"
        :disabled="saving"
        @click="handleDelete"
      >
        取消该订阅
      </el-button>
      <div class="form-footer__primary">
        <el-button :disabled="saving" @click="handleCancel">取消</el-button>
        <el-button type="primary" :loading="saving" :disabled="saving" @click="handleSave">
          {{ isEdit ? '保存' : '创建订阅' }}
        </el-button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { subscriptionApi } from '@/api'
import FilterRuleForm from '@/components/FilterRuleForm.vue'
import type { FilterRuleFields, SubscriptionGroup } from '@/types'
import {
  emptyFilterForm,
  filterToForm,
  formToRulePayload,
  ruleHasConditions,
  type FilterFormData,
} from '@/utils/filter'

const props = defineProps<{
  open: boolean
  compact?: boolean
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
  (e: 'saved'): void
  (e: 'close'): void
}>()

const rootRef = ref<HTMLElement | null>(null)
const saving = ref(false)
const enabled = ref(true)
const mode = ref<'inherit' | 'custom'>('custom')
const selectedGroupId = ref<number | null>(null)
const form = ref<FilterFormData>(emptyFilterForm())
const groupError = ref('')
const episodeError = ref('')

const isEdit = computed(() => Boolean(props.subscriptionId))

const selectedGroup = computed(
  () => props.groups.find(group => group.id === selectedGroupId.value) || null,
)
const groupHasFilter = computed(() => ruleHasConditions(selectedGroup.value))
const hasSavedRule = computed(() => ruleHasConditions(props.filterData))
const moveHint = computed(() => {
  if (!isEdit.value || !selectedGroup.value || selectedGroupId.value === props.groupId) return ''
  return `将移到 ${selectedGroup.value.name} 组；继承时生效规则来自目标组；目标组可能暂停。`
})

function defaultGroupId(): number | null {
  const occupied = props.occupiedGroupIds || []
  const available = props.groups.find(group => !occupied.includes(group.id))
  return available?.id ?? props.groups[0]?.id ?? null
}

function isGroupDisabled(group: SubscriptionGroup): boolean {
  if (!props.occupiedGroupIds?.includes(group.id)) return false
  // 编辑时当前组必须可再次选中
  return group.id !== props.groupId
}

function groupOptionLabel(group: SubscriptionGroup): string {
  const tags: string[] = []
  if (group.status === 0) tags.push('已暂停')
  if (isGroupDisabled(group)) tags.push('已订阅')
  return tags.length ? `${group.name}（${tags.join('，')}）` : group.name
}

function resetForm() {
  selectedGroupId.value = props.groupId ?? defaultGroupId()
  enabled.value = props.status !== 0
  form.value = filterToForm(props.filterData)
  groupError.value = ''
  episodeError.value = ''

  if (isEdit.value) {
    mode.value = props.filterMode === 'custom' ? 'custom' : 'inherit'
  } else {
    // 新建时：组里已配置默认规则则优先继承，否则给自定义表单一个合理默认
    mode.value = groupHasFilter.value ? 'inherit' : 'custom'
  }
}

watch(
  () => props.open,
  (open) => {
    if (!open) return
    resetForm()
  },
  { immediate: true },
)

watch(selectedGroupId, () => {
  groupError.value = ''
})

watch(
  () => [form.value.min_episode, form.value.max_episode] as const,
  () => {
    episodeError.value = ''
  },
)

function handleGroupChange() {
  groupError.value = ''
}

function focusField(field: 'group' | 'episode-range') {
  void nextTick(() => {
    const fieldEl = rootRef.value?.querySelector<HTMLElement>(`[data-field="${field}"]`)
    if (!fieldEl) return
    const focusTarget =
      fieldEl.querySelector<HTMLElement>('input') ||
      fieldEl.querySelector<HTMLElement>('.el-select__wrapper')
    focusTarget?.scrollIntoView({ block: 'center', inline: 'nearest' })
    focusTarget?.focus({ preventScroll: true })
  })
}

function validateBeforeSave(): boolean {
  groupError.value = ''
  episodeError.value = ''

  if (!selectedGroupId.value || !selectedGroup.value) {
    groupError.value = '请选择订阅组'
    ElMessage.warning(groupError.value)
    focusField('group')
    return false
  }

  if (isGroupDisabled(selectedGroup.value)) {
    groupError.value = '该番剧已订阅到所选订阅组'
    ElMessage.warning(groupError.value)
    focusField('group')
    return false
  }

  if (mode.value === 'custom') {
    const minEpisode = form.value.min_episode
    const maxEpisode = form.value.max_episode
    if (
      minEpisode !== null &&
      minEpisode !== undefined &&
      maxEpisode !== null &&
      maxEpisode !== undefined &&
      minEpisode > maxEpisode
    ) {
      episodeError.value = '最小集数不能大于最大集数'
      ElMessage.warning(episodeError.value)
      focusField('episode-range')
      return false
    }
  }

  return true
}

async function confirmMoveIfNeeded(): Promise<boolean> {
  if (!isEdit.value || !selectedGroup.value || selectedGroupId.value === props.groupId) {
    return true
  }

  try {
    await ElMessageBox.confirm(
      `将移到 ${selectedGroup.value.name} 组；继承时生效规则来自目标组；目标组可能暂停。确认移动并保存？`,
      '移动订阅组',
      {
        type: 'warning',
        confirmButtonText: '确认移动并保存',
        cancelButtonText: '取消',
      },
    )
    return true
  } catch {
    return false
  }
}

async function handleSave() {
  if (saving.value) return
  if (!validateBeforeSave()) return
  if (!(await confirmMoveIfNeeded())) return

  const targetGroupId = selectedGroupId.value as number
  const payload = formToRulePayload(form.value)
  const hasAnyRule = ruleHasConditions(payload)

  saving.value = true
  try {
    if (!isEdit.value) {
      // 新建：订阅与规则一次提交；自定义模式下不带任何条件即"不过滤"。
      const createFields = hasAnyRule
        ? Object.fromEntries(
            Object.entries(payload).filter(([, value]) => value !== null && value !== undefined && value !== ''),
          )
        : {}
      await subscriptionApi.create({
        bangumi_id: props.bangumiId,
        group_id: targetGroupId,
        filter_mode: mode.value,
        ...(mode.value === 'custom' ? createFields : {}),
      })
      ElMessage.success('订阅成功')
    } else {
      const id = props.subscriptionId as number
      if (mode.value === 'custom') {
        if (hasAnyRule) {
          if (props.filterData) {
            await subscriptionApi.updateFilter(id, payload)
          } else {
            await subscriptionApi.createFilter(id, payload)
          }
        } else if (props.filterData) {
          // 条件被清空：删掉规则行即为"不过滤"
          await subscriptionApi.deleteFilter(id)
        }
      }
      // 模式、状态、所属组单独写；切到 inherit 时订阅自身的规则保留但不生效
      await subscriptionApi.update(id, {
        filter_mode: mode.value,
        status: enabled.value ? 1 : 0,
        group_id: targetGroupId,
      })
      ElMessage.success(
        mode.value === 'custom'
          ? hasAnyRule
            ? '自定义规则已保存并生效'
            : '已保存：该订阅不过滤'
          : '已切换为继承组默认规则',
      )
    }
    emit('saved')
  } catch {
    // Error handled by interceptor
  } finally {
    saving.value = false
  }
}

async function handleDelete() {
  const id = props.subscriptionId
  if (!id || saving.value) return
  try {
    await ElMessageBox.confirm(`确定取消订阅「${props.bangumiName || '该番剧'}」？`, '取消订阅', {
      type: 'warning',
      confirmButtonText: '取消订阅',
      cancelButtonText: '保留',
    })
  } catch {
    return
  }

  saving.value = true
  try {
    await subscriptionApi.delete(id)
    ElMessage.success('取消订阅成功')
    emit('saved')
  } catch {
    // Error handled by interceptor
  } finally {
    saving.value = false
  }
}

function handleCancel() {
  if (saving.value) return
  emit('close')
}
</script>

<style scoped lang="scss">
.subscription-settings-form {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
}

.form-scroll {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  overflow-x: hidden;
  padding: 20px 22px 8px;
}

.settings-form {
  min-width: 0;
}

.settings-form :deep(.el-form-item) {
  min-width: 0;
}

.settings-form :deep(.el-form-item__content) {
  min-width: 0;
}

.settings-form :deep(.el-radio-group) {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 12px;
}

.settings-form :deep(.el-radio) {
  height: auto;
  min-height: 32px;
  margin-right: 0;
  white-space: normal;
}

.settings-form :deep(.episode-range) {
  flex-wrap: wrap;
  width: 100%;
  min-width: 0;
}

.settings-form :deep(.episode-range .el-input-number) {
  flex: 1 1 120px;
  width: auto;
  min-width: 0;
}

.field-hint {
  // el-form-item__content 是 flex-wrap 容器，div 默认会和控件并排；
  // flex-basis: 100% 让它稳定换到下一行
  flex-basis: 100%;
  width: 100%;
  margin-top: 6px;
  font-size: 12px;
  line-height: 1.5;
  color: #909399;
  overflow-wrap: anywhere;
}

.field-hint--move {
  color: var(--el-color-warning-dark-2);
}

.form-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  flex: 0 0 auto;
  gap: 8px;
  padding: 12px 20px;
  border-top: 1px solid var(--el-border-color-lighter);
  background: var(--el-bg-color);
}

.form-footer__primary {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-left: auto;
}

@media (max-width: 768px) {
  .form-scroll {
    padding: 16px 16px 8px;
  }

  .form-footer {
    padding: 10px 16px;
  }

  .form-footer :deep(.el-button) {
    min-height: 44px;
  }
}
</style>
