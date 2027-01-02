<template>
  <span ref="rootRef" class="season-picker">
    <button
      ref="triggerRef"
      type="button"
      class="season-picker__trigger"
      :class="{ 'is-open': isOpen }"
      :disabled="disabled"
      aria-haspopup="dialog"
      :aria-expanded="isOpen"
      :aria-controls="isOpen ? menuId : undefined"
      :aria-label="`${triggerLabel}，选择年份和季度`"
      @click="toggleMenu"
    >
      <span class="season-picker__trigger-text">{{ triggerLabel }}</span>
      <el-icon class="season-picker__chevron" :class="{ 'is-open': isOpen }" aria-hidden="true">
        <ArrowDown />
      </el-icon>
    </button>

    <Teleport to="body">
      <div
        v-if="isOpen"
        :id="menuId"
        ref="menuRef"
        class="season-picker__menu"
        role="dialog"
        :aria-label="`选择年份和季度，当前 ${triggerLabel}`"
        :style="menuStyle"
        @click.stop
        @keydown="handleMenuKeyDown"
      >
        <div
          v-for="group in yearGroups"
          :key="group.year"
          class="season-picker__group"
          role="group"
          :aria-label="`${group.year} 年`"
          :data-year="group.year"
        >
          <span class="season-picker__year" aria-hidden="true">{{ group.year }}</span>
          <div
            class="season-picker__options"
            role="radiogroup"
            :aria-label="`${group.year} 年季度`"
          >
            <button
              v-for="option in group.options"
              :key="option.value"
              type="button"
              class="season-picker__option"
              :class="{
                'is-selected': isApplied(group.year, option.value),
                'is-current': isCurrent(group.year, option.value),
              }"
              role="radio"
              :aria-checked="isApplied(group.year, option.value)"
              :tabindex="isTabbable(group.year, option.value) ? 0 : -1"
              :aria-label="optionAriaLabel(group.year, option)"
              :data-year="group.year"
              :data-season="option.value"
              @focus="handleOptionFocus(group.year, option.value)"
              @click="choose(group.year, option.value)"
            >
              <span class="season-picker__option-label">{{ option.value }}</span>
              <span v-if="isCurrent(group.year, option.value)" class="season-picker__badge">当前</span>
            </button>
          </div>
        </div>
      </div>
    </Teleport>
  </span>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, useId, watch, type CSSProperties } from 'vue'
import {
  ANIME_SEASON_LABELS,
  buildCalendarYearOptions,
  getCurrentSeason,
  getSeasonOptionsForYear,
  seasonRank,
  type AnimeSeason,
  type SeasonSelection,
} from '@/utils/season'

const props = defineProps<{
  modelValue: SeasonSelection
  disabled?: boolean
  years?: number[]
}>()

const emit = defineEmits<{
  (e: 'select', value: SeasonSelection): void
}>()

const MOBILE_BREAKPOINT = 640
const VIEWPORT_MARGIN = 12
const MENU_GAP = 6
const MENU_WIDTH = 340

interface SeasonOption {
  value: AnimeSeason
  label: string
}

interface YearGroup {
  year: number
  options: SeasonOption[]
}

const menuId = `season-picker-menu-${useId()}`
const rootRef = ref<HTMLElement | null>(null)
const triggerRef = ref<HTMLButtonElement | null>(null)
const menuRef = ref<HTMLElement | null>(null)

const isOpen = ref(false)
const menuReady = ref(false)
const nowRef = ref(new Date())
const activeOption = ref<SeasonSelection | null>(null)
const menuPosition = ref({ top: 0, left: 0, width: MENU_WIDTH })

const currentSeason = computed(() => getCurrentSeason(nowRef.value))
const triggerLabel = computed(
  () => `${props.modelValue.year} 年 ${ANIME_SEASON_LABELS[props.modelValue.season] ?? props.modelValue.season}`,
)

