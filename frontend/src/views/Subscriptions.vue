<template>
  <div class="page-container">
    <div class="page-header">
      <div>
        <h2>我的订阅</h2>
        <p class="page-subtitle">共 {{ groups.length }} 组 · {{ subscriptions.length }} 条订阅</p>
      </div>
      <el-button type="primary" @click="openCreateGroup">新建订阅组</el-button>
    </div>

    <el-skeleton v-if="loading" :rows="10" animated />

    <el-empty v-else-if="groups.length === 0" description="还没有订阅组">
      <el-button type="primary" @click="openCreateGroup">新建订阅组</el-button>
    </el-empty>

    <div v-else class="subscriptions-layout">
      <aside class="group-sidebar">
        <button
          v-for="group in groups"
          :key="group.id"
          type="button"
          class="group-item"
          :class="{ active: group.id === selectedGroupId, paused: group.status === 0 }"
          @click="selectGroup(group.id)"
        >
          <span class="group-item-name" :title="group.name">{{ group.name }}</span>
          <span class="group-item-meta">
            <span>{{ subscriptionsByGroup.get(group.id)?.length || 0 }} 条</span>
            <span v-if="group.status === 0" class="paused-text">暂停</span>
          </span>
        </button>
      </aside>

      <section v-if="selectedGroup" class="group-content">
        <div class="group-header">
          <div class="group-title-wrap">
            <div class="group-title-line">
              <h3>{{ selectedGroup.name }}</h3>
              <el-tag v-if="selectedGroup.status === 0" type="info" size="small">已暂停</el-tag>
            </div>
            <p v-if="selectedGroup.description" class="group-description">{{ selectedGroup.description }}</p>
          </div>
          <div class="group-actions">
            <el-switch
              :model-value="selectedGroup.status === 1"
              active-text="启用"
              inactive-text="暂停"
              @change="toggleGroupStatus"
            />
            <el-button size="small" @click="openEditGroup(selectedGroup)">组设置</el-button>
            <el-button size="small" @click="showGroupRss(selectedGroup)">组 RSS</el-button>
            <el-button
              size="small"
              type="danger"
              plain
              :disabled="groups.length <= 1"
              :title="groups.length <= 1 ? '至少保留一个订阅组' : '删除订阅组'"
              @click="handleDeleteGroup(selectedGroup)"
            >
              删除
            </el-button>
          </div>
        </div>

        <el-alert
          v-if="selectedGroup.status === 0"
          type="warning"
          :closable="false"
          show-icon
          title="该订阅组已暂停"
          description="组 RSS 返回 404；用户级「全部订阅」RSS 也会跳过本组。组内订阅配置与规则会保留。"
          class="paused-alert"
        />

        <el-empty v-if="groupSubscriptions.length === 0" class="group-empty" description="该组暂无订阅">
          <el-button type="primary" @click="router.push('/')">去番剧日历订阅</el-button>
        </el-empty>

        <div
          v-else
          class="subscription-grid"
          :style="{ gridTemplateColumns: `repeat(${gridColumns}, minmax(0, 1fr))` }"
        >
          <el-card
            v-for="sub in groupSubscriptions"
            :key="sub.id"
            class="subscription-card"
            shadow="hover"
            @click="router.push(`/bangumi/${sub.bangumi.id}`)"
          >
            <div class="cover-wrap">
              <el-image :src="coverThumb(sub.bangumi.cover, 640)" fit="cover" class="cover">
                <template #error>
                  <img :src="'/placeholder.png'" alt="" class="cover" />
                </template>
              </el-image>
              <span v-if="filterBadge(sub)" class="status-badge" :title="filterBadgeTitle(sub)">
                {{ filterBadge(sub) }}
              </span>
              <span v-if="pausedBadge(sub)" class="status-badge status-badge--paused" :title="pausedBadgeTitle(sub)">
                {{ pausedBadge(sub) }}
              </span>
            </div>
            <div class="info">
              <h4 class="name" :title="sub.bangumi.name">{{ sub.bangumi.name }}</h4>
              <div class="actions" @click.stop>
                <button
                  :id="manageTriggerId(sub.id)"
                  type="button"
                  class="action action--manage"
                  :aria-expanded="activePanelId === sub.id"
                  :aria-controls="activePanelId === sub.id ? managePanelId(sub.id) : undefined"
                  :title="activePanelId === sub.id ? '收起订阅管理' : '展开订阅管理'"
                  @click="togglePanel(sub)"
                >
                  {{ activePanelId === sub.id ? '收起管理' : '展开管理' }}
                </button>
                <button type="button" class="action" title="订阅设置：所属组、过滤规则与暂停" @click="openSettings(sub)">
                  设置
                </button>
                <button type="button" class="action action--danger" title="取消订阅" @click="handleUnsubscribe(sub)">
                  取消
                </button>
              </div>
            </div>
          </el-card>

          <Transition name="inline-panel" mode="out-in">
            <section
              v-if="activePanel"
              :id="managePanelId(activePanel.id)"
              :key="activePanel.id"
              class="inline-panel"
              :style="{ gridRowStart: String(activePanelRowStart) }"
              role="region"
              :aria-label="`订阅管理：${activePanel.bangumi.name}`"
            >
              <div class="panel-heading">
                <div class="panel-heading__title">
                  <span class="panel-kicker">订阅管理</span>
                  <router-link class="panel-bangumi-link" :to="`/bangumi/${activePanel.bangumi.id}`">
                    {{ activePanel.bangumi.name }}
                  </router-link>
                </div>
                <button
                  type="button"
                  class="panel-collapse"
                  title="收起订阅管理"
                  @click="closePanel(activePanel.id)"
                >
                  收起
                </button>
              </div>

              <div class="panel-top">
                <div class="panel-info">
                  <dl class="panel-meta">
                    <div class="panel-meta__item">
                      <dt>所属订阅组</dt>
                      <dd class="panel-meta__group">{{ activeGroupName }}</dd>
                    </div>
                    <div class="panel-meta__item">
                      <dt>订阅状态</dt>
                      <dd>
                        <span
                          class="status-pill"
                          :class="activePanel.status === 0 ? 'status-pill--paused' : 'status-pill--active'"
                        >
                          {{ activePanel.status === 0 ? '已暂停' : '启用' }}
                        </span>
                      </dd>
                    </div>
                    <div class="panel-meta__item">
                      <dt>组状态</dt>
                      <dd>
                        <span
                          class="status-pill"
                          :class="activeGroupPaused ? 'status-pill--paused' : 'status-pill--active'"
                        >
                          {{ activeGroupPaused ? '已暂停' : '启用' }}
                        </span>
                      </dd>
                    </div>
                  </dl>
                  <p v-if="activeGroupPaused" class="panel-hint">所属订阅组已暂停，组 RSS 暂不可用</p>
                </div>

                <div class="panel-actions">
                  <button
                    :id="editRulesButtonId(activePanel.id)"
                    type="button"
                    class="panel-action panel-action--primary"
                    :disabled="panelBusy"
                    @click="openSettings(activePanel, true)"
                  >
                    编辑规则
                  </button>
                  <button
                    type="button"
                    class="panel-action"
                    :disabled="panelBusy"
                    :aria-busy="statusPendingId === activePanel.id"
                    @click="toggleSubscriptionStatus(activePanel)"
                  >
                    <template v-if="statusPendingId === activePanel.id">
                      <el-icon class="is-loading" aria-hidden="true"><Loading /></el-icon>
                      处理中…
                    </template>
                    <template v-else>{{ activePanel.status === 0 ? '启用订阅' : '暂停订阅' }}</template>
                  </button>
                  <button
                    type="button"
                    class="panel-action panel-action--danger"
                    :disabled="panelBusy"
                    :aria-busy="deletingId === activePanel.id"
                    @click="handleUnsubscribe(activePanel)"
                  >
                    <template v-if="deletingId === activePanel.id">
                      <el-icon class="is-loading" aria-hidden="true"><Loading /></el-icon>
                      处理中…
                    </template>
                    <template v-else>取消订阅</template>
                  </button>
                  <router-link class="panel-action panel-link" :to="`/bangumi/${activePanel.bangumi.id}`">
                    查看番剧详情
                  </router-link>
                </div>
              </div>

              <div class="panel-rule">
                <div class="panel-rule__heading">
                  <span class="rule-source-label">{{ activeRuleSourceLabel }}</span>
                  <span v-if="inheritedHasStaleCustomRule" class="rule-stale-hint">
                    自定义规则已保存但不生效
                  </span>
                </div>
                <p v-if="activeRuleMode === 'inherit' && !groupHasRules" class="rule-empty">
                  组未设置规则（不过滤）
                </p>
                <FilterRuleSummary
                  v-else
                  :rule="activeRuleMode === 'custom' ? activePanel.filter : activeGroupRule"
                />
              </div>
            </section>
          </Transition>
        </div>
      </section>
    </div>

    <el-dialog v-model="rssDialogVisible" :title="`组 RSS · ${rssGroup?.name || ''}`" width="520px">
      <p>将以下链接添加到 RSS 阅读器或下载工具中：</p>
      <el-input v-model="rssUrl" type="textarea" :rows="3" readonly style="margin-bottom: 12px" />
      <el-alert
        v-if="rssGroup?.status === 0"
        type="warning"
        :closable="false"
        show-icon
        title="该组当前已暂停"
        description="暂停期间该 feed 返回 404；启用组后链接会自动恢复。"
        style="margin-bottom: 12px"
      />
      <p class="hint">
        该 feed 只包含本组启用的订阅，过滤规则已由服务端应用。暂停本组或组内订阅后，内容不再输出。
        如果链接泄露，可以重新生成。
      </p>
      <template #footer>
        <el-button @click="rssDialogVisible = false">关闭</el-button>
        <el-button @click="handleRegenerateToken">重新生成</el-button>
        <el-button type="primary" @click="copyRssUrl">复制链接</el-button>
      </template>
    </el-dialog>

    <SubscriptionGroupDialog
      v-model="groupDialogVisible"
      :group="editingGroup"
      @saved="handleGroupSaved"
    />

    <SubscriptionSettingsDialog
      v-model="settingsVisible"
      :bangumi-id="settingsTarget?.bangumi.id || 0"
      :bangumi-name="settingsTarget?.bangumi.name"
      :subscription-id="settingsTarget?.id"
      :group-id="settingsTarget?.group_id"
      :groups="groups"
      :occupied-group-ids="settingsTarget ? occupiedGroupIdsFor(settingsTarget) : []"
      :status="settingsTarget?.status"
      :filter-data="settingsTarget?.filter || null"
      :filter-mode="settingsTarget?.filter_mode"
      :subtitle-group-options="parseSubtitleGroups(settingsTarget?.bangumi.subtitle_groups)"
      @saved="handleSubscriptionSaved"
      @closed="handleSettingsClosed"
    />
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { groupApi, rssApi, subscriptionApi } from '@/api'
import FilterRuleSummary from '@/components/FilterRuleSummary.vue'
import SubscriptionGroupDialog from '@/components/SubscriptionGroupDialog.vue'
import SubscriptionSettingsDialog from '@/components/SubscriptionSettingsDialog.vue'
import type { FilterRuleFields, Subscription, SubscriptionGroup } from '@/types'
import { coverThumb } from '@/utils/cover'
import { parseSubtitleGroups, ruleHasConditions } from '@/utils/filter'

