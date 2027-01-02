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
          <div class="group-heading">
            <div class="group-identity">
              <div class="group-title-line">
                <h3
                  :id="groupTitleId(selectedGroup.id)"
                  class="group-name"
                  tabindex="-1"
                  :title="selectedGroup.name"
                >
                  {{ selectedGroup.name }}
                </h3>
                <span class="group-count">{{ groupSubscriptions.length }} 部订阅</span>
              </div>
              <p
                v-if="selectedGroup.description"
                class="group-description"
                :title="selectedGroup.description"
              >
                {{ selectedGroup.description }}
              </p>
              <p class="group-rule-summary">
                <span class="group-rule-label">默认规则：</span>
                <span class="group-rule-text" :title="groupRuleSummary">{{ groupRuleSummary }}</span>
              </p>
            </div>
            <div class="group-actions">
              <el-tooltip content="组 RSS" placement="bottom" :trigger-keys="[]">
                <button
                  :id="groupRssButtonId(selectedGroup.id)"
                  type="button"
                  class="group-action group-action--rss"
                  aria-label="组 RSS"
                  @click="showGroupRss(selectedGroup)"
                >
                  <svg
                    class="group-action__icon group-action__icon--feed"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    stroke-width="2"
                    stroke-linecap="round"
                    aria-hidden="true"
                  >
                    <circle cx="5" cy="19" r="1.8" fill="currentColor" stroke="none" />
                    <path d="M4 12a8 8 0 0 1 8 8" />
                    <path d="M4 4a16 16 0 0 1 16 16" />
                  </svg>
                  <span class="group-action__label">RSS</span>
                </button>
              </el-tooltip>
              <el-tooltip content="组设置" placement="bottom" :trigger-keys="[]">
                <button
                  :id="groupSettingsButtonId(selectedGroup.id)"
                  type="button"
                  class="group-action group-action--settings"
                  aria-label="组设置"
                  @click="openEditGroup(selectedGroup)"
                >
                  <el-icon class="group-action__icon" aria-hidden="true"><Setting /></el-icon>
                  <span class="group-action__label group-action__label--settings">组设置</span>
                </button>
              </el-tooltip>
            </div>
          </div>
          <div class="group-status-line">
            <button
              ref="groupSwitchRef"
              type="button"
              role="switch"
              class="group-switch"
              :class="{
                'is-on': selectedGroup.status === 1,
                'is-busy': pendingGroupId === selectedGroup.id,
              }"
              :aria-checked="selectedGroup.status === 1"
              aria-label="分组启用"
              :disabled="pendingGroupId === selectedGroup.id"
              :aria-busy="pendingGroupId === selectedGroup.id"
              @click="toggleGroupStatus"
            >
              <span class="group-switch__track" aria-hidden="true">
                <span class="group-switch__thumb"></span>
              </span>
              <span class="group-switch__label">分组启用</span>
              <el-icon
                v-if="pendingGroupId === selectedGroup.id"
                class="group-switch__spinner is-loading"
                aria-hidden="true"
              >
                <Loading />
              </el-icon>
            </button>
            <span
              v-if="selectedGroup.status === 0"
              class="group-paused-note"
              role="status"
              title="组 RSS 返回 404；用户级「全部订阅」RSS 也会跳过本组。组内订阅配置与规则会保留。"
            >
              <el-icon aria-hidden="true"><WarningFilled /></el-icon>
              <span>已暂停 · 组 RSS 暂不可用</span>
            </span>
            <span v-if="errorByGroup[selectedGroup.id]" class="group-status-error" role="alert">
              {{ errorByGroup[selectedGroup.id] }}
            </span>
          </div>
        </div>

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
            :class="{ 'subscription-card--active': activePanelId === sub.id }"
            :id="subscriptionCardId(sub.id)"
            shadow="hover"
          >
            <div
              :id="manageTriggerId(sub.id)"
              class="card-main"
              role="button"
              tabindex="0"
              :aria-expanded="activePanelId === sub.id"
              :aria-controls="activePanelId === sub.id ? managePanelId(sub.id) : undefined"
              :aria-label="cardMainAriaLabel(sub)"
              @click="togglePanel(sub)"
              @keydown="handleCardKeydown($event, sub)"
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
              </div>
            </div>
            <div class="actions" @click.stop>
              <el-tooltip content="查看番剧详情" placement="top" :trigger-keys="[]">
                <button
                  type="button"
                  class="action action--detail"
                  aria-label="查看番剧详情"
                  @click.stop="openDetail(sub)"
                >
                  <span>查看详情</span>
                  <el-icon class="detail-icon" aria-hidden="true">
                    <TopRight />
                  </el-icon>
                </button>
              </el-tooltip>
              <button
                type="button"
                class="action"
                title="订阅设置：所属组、过滤规则与暂停"
                @click.stop="openSettings(sub)"
              >
                设置
              </button>
              <button
                type="button"
                class="action action--danger"
                :title="deletingId === sub.id ? '正在取消订阅' : '取消订阅'"
                :disabled="deletingId !== null"
                :aria-busy="deletingId === sub.id"
                @click.stop="requestUnsubscribe(sub)"
              >
                取消
              </button>
            </div>
          </el-card>

          <Transition v-if="!isMobile" name="inline-panel" mode="out-in">
            <section
              v-if="activePanel && !isMobile"
              :id="managePanelId(activePanel.id)"
              :key="activePanel.id"
              class="inline-panel"
              :style="{ gridRowStart: String(activePanelRowStart) }"
              role="region"
              :aria-label="`订阅管理：${activePanel.bangumi.name}`"
            >
              <SubscriptionWorkspace
                :subscription="activePanel"
                :group="activeGroup"
                :mobile="false"
                :refresh-token="workspaceRefreshToken"
                :deleting="deletingId === activePanel.id"
                :delete-locked="deletingId !== null"
                @close="closePanel(activePanel.id)"
                @edit-rules="openSettings(activePanel, true)"
                @unsubscribe="requestUnsubscribe(activePanel)"
                @updated="handleWorkspaceUpdated"
              />
            </section>
          </Transition>
        </div>
      </section>
    </div>

    <Teleport to="body">
      <Transition name="mobile-workspace">
        <div
          v-if="isMobile && mobileDrawerVisible && mobilePanel"
          class="mobile-workspace-overlay"
          role="presentation"
        >
          <div
            :id="managePanelId(mobilePanel.id)"
            class="mobile-workspace-drawer"
            role="dialog"
            tabindex="-1"
            aria-modal="true"
            :aria-label="`订阅管理：${mobilePanel.bangumi.name}`"
            @keydown="handleMobileDrawerKeydown"
          >
            <SubscriptionWorkspace
              :subscription="mobilePanel"
              :group="mobilePanelGroup"
              :mobile="true"
              :refresh-token="workspaceRefreshToken"
              :deleting="deletingId === mobilePanel.id"
              :delete-locked="deletingId !== null"
              @close="closePanel(mobilePanel.id)"
              @edit-rules="openSettings(mobilePanel, true)"
              @unsubscribe="requestUnsubscribe(mobilePanel)"
              @updated="handleWorkspaceUpdated"
              @vue:mounted="handleMobileWorkspaceMounted"
            />
          </div>
        </div>
      </Transition>
    </Teleport>

    <el-dialog
      v-model="rssDialogVisible"
      :title="`组 RSS · ${rssGroup?.name || ''}`"
      width="min(520px, calc(100vw - 24px))"
      @closed="handleRssDialogClosed"
    >
      <p>将以下链接添加到 RSS 阅读器或下载工具中：</p>
      <el-input v-model="rssUrl" type="textarea" :rows="3" readonly style="margin-bottom: 12px" />
      <el-alert
        v-if="rssGroup?.status === 0"
        type="warning"
        :closable="false"
        show-icon
        title="该组已暂停，组 RSS 暂不可用"
        description="暂停期间该 feed 返回 404；启用组后本提示消失，链接恢复可用。"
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
      :can-delete="groups.length > 1"
      :subscription-count="editingGroup ? subscriptionsByGroup.get(editingGroup.id)?.length || 0 : 0"
      @saved="handleGroupSaved"
      @deleted="handleGroupDeleted"
      @closed="handleGroupDialogClosed"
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
import SubscriptionGroupDialog from '@/components/SubscriptionGroupDialog.vue'
import SubscriptionSettingsDialog from '@/components/SubscriptionSettingsDialog.vue'
import SubscriptionWorkspace from '@/components/SubscriptionWorkspace.vue'
import type { Subscription, SubscriptionGroup } from '@/types'
import { coverThumb } from '@/utils/cover'
import { parseCommaList, parseSubtitleGroups, ruleHasConditions } from '@/utils/filter'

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
const confirmVisible = ref(false)
const deletingId = ref<number | null>(null)
const workspaceRefreshToken = ref(0)
const mobileDrawerVisible = ref(false)
const groupSwitchRef = ref<HTMLButtonElement | null>(null)
const pendingGroupIds = ref<number[]>([])
const errorByGroup = ref<Record<number, string>>({})
const isMobile = ref(window.innerWidth < 768)
let pendingMobileFocusId: number | null = null
let mobileCloseTimer: number | null = null
let pendingSettingsFocus: { index: number; groupId: number } | null = null
let groupDialogOpener: HTMLElement | null = null
let rssDialogOpener: HTMLElement | null = null
let pendingGroupDeleteFocus = false
let pendingGroupDeleteTask: Promise<void> | null = null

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