// 蜜柑实时结构：年份倒序分行，同年季度按最近在前（秋→夏→春→冬）横排；
// 未来年份没有可用季度时整行隐藏，当前年只渲染已到来季度。
const yearGroups = computed<YearGroup[]>(() => {
  const now = nowRef.value
  const years = props.years?.length
    ? [...new Set(props.years)]
    : buildCalendarYearOptions(now)
  return [...years]
    .sort((a, b) => b - a)
    .map(year => ({ year, options: sortedSeasonOptions(year, now) }))
    .filter(group => group.options.length > 0)
})

const tabbableOption = computed<SeasonSelection | null>(() => {
  const groups = yearGroups.value
  const hasOption = (selection: SeasonSelection | null): selection is SeasonSelection => {
    if (!selection) return false
    return groups.some(
      group => group.year === selection.year
        && group.options.some(option => option.value === selection.season),
    )
  }
  const active = activeOption.value
  if (hasOption(active)) return active
  if (hasOption(props.modelValue)) {
    return { year: props.modelValue.year, season: props.modelValue.season }
  }
  const first = groups[0]
  const firstOption = first?.options[0]
  return first && firstOption ? { year: first.year, season: firstOption.value } : null
})

const menuStyle = computed<CSSProperties>(() => ({
  top: `${menuPosition.value.top}px`,
  left: `${menuPosition.value.left}px`,
  width: `${menuPosition.value.width}px`,
  visibility: menuReady.value ? 'visible' : 'hidden',
}))

function sortedSeasonOptions(year: number, now: Date): SeasonOption[] {
  return [...getSeasonOptionsForYear(year, now)].sort(
    (a, b) => seasonRank(b.value) - seasonRank(a.value),
  )
}

function isApplied(year: number, season: AnimeSeason): boolean {
  return props.modelValue.year === year && props.modelValue.season === season
}

function isCurrent(year: number, season: AnimeSeason): boolean {
  return currentSeason.value.year === year && currentSeason.value.season === season
}

function isTabbable(year: number, season: AnimeSeason): boolean {
  const target = tabbableOption.value
  return target?.year === year && target.season === season
}

function optionAriaLabel(year: number, option: SeasonOption): string {
  return `${year} 年 ${option.label}${isCurrent(year, option.value) ? '，当前季' : ''}`
}

function positionMenu() {
  const trigger = triggerRef.value
  const menu = menuRef.value
  if (!trigger || !menu) return

  const rect = trigger.getBoundingClientRect()
  const viewportWidth = window.visualViewport?.width ?? document.documentElement.clientWidth
  const viewportHeight = window.visualViewport?.height ?? window.innerHeight
  const isMobile = viewportWidth <= MOBILE_BREAKPOINT
  const availableWidth = Math.max(0, viewportWidth - VIEWPORT_MARGIN * 2)
  const width = isMobile ? availableWidth : Math.min(MENU_WIDTH, availableWidth)
  // 桌面右对齐触发按钮；移动端按 calc(100vw - 24px) 铺开并保留左右安全边距。
  const left = isMobile
    ? VIEWPORT_MARGIN
    : Math.min(
        Math.max(VIEWPORT_MARGIN, rect.right - width),
        Math.max(VIEWPORT_MARGIN, viewportWidth - width - VIEWPORT_MARGIN),
      )

  // 先写入宽度，保证菜单高度测量准确。
  const widthStyle = `${width}px`
  if (menu.style.width !== widthStyle) menu.style.width = widthStyle
  // CSS 已将菜单高度限制在 max-height 内；超出部分由菜单自身纵向滚动。
  const menuHeight = menu.getBoundingClientRect().height
  const belowTop = rect.bottom + MENU_GAP
  const maxTop = Math.max(VIEWPORT_MARGIN, viewportHeight - VIEWPORT_MARGIN - menuHeight)
  const top = Math.min(Math.max(belowTop, VIEWPORT_MARGIN), maxTop)

  const current = menuPosition.value
  if (current.top !== top || current.left !== left || current.width !== width) {
    menuPosition.value = { top, left, width }
  }
  if (!menuReady.value) menuReady.value = true
}

function findOptionButton(year: number, season: AnimeSeason): HTMLButtonElement | undefined {
  const menu = menuRef.value
  if (!menu) return undefined
  return Array.from(menu.querySelectorAll<HTMLButtonElement>('.season-picker__option'))
    .find(button => button.dataset.year === String(year) && button.dataset.season === season)
}