const router = useRouter()
const route = useRoute()

const loading = ref(true)
const groups = ref<SubscriptionGroup[]>([])
const subscriptions = ref<Subscription[]>([])
const selectedGroupId = ref<number | null>(null)

const groupDialogVisible = ref(false)
const editingGroup = ref<SubscriptionGroup | null>(null)

const settingsVisible = ref(false)
const settingsTarget = ref<Subscription | null>(null)
const settingsOriginPanelId = ref<number | null>(null)

const rssDialogVisible = ref(false)
const rssGroup = ref<SubscriptionGroup | null>(null)
const rssUrl = ref('')

const activePanelId = ref<number | null>(null)
const statusPendingId = ref<number | null>(null)
const deletingId = ref<number | null>(null)
const confirmVisible = ref(false)

function gridColumnsForWidth(width: number): number {
  if (width < 768) return 2
  if (width < 992) return 3
  if (width < 1200) return 4
  if (width < 1920) return 6
  return 8
}

const gridColumns = ref(gridColumnsForWidth(window.innerWidth))

const selectedGroup = computed(
  () => groups.value.find(group => group.id === selectedGroupId.value) || null,
)

const subscriptionsByGroup = computed(() => {
  const map = new Map<number, Subscription[]>()
  for (const sub of subscriptions.value) {
    if (!map.has(sub.group_id)) map.set(sub.group_id, [])
    map.get(sub.group_id)!.push(sub)
  }
  return map
})

