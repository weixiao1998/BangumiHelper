<template>
  <span
    v-if="recentSeasons.length"
    ref="rootRef"
    class="season-display"
    @pointerenter="handleAreaPointerEnter"
    @pointerleave="handleAreaPointerLeave"
    @focusout="handleFocusOut"
  >
    <el-tag type="info" size="small" class="season-tag season-summary-tag">
      <span class="season-summary-text" :title="summaryText">{{ summaryText }}</span>
      <button
        v-if="hasOverflow"
        ref="triggerRef"
        type="button"
        class="season-more-trigger"
        :aria-label="`查看全部 ${allSeasons.length} 个季度`"
        :aria-expanded="isOpen"
        :aria-controls="isOpen ? popoverId : undefined"
        @keydown="handleTabKeyDown"
        @click.stop="togglePopover"
      >
        ⋯
      </button>
    </el-tag>
    <Teleport to="body">
      <div
        v-if="isOpen"
        :id="popoverId"
        ref="popoverRef"
        class="season-popover"
        role="region"
        :aria-label="`全部季度 · ${allSeasons.length}`"
        tabindex="-1"
        :style="popoverStyle"
        @pointerenter="handlePopoverPointerEnter"
        @pointerleave="handlePopoverPointerLeave"
        @click.stop
      >
        <div class="season-popover__title">全部季度 · {{ allSeasons.length }}</div>
        <div
          ref="listRef"
          class="season-popover__list"
          role="group"
          tabindex="0"
          :aria-label="`全部季度列表 · ${allSeasons.length}`"
          @keydown="handleTabKeyDown"
        >
          <div
            v-for="group in seasonGroups"
            :key="group.year"
            class="season-popover__year-group"
            role="group"
            :aria-label="`${group.year} 年`"
          >
            <span class="season-popover__year" aria-hidden="true">{{ group.year }}</span>
            <div class="season-popover__seasons" role="list">
              <span
                v-for="season in group.seasons"
                :key="season.label"
                class="season-popover__item"
                role="listitem"
                :aria-label="season.ariaLabel"
              >
                {{ season.shortLabel }}
              </span>
            </div>
          </div>
        </div>
      </div>
    </Teleport>
  </span>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, useId, watch, type CSSProperties } from 'vue'
import { formatSeasonsInOrder, getSeasonDisplayState } from '@/utils/bangumi'
import { ANIME_SEASON_LABELS, isAnimeSeason, type AnimeSeason } from '@/utils/season'

const props = defineProps<{
  seasons: string[]
}>()

interface SeasonPopoverItem {
  label: string
  shortLabel: AnimeSeason
  ariaLabel: string
}

interface SeasonPopoverYearGroup {
  year: string
  seasons: SeasonPopoverItem[]
}

const CLOSE_DELAY_MS = 150
const VIEWPORT_MARGIN = 12
const POPOVER_GAP = 6

const popoverId = `season-popover-${useId()}`
const rootRef = ref<HTMLElement | null>(null)
const triggerRef = ref<HTMLButtonElement | null>(null)
const listRef = ref<HTMLElement | null>(null)
const popoverRef = ref<HTMLElement | null>(null)

const isOpen = ref(false)
const popoverReady = ref(false)
const popoverPosition = ref({ top: 0, left: 0 })

let closeTimer: number | null = null

const seasonState = computed(() => getSeasonDisplayState(props.seasons))
const allSeasons = computed(() => seasonState.value.all)
const recentSeasons = computed(() => seasonState.value.visible)
const hasOverflow = computed(() => seasonState.value.hasOverflow)
const summaryText = computed(() => formatSeasonsInOrder(recentSeasons.value))
const seasonGroups = computed<SeasonPopoverYearGroup[]>(() => {
  const groups: SeasonPopoverYearGroup[] = []
  const groupsByYear = new Map<string, SeasonPopoverYearGroup>()

  for (const label of allSeasons.value) {
    const match = label.match(/^(\d{4})\s+(\S+)$/)
    if (!match) continue
    const [, year, rawSeason] = match
    if (!isAnimeSeason(rawSeason)) continue

    let group = groupsByYear.get(year)
    if (!group) {
      group = { year, seasons: [] }
      groupsByYear.set(year, group)
      groups.push(group)
    }
    group.seasons.push({
      label,
      shortLabel: rawSeason,
      ariaLabel: `${year} 年 ${ANIME_SEASON_LABELS[rawSeason]}`,
    })
  }

  return groups.sort((a, b) => Number(b.year) - Number(a.year))
})
const popoverStyle = computed<CSSProperties>(() => ({
  top: `${popoverPosition.value.top}px`,
  left: `${popoverPosition.value.left}px`,
  visibility: popoverReady.value ? 'visible' : 'hidden',
}))