// 按组记录切换中状态：切换到别的组时不会显示上一个组的 spinner。
const pendingGroupId = computed<number | null>(() => {
  const groupId = selectedGroup.value?.id
  return groupId !== undefined && pendingGroupIds.value.includes(groupId) ? groupId : null
})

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

const groupRuleSummary = computed(() => {
  const group = selectedGroup.value
  if (!group || !ruleHasConditions(group)) return '不过滤'
  const parts: string[] = []
  const include = parseCommaList(group.include_keywords)
  const exclude = parseCommaList(group.exclude_keywords)
  const subtitleGroups = parseCommaList(group.subtitle_groups)
  const languages = parseCommaList(group.language)
  if (include.length) parts.push(`包含 ${include.join('、')}`)
  if (exclude.length) parts.push(`排除 ${exclude.join('、')}`)
  if (subtitleGroups.length) parts.push(`字幕组 ${subtitleGroups.join('、')}`)
  if (languages.length) parts.push(`语言 ${languages.join('、')}`)
  if (group.min_episode !== null && group.min_episode !== undefined) {
    if (group.max_episode !== null && group.max_episode !== undefined) {
      parts.push(`集数 ${group.min_episode}–${group.max_episode}`)
    } else {
      parts.push(`集数 ≥ ${group.min_episode}`)
    }
  } else if (group.max_episode !== null && group.max_episode !== undefined) {
    parts.push(`集数 ≤ ${group.max_episode}`)
  }
  if (group.regex_pattern) parts.push(`正则 ${group.regex_pattern}`)
  return parts.join(' · ')
})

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