const groupSubscriptions = computed(() =>
  selectedGroup.value ? subscriptionsByGroup.value.get(selectedGroup.value.id) || [] : [],
)

const activePanel = computed(() =>
  activePanelId.value === null
    ? null
    : groupSubscriptions.value.find(sub => sub.id === activePanelId.value) || null,
)

const activeGroup = computed(() => {
  const sub = activePanel.value
  if (!sub) return null
  return groups.value.find(group => group.id === sub.group_id) || null
})

const activeGroupName = computed(
  () => activeGroup.value?.name || activePanel.value?.group.name || '',
)

const activeGroupPaused = computed(() => {
  const sub = activePanel.value
  if (!sub) return false
  return activeGroup.value ? activeGroup.value.status === 0 : sub.group.status === 0
})

const activeGroupRule = computed<FilterRuleFields | null>(() => activeGroup.value)
const groupHasRules = computed(() => ruleHasConditions(activeGroup.value))

const activeRuleMode = computed<'inherit' | 'custom'>(() =>
  activePanel.value?.filter_mode === 'custom' ? 'custom' : 'inherit',
)
const activeRuleSourceLabel = computed(() =>
  activeRuleMode.value === 'custom' ? '自定义过滤' : '继承组规则',
)
const inheritedHasStaleCustomRule = computed(
  () => activeRuleMode.value === 'inherit' && ruleHasConditions(activePanel.value?.filter),
)