function ensureOptionVisibleInMenu(menu: HTMLElement, option: HTMLElement) {
  const row = option.closest<HTMLElement>('.season-picker__group') ?? option
  const menuRect = menu.getBoundingClientRect()
  const rowRect = row.getBoundingClientRect()
  const menuStyle = getComputedStyle(menu)
  const padTop = parseFloat(menuStyle.paddingTop) || 0
  const padBottom = parseFloat(menuStyle.paddingBottom) || 0
  const visibleTop = menuRect.top + menu.clientTop + padTop
  const visibleBottom = menuRect.top + menu.clientTop + menu.clientHeight - padBottom
  if (rowRect.top < visibleTop) {
    menu.scrollTop -= visibleTop - rowRect.top
  } else if (rowRect.bottom > visibleBottom) {
    menu.scrollTop += rowRect.bottom - visibleBottom
  }
}

function focusOption(year: number, season: AnimeSeason) {
  const menu = menuRef.value
  const target = findOptionButton(year, season)
  if (!menu || !target) return
  activeOption.value = { year, season }
  target.focus({ preventScroll: true })
  ensureOptionVisibleInMenu(menu, target)
}

function focusInitialOption() {
  const target = tabbableOption.value
  if (!target) return
  focusOption(target.year, target.season)
}

function handleOptionFocus(year: number, season: AnimeSeason) {
  activeOption.value = { year, season }
}

function openMenu() {
  if (props.disabled || isOpen.value) return
  nowRef.value = new Date()
  const initial = tabbableOption.value
  activeOption.value = initial ? { year: initial.year, season: initial.season } : null
  menuReady.value = false
  isOpen.value = true
  bindGlobalListeners()
  void nextTick(() => {
    positionMenu()
    void nextTick(() => {
      if (!isOpen.value) return
      focusInitialOption()
    })
  })
}

function closeMenu(restoreFocus = false) {
  if (!isOpen.value) return
  isOpen.value = false
  menuReady.value = false
  activeOption.value = null
  unbindGlobalListeners()
  if (restoreFocus) triggerRef.value?.focus({ preventScroll: true })
}

function toggleMenu() {
  if (props.disabled) return
  if (isOpen.value) closeMenu(true)
  else openMenu()
}

function choose(year: number, season: AnimeSeason) {
  const next: SeasonSelection = { year, season }
  closeMenu(true)
  emit('select', next)
}

function handlePointerDown(event: PointerEvent) {
  if (!isOpen.value) return
  const target = event.target as Node | null
  if (!target) return
  if (rootRef.value?.contains(target) || menuRef.value?.contains(target)) return
  closeMenu(false)
  // 点击非可聚焦外部区域时，菜单卸载后焦点会落到 body；此时把焦点还给触发按钮。
  // 若外部目标是可聚焦控件，浏览器会自行把焦点移到该控件，不抢焦点。
  window.setTimeout(() => {
    if (isOpen.value) return
    const active = document.activeElement
    if (!active || active === document.body) triggerRef.value?.focus({ preventScroll: true })
  }, 0)
}

function handleFocusIn(event: FocusEvent) {
  if (!isOpen.value) return
  const target = event.target as Node | null
  if (!target) return
  if (rootRef.value?.contains(target) || menuRef.value?.contains(target)) return
  closeMenu(false)
}

function handleKeyDown(event: KeyboardEvent) {
  if (!isOpen.value || event.key !== 'Escape') return
  event.preventDefault()
  event.stopPropagation()
  closeMenu(true)
}