const mobilePanel = computed(() => activePanel.value)
const mobilePanelGroup = computed(() => activeGroup.value)

const activePanelIndex = computed(() => {
  const sub = activePanel.value
  return sub ? groupSubscriptions.value.findIndex(item => item.id === sub.id) : -1
})

const activePanelRowStart = computed(() => {
  if (activePanelIndex.value < 0) return 2
  return Math.floor(activePanelIndex.value / gridColumns.value) + 2
})

function manageTriggerId(subscriptionId: number): string {
  return `subscription-manage-trigger-${subscriptionId}`
}

function managePanelId(subscriptionId: number): string {
  return `subscription-manage-panel-${subscriptionId}`
}

function subscriptionCardId(subscriptionId: number): string {
  return `subscription-card-${subscriptionId}`
}

function groupTitleId(groupId: number): string {
  return `subscription-group-title-${groupId}`
}

function groupRssButtonId(groupId: number): string {
  return `subscription-group-rss-${groupId}`
}

function groupSettingsButtonId(groupId: number): string {
  return `subscription-group-settings-${groupId}`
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
    const pendingStatuses = pendingGroupIds.value
      .map(id => [id, groups.value.find(group => group.id === id)?.status] as const)
      .filter((entry): entry is readonly [number, number] => entry[1] !== undefined)
    groups.value = groupsResponse.data
    for (const [groupId, status] of pendingStatuses) {
      const target = groups.value.find(group => group.id === groupId)
      if (target) target.status = status
    }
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
      mobileDrawerVisible.value = false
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

function currentOpener(): HTMLElement | null {
  const active = document.activeElement
  return active instanceof HTMLElement && active !== document.body ? active : null
}

function openCreateGroup() {
  groupDialogOpener = currentOpener()
  pendingGroupDeleteFocus = false
  editingGroup.value = null
  groupDialogVisible.value = true
}

function openEditGroup(group: SubscriptionGroup) {
  groupDialogOpener = currentOpener() || document.getElementById(groupSettingsButtonId(group.id))
  pendingGroupDeleteFocus = false
  editingGroup.value = group
  groupDialogVisible.value = true
}

async function handleGroupSaved(group?: SubscriptionGroup) {
  await fetchData({ silent: activePanelId.value !== null })
  if (group?.id && groups.value.some(item => item.id === group.id)) {
    selectGroup(group.id)
  }
  if (activePanelId.value !== null) workspaceRefreshToken.value += 1
}

async function toggleGroupStatus() {
  const group = selectedGroup.value
  if (!group || pendingGroupIds.value.includes(group.id)) return
  const requestGroupId = group.id
  const restoreSwitchFocus = document.activeElement === groupSwitchRef.value
  const previousStatus = group.status
  const nextStatus = previousStatus === 1 ? 0 : 1
  pendingGroupIds.value = [...pendingGroupIds.value, requestGroupId]
  setGroupStatusError(requestGroupId, '')
  group.status = nextStatus
  try {
    const response = await groupApi.update(requestGroupId, { status: nextStatus })
    if (response.data && typeof response.data === 'object') {
      const target = groups.value.find(item => item.id === requestGroupId)
      if (target) Object.assign(target, response.data)
    }
    ElMessage.success(nextStatus === 1 ? '订阅组已启用' : '订阅组已暂停')
    await fetchData({ silent: true })
  } catch {
    // 失败回滚到切换前状态，并保留可读的行内提示（同时拦截器会给出错误提示）。
    const target = groups.value.find(item => item.id === requestGroupId)
    if (target) target.status = previousStatus
    else group.status = previousStatus
    setGroupStatusError(requestGroupId, '分组状态更新失败，已恢复原状态')
  } finally {
    pendingGroupIds.value = pendingGroupIds.value.filter(id => id !== requestGroupId)
    if (restoreSwitchFocus && selectedGroupId.value === requestGroupId) {
      await nextTick()
      if (document.activeElement === document.body || document.activeElement === null) {
        groupSwitchRef.value?.focus({ preventScroll: true })
      }
    }
  }
}

function setGroupStatusError(groupId: number, message: string) {
  const next = { ...errorByGroup.value }
  if (message) next[groupId] = message
  else delete next[groupId]
  errorByGroup.value = next
}

function handleGroupDeleted(group: SubscriptionGroup) {
  pendingGroupDeleteFocus = true
  const wasSelected = selectedGroupId.value === group.id
  if (wasSelected) {
    selectedGroupId.value = null
    activePanelId.value = null
    mobileDrawerVisible.value = false
  }
  pendingGroupDeleteTask = (async () => {
    await fetchData()
    if (!wasSelected) return
    const next = groups.value[0]
    if (next) {
      selectedGroupId.value = next.id
      router.replace({ query: { ...route.query, group: String(next.id) } })
    }
  })()
}

function focusSelectedGroupTitle() {
  const group = selectedGroup.value
  if (group) {
    const title = document.getElementById(groupTitleId(group.id))
    title?.focus({ preventScroll: true })
    title?.scrollIntoView({ block: 'nearest' })
    return
  }
  document.querySelector<HTMLElement>('.group-item')?.focus({ preventScroll: true })
}

function handleGroupDialogClosed() {
  if (pendingGroupDeleteFocus) {
    const task = pendingGroupDeleteTask
    pendingGroupDeleteTask = null
    pendingGroupDeleteFocus = false
    groupDialogOpener = null
    void (async () => {
      if (task) await task
      await nextTick()
      focusSelectedGroupTitle()
    })()
    return
  }
  const opener = groupDialogOpener
  groupDialogOpener = null
  void nextTick(() => {
    const fallback = selectedGroupId.value !== null
      ? document.getElementById(groupSettingsButtonId(selectedGroupId.value))
      : null
    const target = opener && opener.isConnected ? opener : fallback
    if (target && !(target as HTMLButtonElement).disabled) {
      target.focus({ preventScroll: true })
      return
    }
    focusSelectedGroupTitle()
  })
}

function openSettings(sub: Subscription, fromPanel = false) {
  pendingSettingsFocus = null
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
  const target = settingsTarget.value
  const shouldRefreshWorkspace = Boolean(target && activePanelId.value === target.id)
  const previousIndex = target
    ? groupSubscriptions.value.findIndex(sub => sub.id === target.id)
    : -1
  // 原地刷新，不回到骨架屏，保持内联面板/抽屉、当前 tab 与滚动位置。
  await fetchData({ silent: true })
  if (target && !groupSubscriptions.value.some(sub => sub.id === target.id)) {
    pendingSettingsFocus = { index: previousIndex, groupId: target.group_id }
  } else {
    pendingSettingsFocus = null
  }
  if (shouldRefreshWorkspace) workspaceRefreshToken.value += 1
}

function handleSettingsClosed() {
  const originId = settingsOriginPanelId.value
  settingsOriginPanelId.value = null
  if (pendingSettingsFocus) {
    const { index, groupId } = pendingSettingsFocus
    pendingSettingsFocus = null
    void nextTick(() => {
      const list = groupSubscriptions.value
      if (list.length > 0) {
        const next = list[Math.min(Math.max(index, 0), list.length - 1)]
        const trigger = document.getElementById(manageTriggerId(next.id))
        const card = document.getElementById(subscriptionCardId(next.id))
        trigger?.focus({ preventScroll: true })
        card?.scrollIntoView({ block: 'nearest' })
        return
      }
      document.getElementById(groupTitleId(groupId))?.focus({ preventScroll: true })
    })
    return
  }
  if (originId === null) return
  if (activePanelId.value !== originId) return
  if (!groupSubscriptions.value.some(sub => sub.id === originId)) return

  void nextTick(() => {
    document
      .getElementById(`subscription-edit-rules-${originId}`)
      ?.focus({ preventScroll: true })
  })
}

async function focusManageTrigger(subscriptionId: number) {
  await nextTick()
  const trigger = document.getElementById(manageTriggerId(subscriptionId))
  trigger?.focus({ preventScroll: true })
}

function handleCardKeydown(event: KeyboardEvent, sub: Subscription) {
  if (event.key !== 'Enter' && event.key !== ' ') return
  event.preventDefault()
  if (event.repeat) return
  togglePanel(sub)
}

function openDetail(sub: Subscription) {
  void router.push(`/bangumi/${sub.bangumi.id}`)
}

function togglePanel(sub: Subscription) {
  if (activePanelId.value === sub.id) {
    closePanel(sub.id)
    return
  }
  activePanelId.value = sub.id
  if (isMobile.value) {
    mobileDrawerVisible.value = true
  } else {
    void focusManageTrigger(sub.id)
  }
}

function closePanel(subscriptionId = activePanelId.value) {
  if (subscriptionId === null) return
  if (isMobile.value) {
    pendingMobileFocusId = subscriptionId
    if (activePanelId.value === subscriptionId) activePanelId.value = null
    mobileDrawerVisible.value = false
    // 等全屏面板过渡结束（或 reduced-motion 立即）后再恢复原卡片/触发按钮焦点。
    if (mobileCloseTimer !== null) window.clearTimeout(mobileCloseTimer)
    mobileCloseTimer = window.setTimeout(() => {
      mobileCloseTimer = null
      restoreMobileFocus()
    }, prefersReducedMotion() ? 0 : 200)
    return
  }
  if (activePanelId.value === subscriptionId) activePanelId.value = null
  void focusManageTrigger(subscriptionId)
}

function prefersReducedMotion(): boolean {
  return window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false
}

function restoreMobileFocus() {
  if (activePanelId.value !== null) return
  const focusId = pendingMobileFocusId
  pendingMobileFocusId = null
  if (focusId === null) return
  void nextTick(() => {
    const trigger = document.getElementById(manageTriggerId(focusId))
    if (trigger) {
      trigger.focus({ preventScroll: true })
    } else {
      focusSelectedGroupTitle()
    }
  })
}

function handleMobileWorkspaceMounted() {
  // 全屏面板挂载后把初始焦点放到抽屉容器，使首个 Tab 命中顶部“收起/返回”按钮。
  void nextTick(() => {
    const drawer = document.querySelector<HTMLElement>('.mobile-workspace-drawer')
    drawer?.focus({ preventScroll: true })
  })
}

function hasVisibleElOverlay(): boolean {
  return Array.from(document.querySelectorAll<HTMLElement>('.el-overlay')).some(
    overlay => getComputedStyle(overlay).display !== 'none',
  )
}

function handleMobileDrawerKeydown(event: KeyboardEvent) {
  if (event.key !== 'Tab') return
  // 上层设置抽屉/确认框打开时，由上层自己的焦点管理负责。
  if (hasVisibleElOverlay()) return

  const root = event.currentTarget as HTMLElement | null
  if (!root) return
  const focusable = Array.from(
    root.querySelectorAll<HTMLElement>(
      'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
    ),
  ).filter(element => element.offsetParent !== null)
  if (focusable.length === 0) {
    event.preventDefault()
    return
  }

  const active = document.activeElement as HTMLElement | null
  const first = focusable[0]
  const last = focusable[focusable.length - 1]
  if (event.shiftKey) {
    if (!active || active === root || active === first || !root.contains(active)) {
      event.preventDefault()
      last.focus()
    }
    return
  }
  if (active === last || !active || !root.contains(active)) {
    event.preventDefault()
    first.focus()
  }
}

function handleWorkspaceUpdated(updated: Subscription) {
  const target = subscriptions.value.find(item => item.id === updated?.id)
  if (target && updated && typeof updated === 'object') {
    Object.assign(target, updated)
  }
}

function handleWorkspaceUnsubscribed(sub: Subscription) {
  const index = groupSubscriptions.value.findIndex(item => item.id === sub.id)
  const nextSub = groupSubscriptions.value[index + 1] || groupSubscriptions.value[index - 1] || null
  const groupId = sub.group_id

  subscriptions.value = subscriptions.value.filter(item => item.id !== sub.id)
  if (activePanelId.value === sub.id) {
    activePanelId.value = null
    pendingMobileFocusId = null
    mobileDrawerVisible.value = false
  }

  void nextTick(() => {
    if (nextSub) {
      const trigger = document.getElementById(manageTriggerId(nextSub.id))
      const card = document.getElementById(subscriptionCardId(nextSub.id))
      trigger?.focus({ preventScroll: true })
      card?.scrollIntoView({ block: 'nearest' })
      return
    }
    document.getElementById(groupTitleId(groupId))?.focus({ preventScroll: true })
  })
}

async function requestUnsubscribe(sub: Subscription) {
  // 卡片“取消”与工作区内“取消订阅”共用父级 deletingId 互斥锁：
  // 确认框或延迟 DELETE 期间两个入口都会禁用/忽略再次触发。
  if (deletingId.value !== null) return
  deletingId.value = sub.id
  confirmVisible.value = true
  try {
    await ElMessageBox.confirm(`确定取消订阅「${sub.bangumi.name}」？`, '取消订阅', {
      type: 'warning',
      confirmButtonText: '取消订阅',
      cancelButtonText: '保留',
    })
  } catch {
    if (deletingId.value === sub.id) deletingId.value = null
    return
  } finally {
    confirmVisible.value = false
  }

  try {
    await subscriptionApi.delete(sub.id)
    ElMessage.success('取消订阅成功')
    handleWorkspaceUnsubscribed(sub)
  } catch {
    // Error handled by interceptor; keep card and workspace.
  } finally {
    if (deletingId.value === sub.id) deletingId.value = null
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

function cardMainAriaLabel(sub: Subscription): string {
  const badges = [filterBadge(sub), pausedBadge(sub)].filter(Boolean)
  const badgeSummary = badges.length ? `，${badges.join('，')}` : ''
  const action = activePanelId.value === sub.id ? '收起' : '展开'
  return `${sub.bangumi.name}${badgeSummary}：${action}订阅工作区`
}

async function showGroupRss(group: SubscriptionGroup) {
  rssDialogOpener = currentOpener() || document.getElementById(groupRssButtonId(group.id))
  rssGroup.value = group
  let token = group.rss_token
  if (!token) {
    try {
      const response = await rssApi.regenerateGroupToken(group.id)
      token = response.data.rss_token
      group.rss_token = token
    } catch {
      rssDialogOpener = null
      return
    }
  }
  if (!token) {
    rssDialogOpener = null
    return
  }
  rssUrl.value = buildGroupRssUrl(group.id, token)
  rssDialogVisible.value = true
}

function handleRssDialogClosed() {
  const opener = rssDialogOpener
  rssDialogOpener = null
  const fallbackId = selectedGroupId.value !== null ? groupRssButtonId(selectedGroupId.value) : ''
  void nextTick(() => {
    const target = opener && opener.isConnected
      ? opener
      : document.getElementById(fallbackId)
    target?.focus({ preventScroll: true })
  })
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
    confirmVisible.value ||
    (isMobile.value && mobileDrawerVisible.value)
  ) {
    return true
  }
  return Array.from(document.querySelectorAll<HTMLElement>('.el-overlay')).some(
    overlay => getComputedStyle(overlay).display !== 'none',
  )
}

function handleKeydown(event: KeyboardEvent) {
  if (event.key !== 'Escape' || event.defaultPrevented) return
  if (activePanelId.value === null) return
  if (isMobile.value) {
    if (!mobileDrawerVisible.value) return
    if (settingsVisible.value || confirmVisible.value) return
    if (hasVisibleElOverlay()) return
    event.preventDefault()
    closePanel()
    return
  }
  if (isOverlayOpen()) return
  event.preventDefault()
  closePanel()
}

function handleResize() {
  const width = window.innerWidth
  gridColumns.value = gridColumnsForWidth(width)
  const nextMobile = width < 768
  if (nextMobile === isMobile.value) return
  isMobile.value = nextMobile
  if (mobileCloseTimer !== null) {
    window.clearTimeout(mobileCloseTimer)
    mobileCloseTimer = null
  }
  if (nextMobile && activePanelId.value !== null) {
    mobileDrawerVisible.value = true
  } else if (!nextMobile) {
    mobileDrawerVisible.value = false
  }
}

onMounted(() => {
  window.addEventListener('resize', handleResize)
  window.addEventListener('keydown', handleKeydown)
  void fetchData()
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', handleResize)
  window.removeEventListener('keydown', handleKeydown)
  if (mobileCloseTimer !== null) window.clearTimeout(mobileCloseTimer)
})
</script>

<style scoped lang="scss">
.page-container {
  padding-bottom: 32px;
}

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
  flex-direction: column;
  gap: 10px;
  min-width: 0;
  padding: 14px 16px;
  border: 1px solid var(--el-border-color-lighter);
  border-bottom-color: var(--el-border-color);
  border-radius: 12px;
  background: #fff;
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.02);
}