const activePanelIndex = computed(() => {
  const sub = activePanel.value
  return sub ? groupSubscriptions.value.findIndex(item => item.id === sub.id) : -1
})

const activePanelRowStart = computed(() => {
  if (activePanelIndex.value < 0) return 2
  return Math.floor(activePanelIndex.value / gridColumns.value) + 2
})

const panelBusy = computed(() => {
  const sub = activePanel.value
  if (!sub) return false
  return statusPendingId.value === sub.id || deletingId.value === sub.id
})

function manageTriggerId(subscriptionId: number): string {
  return `subscription-manage-trigger-${subscriptionId}`
}

function managePanelId(subscriptionId: number): string {
  return `subscription-manage-panel-${subscriptionId}`
}

function editRulesButtonId(subscriptionId: number): string {
  return `subscription-edit-rules-${subscriptionId}`
}

function selectGroup(groupId: number) {
  if (selectedGroupId.value !== groupId) activePanelId.value = null
  selectedGroupId.value = groupId
  router.replace({ query: { ...route.query, group: String(groupId) } })
}

async function fetchData(options: { silent?: boolean } = {}) {
  if (!options.silent) loading.value = true
  try {
    const [groupsResponse, subscriptionsResponse] = await Promise.all([
      groupApi.getAll(),
      subscriptionApi.getAll(),
    ])
    groups.value = groupsResponse.data
    subscriptions.value = subscriptionsResponse.data

    const queryGroupId = Number(route.query.group)
    const queryValid = groups.value.some(group => group.id === queryGroupId)
    const currentValid = groups.value.some(group => group.id === selectedGroupId.value)
    if (queryValid) {
      selectedGroupId.value = queryGroupId
    } else if (!currentValid) {
      selectedGroupId.value = groups.value[0]?.id ?? null
    }

    if (
      activePanelId.value !== null &&
      !groupSubscriptions.value.some(sub => sub.id === activePanelId.value)
    ) {
      activePanelId.value = null
    }
  } catch {
    // Error handled by interceptor
  } finally {
    if (!options.silent) loading.value = false
  }
}

watch(
  () => route.query.group,
  (value) => {
    const groupId = Number(value)
    if (groupId && groups.value.some(group => group.id === groupId)) {
      if (selectedGroupId.value !== groupId) activePanelId.value = null
      selectedGroupId.value = groupId
    }
  },
)

function openCreateGroup() {
  editingGroup.value = null
  groupDialogVisible.value = true
}

function openEditGroup(group: SubscriptionGroup) {
  editingGroup.value = group
  groupDialogVisible.value = true
}

async function handleGroupSaved(group?: SubscriptionGroup) {
  await fetchData()
  if (group?.id && groups.value.some(item => item.id === group.id)) {
    selectGroup(group.id)
  }
}

async function toggleGroupStatus() {
  const group = selectedGroup.value
  if (!group) return
  try {
    await groupApi.update(group.id, { status: group.status === 1 ? 0 : 1 })
    ElMessage.success(group.status === 1 ? '订阅组已暂停' : '订阅组已启用')
    await fetchData()
  } catch {
    // Error handled by interceptor
  }
}

async function handleDeleteGroup(group: SubscriptionGroup) {
  if (groups.value.length <= 1) {
    ElMessage.warning('至少保留一个订阅组')
    return
  }
  const count = subscriptionsByGroup.value.get(group.id)?.length || 0
  const message = count
    ? `订阅组「${group.name}」还有 ${count} 个订阅，删除后将一并取消这些订阅，且不可恢复。`
    : `确定删除订阅组「${group.name}」？`

  confirmVisible.value = true
  try {
    await ElMessageBox.confirm(message, '删除订阅组', {
      type: 'warning',
      confirmButtonText: '删除',
      cancelButtonText: '取消',
    })
  } catch {
    return
  } finally {
    confirmVisible.value = false
  }

  try {
    await groupApi.delete(group.id, count > 0)
    ElMessage.success(count ? `订阅组已删除，同时取消 ${count} 个订阅` : '订阅组已删除')
    if (selectedGroupId.value === group.id) selectedGroupId.value = null
    await fetchData()
  } catch {
    // Error handled by interceptor
  }
}