function clearCloseTimer() {
  if (closeTimer !== null) {
    window.clearTimeout(closeTimer)
    closeTimer = null
  }
}

function scheduleClose() {
  if (!isOpen.value) return
  clearCloseTimer()
  closeTimer = window.setTimeout(() => {
    closeTimer = null
    closePopover()
  }, CLOSE_DELAY_MS)
}

function positionPopover() {
  const root = rootRef.value
  const popover = popoverRef.value
  if (!root || !popover) return

  const anchor = root.getBoundingClientRect()
  const panel = popover.getBoundingClientRect()
  const viewportWidth = window.visualViewport?.width ?? document.documentElement.clientWidth
  const viewportHeight = window.visualViewport?.height ?? window.innerHeight
  const maxLeft = Math.max(VIEWPORT_MARGIN, viewportWidth - panel.width - VIEWPORT_MARGIN)
  const left = Math.min(Math.max(anchor.left, VIEWPORT_MARGIN), maxLeft)
  const below = anchor.bottom + POPOVER_GAP
  const above = anchor.top - POPOVER_GAP - panel.height
  const maxTop = Math.max(VIEWPORT_MARGIN, viewportHeight - panel.height - VIEWPORT_MARGIN)
  const preferredTop = below + panel.height > viewportHeight - VIEWPORT_MARGIN && above >= VIEWPORT_MARGIN
    ? above
    : below
  const top = Math.min(Math.max(preferredTop, VIEWPORT_MARGIN), maxTop)

  popoverPosition.value = { top, left }
  popoverReady.value = true
}

function openPopover(focusList = false) {
  clearCloseTimer()
  if (!hasOverflow.value || isOpen.value) return
  popoverReady.value = false
  isOpen.value = true
  void nextTick(() => {
    positionPopover()
    if (!focusList) return
    void nextTick(() => {
      if (isOpen.value) listRef.value?.focus({ preventScroll: true })
    })
  })
}

function closePopover() {
  clearCloseTimer()
  if (!isOpen.value) return
  isOpen.value = false
  popoverReady.value = false
}

function togglePopover(event: MouseEvent) {
  clearCloseTimer()
  if (isOpen.value) {
    closePopover()
  } else {
    openPopover(event.detail === 0)
  }
}

function handleTabKeyDown(event: KeyboardEvent) {
  if (event.key !== 'Tab') return
  window.setTimeout(() => {
    if (isOpen.value) closePopover()
  }, 0)
}

function handleAreaPointerEnter(event: PointerEvent) {
  if (event.pointerType !== 'mouse') return
  openPopover()
}

function handleAreaPointerLeave(event: PointerEvent) {
  if (event.pointerType !== 'mouse') return
  scheduleClose()
}

function handlePopoverPointerEnter(event: PointerEvent) {
  if (event.pointerType !== 'mouse') return
  clearCloseTimer()
}

function handlePopoverPointerLeave(event: PointerEvent) {
  if (event.pointerType !== 'mouse') return
  scheduleClose()
}

function handleFocusOut(event: FocusEvent) {
  const next = event.relatedTarget as Node | null
  if (!isOpen.value || !next) return
  if (rootRef.value?.contains(next) || popoverRef.value?.contains(next)) return
  closePopover()
}

function handleDocumentPointerDown(event: PointerEvent) {
  const target = event.target as Node | null
  if (!target) return
  if (rootRef.value?.contains(target) || popoverRef.value?.contains(target)) return
  closePopover()
}

function handleDocumentFocusIn(event: FocusEvent) {
  const target = event.target as Node | null
  if (!target) return
  if (rootRef.value?.contains(target) || popoverRef.value?.contains(target)) return
  closePopover()
}

function handleDocumentKeyDown(event: KeyboardEvent) {
  if (event.key !== 'Escape' || !isOpen.value) return
  const active = document.activeElement
  const restoreFocus = Boolean(
    active && (rootRef.value?.contains(active) || popoverRef.value?.contains(active)),
  )
  event.stopPropagation()
  closePopover()
  if (restoreFocus) triggerRef.value?.focus()
}

function handleViewportChange(event?: Event) {
  if (!isOpen.value) return
  if (event?.target instanceof Node && popoverRef.value?.contains(event.target)) return
  positionPopover()
}

function handleWindowBlur() {
  closePopover()
}

function bindGlobalListeners() {
  window.addEventListener('pointerdown', handleDocumentPointerDown, true)
  window.addEventListener('focusin', handleDocumentFocusIn, true)
  window.addEventListener('keydown', handleDocumentKeyDown, true)
  window.addEventListener('scroll', handleViewportChange, true)
  window.addEventListener('resize', handleViewportChange, { passive: true })
  window.addEventListener('blur', handleWindowBlur)
  window.visualViewport?.addEventListener('resize', handleViewportChange)
  window.visualViewport?.addEventListener('scroll', handleViewportChange)
}