function handleMenuKeyDown(event: KeyboardEvent) {
  if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key)) return
  const menu = menuRef.value
  if (!menu) return
  const target = event.target instanceof Element
    ? event.target.closest<HTMLButtonElement>('.season-picker__option')
    : null
  if (!target || !menu.contains(target)) return

  const groups = yearGroups.value
  const currentYear = Number(target.dataset.year)
  const currentSeason = target.dataset.season as AnimeSeason | undefined
  const groupIndex = groups.findIndex(group => group.year === currentYear)
  if (groupIndex < 0 || !currentSeason) return

  // 可预测顺序：左右方向键只在当前年份的季度按钮间循环；上下方向键在年份行间移动，
  // 优先保持同一季度列（目标年没有该季时聚焦该年第一项）；Home/End 到全部选项首尾。
  let next: SeasonSelection = { year: currentYear, season: currentSeason }
  if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
    const options = groups[groupIndex]?.options ?? []
    const currentIndex = options.findIndex(option => option.value === currentSeason)
    if (currentIndex >= 0 && options.length > 0) {
      const step = event.key === 'ArrowRight' ? 1 : -1
      const nextOption = options[(currentIndex + step + options.length) % options.length]
      if (nextOption) next = { year: currentYear, season: nextOption.value }
    }
  } else if (event.key === 'ArrowUp' || event.key === 'ArrowDown') {
    const nextIndex = groupIndex + (event.key === 'ArrowDown' ? 1 : -1)
    const nextGroup = groups[Math.min(groups.length - 1, Math.max(0, nextIndex))]
    if (nextGroup) {
      const sameSeason = nextGroup.options.find(option => option.value === currentSeason)
      const nextOption = sameSeason ?? nextGroup.options[0]
      if (nextOption) next = { year: nextGroup.year, season: nextOption.value }
    }
  } else if (event.key === 'Home') {
    const firstGroup = groups[0]
    const firstOption = firstGroup?.options[0]
    if (firstGroup && firstOption) next = { year: firstGroup.year, season: firstOption.value }
  } else if (event.key === 'End') {
    const lastGroup = groups[groups.length - 1]
    const lastOption = lastGroup?.options[lastGroup.options.length - 1]
    if (lastGroup && lastOption) next = { year: lastGroup.year, season: lastOption.value }
  }

  event.preventDefault()
  event.stopPropagation()
  if (next) focusOption(next.year, next.season)
}

function handleViewportChange(event?: Event) {
  if (!isOpen.value) return
  // 菜单内部滚动（菜单自身即滚动容器）不应触发整个浮层的重新定位。
  if (event?.target instanceof Node && menuRef.value?.contains(event.target)) return
  const menu = menuRef.value
  if (!menu) return
  positionMenu()
  // 视口缩小可能让原本可见的当前聚焦项被 max-height 裁掉，重新滚入可视区。
  if (event?.type === 'resize') {
    const active = activeOption.value
    const target = active ? findOptionButton(active.year, active.season) : undefined
    if (target) ensureOptionVisibleInMenu(menu, target)
  }
}

function handleWindowBlur() {
  closeMenu(false)
}

function bindGlobalListeners() {
  window.addEventListener('pointerdown', handlePointerDown, true)
  window.addEventListener('focusin', handleFocusIn, true)
  window.addEventListener('keydown', handleKeyDown, true)
  window.addEventListener('scroll', handleViewportChange, true)
  window.addEventListener('resize', handleViewportChange, { passive: true })
  window.addEventListener('blur', handleWindowBlur)
  window.visualViewport?.addEventListener('resize', handleViewportChange)
  window.visualViewport?.addEventListener('scroll', handleViewportChange)
}

function unbindGlobalListeners() {
  window.removeEventListener('pointerdown', handlePointerDown, true)
  window.removeEventListener('focusin', handleFocusIn, true)
  window.removeEventListener('keydown', handleKeyDown, true)
  window.removeEventListener('scroll', handleViewportChange, true)
  window.removeEventListener('resize', handleViewportChange)
  window.removeEventListener('blur', handleWindowBlur)
  window.visualViewport?.removeEventListener('resize', handleViewportChange)
  window.visualViewport?.removeEventListener('scroll', handleViewportChange)
}

watch(
  () => [props.modelValue.year, props.modelValue.season],
  () => {
    if (isOpen.value) closeMenu(false)
  },
)

watch(
  () => props.disabled,
  (disabled) => {
    if (disabled) closeMenu(false)
  },
)

onBeforeUnmount(() => {
  unbindGlobalListeners()
})
</script>

<style scoped lang="scss">
.season-picker {
  position: relative;
  display: inline-flex;
  min-width: 0;
}