function openSettings(sub: Subscription, fromPanel = false) {
  settingsTarget.value = sub
  settingsOriginPanelId.value = fromPanel ? sub.id : null
  settingsVisible.value = true
}

function occupiedGroupIdsFor(sub: Subscription): number[] {
  return subscriptions.value
    .filter(item => item.bangumi.id === sub.bangumi.id)
    .map(item => item.group_id)
}

async function handleSubscriptionSaved() {
  // 原地刷新，不到骨架屏，保持内联面板与滚动位置。
  await fetchData({ silent: true })
}

function handleSettingsClosed() {
  const originId = settingsOriginPanelId.value
  settingsOriginPanelId.value = null
  if (originId === null) return
  if (activePanelId.value !== originId) return
  if (!groupSubscriptions.value.some(sub => sub.id === originId)) return

  void nextTick(() => {
    document
      .getElementById(editRulesButtonId(originId))
      ?.focus({ preventScroll: true })
  })
}

async function focusManageTrigger(subscriptionId: number) {
  await nextTick()
  const trigger = document.getElementById(manageTriggerId(subscriptionId))
  trigger?.focus({ preventScroll: true })
}

function togglePanel(sub: Subscription) {
  activePanelId.value = activePanelId.value === sub.id ? null : sub.id
  void focusManageTrigger(sub.id)
}

function closePanel(subscriptionId = activePanelId.value) {
  if (subscriptionId === null) return
  if (activePanelId.value === subscriptionId) activePanelId.value = null
  void focusManageTrigger(subscriptionId)
}

async function toggleSubscriptionStatus(sub: Subscription) {
  if (statusPendingId.value !== null || deletingId.value === sub.id) return

  const previousStatus = sub.status
  const nextStatus = previousStatus === 0 ? 1 : 0

  // 乐观更新卡片与面板；失败时回滚。请求错误提示由 API 拦截器统一给出。
  statusPendingId.value = sub.id
  sub.status = nextStatus
  try {
    const response = await subscriptionApi.update(sub.id, { status: nextStatus })
    const updated = response.data as Subscription
    if (updated && typeof updated === 'object') {
      Object.assign(sub, updated)
    }
    ElMessage.success(nextStatus === 1 ? '订阅已启用' : '订阅已暂停')
  } catch {
    sub.status = previousStatus
  } finally {
    if (statusPendingId.value === sub.id) statusPendingId.value = null
  }
}

async function handleUnsubscribe(sub: Subscription) {
  if (deletingId.value !== null) return

  confirmVisible.value = true
  try {
    await ElMessageBox.confirm(`确定取消订阅「${sub.bangumi.name}」？`, '取消订阅', {
      type: 'warning',
      confirmButtonText: '取消订阅',
      cancelButtonText: '保留',
    })
  } catch {
    return
  } finally {
    confirmVisible.value = false
  }

  deletingId.value = sub.id
  try {
    await subscriptionApi.delete(sub.id)
    subscriptions.value = subscriptions.value.filter(item => item.id !== sub.id)
    if (activePanelId.value === sub.id) activePanelId.value = null
    ElMessage.success('取消订阅成功')
  } catch {
    // Error handled by interceptor; keep card and panel.
  } finally {
    deletingId.value = null
  }
}

function filterBadge(sub: Subscription): string {
  if (sub.filter_mode === 'custom') {
    return ruleHasConditions(sub.filter) ? '自定义过滤' : ''
  }
  const group = groups.value.find(item => item.id === sub.group_id)
  return ruleHasConditions(group) ? '组规则' : ''
}

function filterBadgeTitle(sub: Subscription): string {
  return sub.filter_mode === 'custom'
    ? '使用该订阅自己的过滤规则（组规则不生效）'
    : '继承该订阅组的默认规则'
}

function pausedBadge(sub: Subscription): string {
  if (sub.status === 0) return '已暂停'
  if (sub.group.status === 0) return '组已暂停'
  return ''
}

function pausedBadgeTitle(sub: Subscription): string {
  if (sub.status === 0) return '该订阅已暂停'
  return '所属订阅组已暂停，RSS 不会输出该订阅'
}