function unbindGlobalListeners() {
  window.removeEventListener('pointerdown', handleDocumentPointerDown, true)
  window.removeEventListener('focusin', handleDocumentFocusIn, true)
  window.removeEventListener('keydown', handleDocumentKeyDown, true)
  window.removeEventListener('scroll', handleViewportChange, true)
  window.removeEventListener('resize', handleViewportChange)
  window.removeEventListener('blur', handleWindowBlur)
  window.visualViewport?.removeEventListener('resize', handleViewportChange)
  window.visualViewport?.removeEventListener('scroll', handleViewportChange)
}

watch(isOpen, (open) => {
  if (open) bindGlobalListeners()
  else unbindGlobalListeners()
})

watch(hasOverflow, (overflow) => {
  if (!overflow) closePopover()
})

watch(allSeasons, () => {
  if (!isOpen.value) return
  void nextTick(() => {
    if (isOpen.value) positionPopover()
  })
})

onBeforeUnmount(() => {
  clearCloseTimer()
  unbindGlobalListeners()
})
</script>

<style scoped lang="scss">
.season-display {
  display: inline-flex;
  align-items: center;
  min-width: 0;
  max-width: 100%;
  vertical-align: middle;
}

.season-summary-tag {
  --el-tag-bg-color: #f4f4f5;
  --el-tag-border-color: transparent;
  --el-tag-text-color: #909399;
  display: inline-flex;
  align-items: center;
  flex: 0 1 auto;
  min-width: 0;
  max-width: 100%;
  height: auto;
  padding: 0 5px 0 7px;
  font-size: 12px;
  line-height: 1.4;
  white-space: normal;
  overflow-wrap: anywhere;

  :deep(.el-tag__content) {
    display: inline-flex;
    align-items: center;
    gap: 1px;
    min-width: 0;
    max-width: 100%;
  }
}

.season-summary-text {
  min-width: 0;
  max-width: 100%;
  white-space: normal;
  overflow-wrap: anywhere;
}

.season-more-trigger {
  flex: 0 0 auto;
  border: 0;
  border-radius: 2px;
  background: transparent;
  color: #a8abb2;
  cursor: pointer;
  font: inherit;
  font-size: 12px;
  line-height: 1.4;
  padding: 0 2px;
  touch-action: manipulation;

  &:hover,
  &[aria-expanded='true'] {
    color: #73767a;
  }

  &:focus-visible {
    outline: 2px solid var(--el-color-primary);
    outline-offset: -1px;
    color: #606266;
  }
}

.season-popover {
  position: fixed;
  z-index: 4000;
  display: flex;
  flex-direction: column;
  width: max-content;
  min-width: min(180px, calc(100vw - 24px));
  max-width: min(320px, calc(100vw - 24px));
  max-height: min(240px, calc(100vh - 24px));
  max-height: min(240px, calc(100dvh - 24px));
  padding: 12px;
  box-sizing: border-box;
  overflow: hidden;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 8px;
  background: var(--el-bg-color-overlay, #fff);
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.12);
  color: var(--el-text-color-primary, #303133);

  &:focus-visible {
    outline: 2px solid var(--el-color-primary);
    outline-offset: 2px;
  }
}

.season-popover__title {
  flex: 0 0 auto;
  margin-bottom: 8px;
  color: #606266;
  font-size: 12px;
  font-weight: 600;
  line-height: 1.4;
}

.season-popover__list {
  display: block;
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding-right: 2px;

  &:focus-visible {
    outline: 2px solid var(--el-color-primary);
    outline-offset: -2px;
    border-radius: 4px;
  }
}

.season-popover__year-group {
  display: grid;
  grid-template-columns: 44px minmax(0, 1fr);
  column-gap: 8px;
  align-items: start;
  padding: 6px 0;
}

.season-popover__year-group:not(:last-child) {
  border-bottom: 1px solid var(--el-border-color-extra-light, #f2f3f5);
}

.season-popover__year {
  padding-top: 1px;
  color: #909399;
  font-size: 12px;
  font-weight: 600;
  line-height: 1.5;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.season-popover__seasons {
  display: flex;
  flex-wrap: wrap;
  align-content: flex-start;
  gap: 4px;
  min-width: 0;
}

.season-popover__item {
  max-width: 100%;
  padding: 1px 7px;
  border: 1px solid #f0f1f3;
  border-radius: 4px;
  background: #f8f8f9;
  color: #606266;
  font-size: 12px;
  line-height: 1.4;
  white-space: nowrap;
}
</style>