.season-picker__trigger {
  display: inline-flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  min-width: 132px;
  height: 32px;
  padding: 0 12px;
  border: 1px solid var(--el-border-color);
  border-radius: var(--el-border-radius-base, 4px);
  background: var(--el-fill-color-blank, #fff);
  color: var(--el-text-color-regular, #606266);
  font: inherit;
  font-size: 14px;
  line-height: 1;
  white-space: nowrap;
  cursor: pointer;
  touch-action: manipulation;
  transition: border-color 0.2s, color 0.2s;

  &:hover:not(:disabled) {
    border-color: var(--el-color-primary);
    color: var(--el-color-primary);
  }

  &:focus-visible {
    outline: 2px solid var(--el-color-primary);
    outline-offset: 2px;
  }

  &.is-open {
    border-color: var(--el-color-primary);
    color: var(--el-color-primary);
  }

  &:disabled {
    opacity: 0.6;
    cursor: not-allowed;
  }
}

.season-picker__trigger-text {
  overflow: hidden;
  text-overflow: ellipsis;
}

.season-picker__chevron {
  flex: 0 0 auto;
  font-size: 12px;
  transition: transform 0.2s;

  &.is-open {
    transform: rotate(180deg);
  }
}

.season-picker__menu {
  position: fixed;
  z-index: 4000;
  box-sizing: border-box;
  max-height: min(360px, calc(100vh - 24px));
  max-height: min(360px, calc(100dvh - 24px));
  padding: 8px 12px;
  overflow-x: hidden;
  overflow-y: auto;
  overscroll-behavior: contain;
  -webkit-overflow-scrolling: touch;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 14px;
  background: var(--el-bg-color-overlay, #fff);
  box-shadow: 0 8px 24px rgba(36, 53, 73, 0.12);
  color: var(--el-text-color-primary, #303133);
}

.season-picker__group {
  display: flex;
  align-items: center;
  gap: 6px;
  min-height: 50px;
  min-width: 0;
  padding: 5px 0;

  & + & {
    border-top: 1px solid var(--el-border-color-lighter, #ebeef5);
  }
}

.season-picker__year {
  flex: 0 0 48px;
  width: 48px;
  color: var(--el-text-color-secondary, #909399);
  font-size: 14px;
  font-variant-numeric: tabular-nums;
  line-height: 1;
  white-space: nowrap;
}

.season-picker__options {
  display: flex;
  flex: 1 1 auto;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.season-picker__option {
  display: inline-flex;
  flex: 1 1 48px;
  align-items: center;
  justify-content: center;
  gap: 2px;
  min-width: 48px;
  max-width: 64px;
  height: 34px;
  padding: 0 3px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: var(--el-text-color-primary, #303133);
  font: inherit;
  font-size: 14px;
  font-weight: 400;
  line-height: 1;
  white-space: nowrap;
  cursor: pointer;
  touch-action: manipulation;
  transition: background-color 0.15s, color 0.15s;

  &:hover {
    background: var(--el-color-primary-light-9, #ecf5ff);
    color: var(--el-color-primary);
  }

  &:focus-visible {
    z-index: 1;
    outline: 2px solid var(--el-color-primary);
    outline-offset: 2px;
  }

  &.is-selected {
    background: var(--el-color-primary);
    color: #fff;
    font-weight: 700;

    &:hover {
      background: var(--el-color-primary);
      color: #fff;
    }
  }
}

.season-picker__option-label {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
}

.season-picker__badge {
  flex: 0 0 auto;
  padding: 0 3px;
  border-radius: 999px;
  background: var(--el-fill-color, #f0f2f5);
  color: var(--el-text-color-secondary, #909399);
  font-size: 10px;
  font-weight: 500;
  line-height: 1.4;
}

.season-picker__option.is-selected .season-picker__badge {
  background: rgba(255, 255, 255, 0.24);
  color: #fff;
}

@media (max-width: 640px) {
  .season-picker__group {
    gap: 4px;
  }

  .season-picker__option {
    height: 44px;
  }

  .season-picker__options {
    gap: 4px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .season-picker__trigger,
  .season-picker__chevron,
  .season-picker__option {
    transition: none;
  }
}
</style>