async function showGroupRss(group: SubscriptionGroup) {
  rssGroup.value = group
  let token = group.rss_token
  if (!token) {
    try {
      const response = await rssApi.regenerateGroupToken(group.id)
      token = response.data.rss_token
      group.rss_token = token
    } catch {
      return
    }
  }
  if (!token) return
  rssUrl.value = buildGroupRssUrl(group.id, token)
  rssDialogVisible.value = true
}

function buildGroupRssUrl(groupId: number, token: string): string {
  const baseUrl = import.meta.env.VITE_API_URL || window.location.origin
  return `${baseUrl}${rssApi.groupFeedUrl(groupId)}?token=${token}`
}

async function handleRegenerateToken() {
  if (!rssGroup.value) return
  try {
    const response = await rssApi.regenerateGroupToken(rssGroup.value.id)
    const token = response.data.rss_token
    rssGroup.value.rss_token = token
    rssUrl.value = buildGroupRssUrl(rssGroup.value.id, token)
    ElMessage.success('已重新生成组 RSS 链接')
  } catch {
    // Error handled by interceptor
  }
}

async function copyRssUrl() {
  try {
    await navigator.clipboard.writeText(rssUrl.value)
    ElMessage.success('已复制到剪贴板')
  } catch {
    ElMessage.error('复制失败，请手动复制')
  }
}

function isOverlayOpen(): boolean {
  if (
    settingsVisible.value ||
    groupDialogVisible.value ||
    rssDialogVisible.value ||
    confirmVisible.value
  ) {
    return true
  }
  return Array.from(document.querySelectorAll<HTMLElement>('.el-overlay')).some(
    overlay => getComputedStyle(overlay).display !== 'none',
  )
}

function handleKeydown(event: KeyboardEvent) {
  if (event.key !== 'Escape' || event.defaultPrevented) return
  if (activePanelId.value === null || isOverlayOpen()) return
  event.preventDefault()
  closePanel()
}

function handleResize() {
  gridColumns.value = gridColumnsForWidth(window.innerWidth)
}

onMounted(() => {
  window.addEventListener('resize', handleResize)
  window.addEventListener('keydown', handleKeydown)
  void fetchData()
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', handleResize)
  window.removeEventListener('keydown', handleKeydown)
})
</script>

<style scoped lang="scss">
.page-header {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  margin-bottom: 20px;

  h2 {
    margin: 0;
  }

  .page-subtitle {
    margin: 4px 0 0;
    color: #909399;
    font-size: 13px;
  }
}

.subscriptions-layout {
  display: flex;
  align-items: flex-start;
  gap: 20px;
}

.group-sidebar {
  display: flex;
  flex-direction: column;
  gap: 6px;
  width: 220px;
  flex-shrink: 0;
}

.group-item {
  width: 100%;
  padding: 12px;
  border: 1px solid #e4e7ed;
  border-radius: 10px;
  background: #fff;
  text-align: left;
  cursor: pointer;
  transition: border-color 0.2s, background 0.2s, box-shadow 0.2s;

  &:hover {
    border-color: var(--el-color-primary-light-5);
  }

  &.active {
    border-color: var(--el-color-primary);
    background: var(--el-color-primary-light-9);
    box-shadow: 0 2px 8px rgba(64, 158, 255, 0.12);
  }

  &.paused {
    .group-item-name {
      color: #909399;
    }
  }

  .group-item-name {
    display: block;
    overflow: hidden;
    color: #303133;
    font-size: 14px;
    font-weight: 600;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .group-item-meta {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-top: 6px;
    color: #909399;
    font-size: 12px;
  }

  .paused-text {
    color: var(--el-color-warning);
  }
}

.group-content {
  flex: 1;
  min-width: 0;
}

.group-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}

.group-title-line {
  display: flex;
  align-items: center;
  gap: 8px;

  h3 {
    margin: 0;
  }
}

.group-description {
  max-width: 620px;
  margin: 6px 0 0;
  color: #909399;
  font-size: 13px;
  line-height: 1.5;
}

.group-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.subscription-grid,
.group-empty {
  margin-top: 16px;
}

.subscription-grid {
  display: grid;
  align-items: start;
  gap: 12px;
  min-width: 0;
}

.paused-alert {
  margin: 16px 0;
}

.hint {
  margin: 0;
  color: #909399;
  font-size: 12px;
  line-height: 1.6;
}