.group-heading {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px 16px;
  min-width: 0;
}

.group-identity {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.group-title-line {
  display: flex;
  align-items: baseline;
  gap: 10px;
  min-width: 0;
}

.group-name {
  flex: 0 1 auto;
  min-width: 0;
  margin: 0;
  overflow: hidden;
  color: var(--el-text-color-primary);
  font-size: 19px;
  font-weight: 600;
  line-height: 1.35;
  text-overflow: ellipsis;
  white-space: nowrap;

  &:focus-visible {
    outline: 2px solid var(--el-color-primary-light-5);
    outline-offset: 2px;
    border-radius: 4px;
  }
}

.group-count {
  flex: 0 0 auto;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  line-height: 1.5;
  white-space: nowrap;
}

.group-description {
  margin: 0;
  overflow: hidden;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  line-height: 1.5;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.group-rule-summary {
  display: flex;
  align-items: baseline;
  min-width: 0;
  margin: 0;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  line-height: 1.5;
}

.group-rule-label {
  flex: 0 0 auto;
  white-space: nowrap;
}

.group-rule-text {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.group-actions {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 8px;
}

.group-action {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  height: 36px;
  padding: 0 12px;
  border: 1px solid var(--el-border-color);
  border-radius: 8px;
  background: #fff;
  color: var(--el-text-color-regular);
  font-family: inherit;
  font-size: 13px;
  line-height: 1;
  white-space: nowrap;
  cursor: pointer;
  transition: background 0.16s, border-color 0.16s, color 0.16s;

  &:hover {
    border-color: var(--el-color-primary-light-5);
    background: var(--el-color-primary-light-9);
    color: var(--el-color-primary-dark-2);
  }

  &:focus-visible {
    outline: 2px solid var(--el-color-primary-light-5);
    outline-offset: 2px;
  }
}

.group-action--rss {
  border-color: var(--el-color-primary-light-7);
  background: var(--el-color-primary-light-9);
  color: var(--el-color-primary-dark-2);
  font-weight: 600;

  &:hover {
    border-color: var(--el-color-primary-light-5);
    background: var(--el-color-primary-light-8);
    color: var(--el-color-primary);
  }
}

.group-action__icon {
  flex: 0 0 auto;
  font-size: 15px;
}

.group-action__icon--feed {
  width: 15px;
  height: 15px;
}

.group-status-line {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 10px;
  min-width: 0;
}

.group-switch {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-height: 36px;
  padding: 0 2px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--el-text-color-regular);
  font-family: inherit;
  font-size: 13px;
  line-height: 1;
  cursor: pointer;

  &:focus-visible {
    outline: 2px solid var(--el-color-primary-light-5);
    outline-offset: 2px;
  }

  &:disabled {
    cursor: progress;
    opacity: 0.7;
  }
}

.group-switch__track {
  position: relative;
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  width: 34px;
  height: 18px;
  padding: 2px;
  border-radius: 999px;
  background: #c0c4cc;
  transition: background 0.18s ease;
}

.group-switch__thumb {
  width: 14px;
  height: 14px;
  border-radius: 50%;
  background: #fff;
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.2);
  transition: transform 0.18s ease;
}

.group-switch.is-on .group-switch__track {
  background: var(--el-color-primary);
}

.group-switch.is-on .group-switch__thumb {
  transform: translateX(16px);
}

.group-switch__label {
  white-space: nowrap;
}

.group-switch__spinner {
  font-size: 12px;
  color: var(--el-color-primary);
}

.group-paused-note {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  min-width: 0;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  line-height: 1.5;
  overflow-wrap: anywhere;

  .el-icon {
    flex: 0 0 auto;
    color: var(--el-color-warning);
    font-size: 13px;
  }
}

.group-status-error {
  color: var(--el-color-danger);
  font-size: 12px;
  line-height: 1.5;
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
  transition: transform 0.2s, box-shadow 0.2s;

  :deep(.el-card__body) {
    padding: 10px;
  }

  &:hover {
    transform: translateY(-4px);
  }

  .card-main {
    display: block;
    width: 100%;
    padding: 0;
    border: 0;
    border-radius: 8px;
    background: transparent;
    color: inherit;
    font: inherit;
    text-align: left;
    cursor: pointer;

    &:focus-visible {
      outline: 2px solid var(--el-color-primary-light-5);
      outline-offset: 2px;
    }

    &:hover .name {
      color: var(--el-color-primary);
    }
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
    transition: color 0.16s ease;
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

    &--detail {
      display: inline-flex;
      flex: 0 0 auto;
      align-items: center;
      justify-content: center;
      gap: 2px;
      color: var(--el-color-primary-dark-2);
      font-weight: 600;
    }

    &--danger:hover {
      background: var(--el-color-danger-light-9);
      color: var(--el-color-danger);
    }
  }
}

.subscription-card {
  transition: transform 0.2s, box-shadow 0.2s, border-color 0.18s;

  &.subscription-card--active {
    border-color: var(--el-color-primary);
    box-shadow: 0 0 0 1px var(--el-color-primary-light-5), 0 4px 14px rgba(64, 158, 255, 0.12);

    .card-main .name {
      color: var(--el-color-primary-dark-2);
    }
  }

  .detail-icon {
    font-size: 11px;
  }
}

.inline-panel {
  grid-column: 1 / -1;
  min-width: 0;
  margin-bottom: 30px;
  border: 1px solid var(--el-color-primary-light-6);
  border-radius: 12px;
  background: #fff;
  box-shadow: 0 2px 8px rgba(64, 158, 255, 0.06);
  overflow: hidden;
  transition: opacity 0.2s ease, transform 0.2s ease;
}

.inline-panel-enter-active,
.inline-panel-leave-active {
  transition: opacity 0.2s ease, transform 0.2s ease;
}

.inline-panel-enter-from,
.inline-panel-leave-to {
  opacity: 0;
  transform: translateY(-4px);
}

@media (max-width: 767px) {
  .page-container {
    padding-bottom: 24px;
    padding-bottom: calc(24px + env(safe-area-inset-bottom, 0px));
  }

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

  .group-content {
    width: 100%;
  }

  .group-header {
    padding: 12px 14px;
  }

  .group-name {
    font-size: 18px;
  }

  .group-description {
    display: none;
  }

  .group-action {
    height: 44px;
    padding: 0 12px;
  }

  .group-action--settings {
    width: 44px;
    padding: 0;
  }

  .group-action__label--settings {
    display: none;
  }

  .group-switch {
    min-height: 44px;
  }

  .actions {
    flex-wrap: wrap;
  }

  .subscription-card .action {
    height: 44px;
    padding: 0 4px;
    font-size: 12px;
  }

  .subscription-card .action--detail {
    flex: 1 0 100%;
  }

  .inline-panel {
    margin-bottom: 24px;
  }
}

.mobile-workspace-overlay {
  position: fixed;
  inset: 0;
  height: 100%;
  height: 100dvh;
  z-index: 2000;
  display: flex;
  background: #fff;
}

.mobile-workspace-drawer {
  display: flex;
  flex-direction: column;
  width: 100%;
  height: 100%;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
  background: #fff;
}

.mobile-workspace-drawer > :deep(.ws) {
  flex: 1 1 auto;
  width: 100%;
  height: 100%;
  min-height: 0;
}

.mobile-workspace-enter-active,
.mobile-workspace-leave-active {
  transition: opacity 0.2s ease;
}

.mobile-workspace-enter-active .mobile-workspace-drawer,
.mobile-workspace-leave-active .mobile-workspace-drawer {
  transition: transform 0.2s ease;
}

.mobile-workspace-enter-from,
.mobile-workspace-leave-to {
  opacity: 0;
}

.mobile-workspace-enter-from .mobile-workspace-drawer,
.mobile-workspace-leave-to .mobile-workspace-drawer {
  transform: translateY(16px);
}

@media (prefers-reduced-motion: reduce) {
  .inline-panel,
  .inline-panel-enter-active,
  .inline-panel-leave-active,
  .mobile-workspace-enter-active,
  .mobile-workspace-leave-active,
  .mobile-workspace-enter-active .mobile-workspace-drawer,
  .mobile-workspace-leave-active .mobile-workspace-drawer,
  .subscription-card,
  .subscription-card .card-main,
  .subscription-card .card-main .name,
  .subscription-card .cover,
  .subscription-card .action,
  .group-action,
  .group-switch__track,
  .group-switch__thumb {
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