.subscription-card {
  min-width: 0;
  margin-bottom: 0;
  border-radius: 10px;
  cursor: pointer;
  transition: transform 0.2s, box-shadow 0.2s;

  :deep(.el-card__body) {
    padding: 10px;
  }

  &:hover {
    transform: translateY(-4px);
  }

  .cover-wrap {
    position: relative;
    overflow: hidden;
    border-radius: 8px;
    aspect-ratio: 3 / 4;
    background: #f2f3f5;
  }

  .cover {
    display: block;
    width: 100%;
    height: 100%;
    transition: transform 0.3s ease;
  }

  &:hover .cover {
    transform: scale(1.04);
  }

  .status-badge {
    position: absolute;
    top: 8px;
    left: 8px;
    padding: 2px 8px;
    border-radius: 999px;
    font-size: 11px;
    line-height: 16px;
    color: #fff;
    background: rgba(230, 162, 60, 0.92);
    box-shadow: 0 1px 4px rgba(0, 0, 0, 0.2);

    &--paused {
      right: 8px;
      left: auto;
      background: rgba(144, 147, 153, 0.92);
    }
  }

  .info {
    min-width: 0;
    padding: 10px 2px 2px;
  }

  .name {
    display: -webkit-box;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 2;
    overflow: hidden;
    height: 2.6em;
    margin: 0 0 8px;
    color: #303133;
    font-size: 14px;
    font-weight: 600;
    line-height: 1.3;
    word-break: break-word;
  }

  .actions {
    display: flex;
    align-items: center;
    gap: 2px;
    min-width: 0;
    padding: 2px;
    border-radius: 8px;
    background: #f5f7fa;
  }

  .action {
    flex: 1 1 0;
    min-width: 0;
    height: 28px;
    padding: 0 2px;
    border: 0;
    border-radius: 6px;
    background: transparent;
    color: #606266;
    font-family: inherit;
    font-size: 12px;
    line-height: 1;
    white-space: nowrap;
    cursor: pointer;
    transition: background 0.2s, color 0.2s, box-shadow 0.2s;

    &:hover {
      background: #fff;
      color: var(--el-color-primary);
      box-shadow: 0 1px 3px rgba(0, 0, 0, 0.1);
    }

    &:focus-visible {
      outline: 2px solid var(--el-color-primary-light-5);
      outline-offset: 1px;
    }

    &:disabled {
      cursor: not-allowed;
      opacity: 0.65;
    }

    &--manage {
      color: var(--el-color-primary);
      font-weight: 600;
    }

    &--danger:hover {
      background: var(--el-color-danger-light-9);
      color: var(--el-color-danger);
    }
  }
}

.inline-panel {
  grid-column: 1 / -1;
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
  padding: 14px 16px 16px;
  border: 1px solid var(--el-color-primary-light-7);
  border-radius: 10px;
  background: var(--el-color-primary-light-9);
  box-shadow: 0 1px 2px rgba(64, 158, 255, 0.05);
}

.panel-heading {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  min-width: 0;
}

.panel-heading__title {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.panel-kicker {
  color: var(--el-color-primary);
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.02em;
}

.panel-bangumi-link {
  min-width: 0;
  color: #303133;
  font-size: 14px;
  font-weight: 600;
  line-height: 1.4;
  overflow-wrap: anywhere;
  text-decoration: none;

  &:hover {
    color: var(--el-color-primary);
    text-decoration: underline;
  }

  &:focus-visible {
    outline: 2px solid var(--el-color-primary-light-5);
    outline-offset: 2px;
  }
}

.panel-collapse {
  flex: 0 0 auto;
  min-height: 30px;
  padding: 0 10px;
  border: 1px solid var(--el-border-color);
  border-radius: 6px;
  background: rgba(255, 255, 255, 0.78);
  color: #606266;
  font-family: inherit;
  font-size: 12px;
  line-height: 1;
  white-space: nowrap;
  cursor: pointer;
  transition: border-color 0.18s, color 0.18s, background 0.18s;

  &:hover {
    border-color: var(--el-color-primary-light-5);
    background: #fff;
    color: var(--el-color-primary);
  }

  &:focus-visible {
    outline: 2px solid var(--el-color-primary-light-5);
    outline-offset: 2px;
  }
}

.panel-top {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  min-width: 0;
}

.panel-info {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}

.panel-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 24px;
  min-width: 0;
}

.panel-meta__item {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  font-size: 13px;
  line-height: 1.4;

  dt {
    color: #909399;
    font-size: 12px;
    white-space: nowrap;
  }

  dd {
    min-width: 0;
    margin: 0;
    color: #303133;
    overflow-wrap: anywhere;
  }
}

.panel-meta__group {
  font-weight: 600;
}

.status-pill {
  display: inline-flex;
  align-items: center;
  padding: 1px 8px;
  border: 1px solid transparent;
  border-radius: 999px;
  font-size: 12px;
  line-height: 18px;
  white-space: nowrap;

  &--active {
    border-color: var(--el-color-primary-light-5);
    background: #fff;
    color: var(--el-color-primary-dark-2);
  }

  &--paused {
    border-color: var(--el-border-color);
    background: rgba(255, 255, 255, 0.65);
    color: #909399;
  }
}

.panel-hint {
  margin: 0;
  color: #909399;
  font-size: 12px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.panel-actions {
  display: flex;
  flex: 0 0 auto;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  max-width: 280px;
}

.panel-action {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  min-height: 34px;
  padding: 0 11px;
  border: 1px solid var(--el-border-color);
  border-radius: 8px;
  background: #fff;
  color: #606266;
  font-family: inherit;
  font-size: 13px;
  line-height: 1.2;
  text-decoration: none;
  white-space: nowrap;
  cursor: pointer;
  transition: background 0.18s, border-color 0.18s, color 0.18s;

  &:hover:not(:disabled) {
    border-color: var(--el-color-primary-light-5);
    background: #fff;
    color: var(--el-color-primary);
  }

  &:focus-visible {
    outline: 2px solid var(--el-color-primary-light-5);
    outline-offset: 2px;
  }

  &:disabled {
    cursor: not-allowed;
    opacity: 0.65;
  }

  &--primary {
    border-color: var(--el-color-primary-light-5);
    color: var(--el-color-primary);

    &:hover:not(:disabled) {
      background: var(--el-color-primary-light-8);
    }
  }

  &--danger {
    border-color: var(--el-color-danger-light-7);
    color: var(--el-color-danger);

    &:hover:not(:disabled) {
      border-color: var(--el-color-danger-light-5);
      background: var(--el-color-danger-light-9);
      color: var(--el-color-danger);
    }
  }
}

.panel-link {
  color: #606266;

  &:hover {
    color: var(--el-color-primary);
  }
}

.panel-rule {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
  padding-top: 10px;
  border-top: 1px solid rgba(64, 158, 255, 0.14);
}

.panel-rule__heading {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.rule-source-label {
  display: inline-flex;
  padding: 1px 8px;
  border: 1px solid var(--el-color-primary-light-6);
  border-radius: 999px;
  background: #fff;
  color: var(--el-color-primary);
  font-size: 12px;
  font-weight: 600;
  line-height: 18px;
}

.rule-stale-hint {
  color: #909399;
  font-size: 12px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.rule-empty {
  margin: 0;
  color: #909399;
  font-size: 12px;
  line-height: 1.5;
}

.inline-panel-enter-active,
.inline-panel-leave-active {
  transition: opacity 0.16s ease, transform 0.16s ease;
}

.inline-panel-enter-from,
.inline-panel-leave-to {
  opacity: 0;
  transform: translateY(-4px);
}

@media (max-width: 768px) {
  .subscriptions-layout {
    flex-direction: column;
  }

  .group-sidebar {
    flex-direction: row;
    width: 100%;
    overflow-x: auto;
    padding-bottom: 4px;
  }

  .group-item {
    min-width: 150px;
  }

  .group-header {
    flex-direction: column;
  }

  .actions {
    flex-wrap: wrap;
  }

  .subscription-card .action {
    height: 44px;
    padding: 0 4px;
    font-size: 12px;
  }

  .subscription-card .action--manage {
    flex: 1 0 100%;
  }

  .inline-panel {
    padding: 12px;
  }

  .panel-top {
    flex-direction: column;
    gap: 12px;
  }

  .panel-info {
    width: 100%;
  }

  .panel-meta {
    flex-direction: column;
    align-items: flex-start;
    gap: 6px;
  }

  .panel-actions {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    width: 100%;
    max-width: none;
    justify-content: stretch;
  }

  .panel-action {
    width: 100%;
    min-height: 44px;
    padding: 0 8px;
    font-size: 13px;
    white-space: normal;
    text-align: center;
  }

  .panel-collapse {
    min-height: 44px;
    padding: 0 12px;
  }

  .panel-bangumi-link {
    display: inline-flex;
    align-items: center;
    min-height: 44px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .inline-panel-enter-active,
  .inline-panel-leave-active,
  .subscription-card,
  .subscription-card .cover,
  .subscription-card .action,
  .panel-collapse,
  .panel-action {
    transition: none !important;
  }

  .subscription-card:hover {
    transform: none;
  }

  .subscription-card:hover .cover {
    transform: none;
  }
}
</style>
