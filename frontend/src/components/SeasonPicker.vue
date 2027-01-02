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
      >
        <div
          ref="yearBarRef"
          class="season-picker__years"
          role="tablist"
          aria-label="选择年份"
          @keydown="handleYearKeyDown"
        >
          <button
            v-for="year in availableYears"
            :id="yearTabId(year)"
            :key="year"
            type="button"
            class="season-picker__year-tab"
            :class="{ 'is-active': previewYear === year }"
            role="tab"
            :aria-selected="previewYear === year"
            :aria-controls="seasonPanelId"
            :tabindex="previewYear === year ? 0 : -1"
            :aria-label="`${year} 年`"
            :data-year="year"
            @click="activatePreviewYear(year)"
          >
            {{ year }}
          </button>
        </div>

        <div
          :id="seasonPanelId"
          class="season-picker__seasons"
          role="tabpanel"
          :aria-labelledby="yearTabId(previewYear)"
        >
          <div
            class="season-picker__options"
            role="radiogroup"
            :aria-label="`${previewYear} 年季度`"
            @keydown="handleSeasonKeyDown"
          >
            <button
              v-for="option in previewOptions"
              :key="option.value"
              type="button"
              class="season-picker__option"
              :class="{
                'is-selected': isApplied(previewYear, option.value),
                'is-current': isCurrent(previewYear, option.value),
              }"
              role="radio"
              :aria-checked="isApplied(previewYear, option.value)"
              :tabindex="option.value === tabbableSeason ? 0 : -1"
              :aria-label="optionAriaLabel(previewYear, option)"
              :data-year="previewYear"
              :data-season="option.value"
              @click="choose(previewYear, option.value)"
            >
              <span class="season-picker__option-label">{{ option.label }}</span>
              <span v-if="isCurrent(previewYear, option.value)" class="season-picker__badge">当前</span>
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
const MENU_WIDTH = 360

const menuId = `season-picker-menu-${useId()}`
const seasonPanelId = `${menuId}-seasons`
const rootRef = ref<HTMLElement | null>(null)
const triggerRef = ref<HTMLButtonElement | null>(null)
const menuRef = ref<HTMLElement | null>(null)
const yearBarRef = ref<HTMLElement | null>(null)

const isOpen = ref(false)
const menuReady = ref(false)
const nowRef = ref(new Date())
const previewYear = ref(props.modelValue.year)
const activeSeason = ref<AnimeSeason | null>(null)
const menuPosition = ref({ top: 0, left: 0, width: MENU_WIDTH })

const currentSeason = computed(() => getCurrentSeason(nowRef.value))
const triggerLabel = computed(
  () => `${props.modelValue.year} 年 ${ANIME_SEASON_LABELS[props.modelValue.season] ?? props.modelValue.season}`,
)

// 当前年及往前 6 年，倒序展示；未来年份没有可用季度，直接隐藏。
const availableYears = computed(() => {
  const now = nowRef.value
  const years = props.years?.length
    ? [...new Set(props.years)]
    : buildCalendarYearOptions(now)
  return years
    .filter(year => getSeasonOptionsForYear(year, now).length > 0)
    .sort((a, b) => b - a)
})

// 同一年内固定按实际播出顺序 冬→春→夏→秋 展示。
const previewOptions = computed(() => sortedSeasonOptions(previewYear.value))

const tabbableSeason = computed(() => {
  const active = activeSeason.value
  if (active && previewOptions.value.some(option => option.value === active)) return active
  return previewOptions.value[0]?.value
})

const menuStyle = computed<CSSProperties>(() => ({
  top: `${menuPosition.value.top}px`,
  left: `${menuPosition.value.left}px`,
  width: `${menuPosition.value.width}px`,
  visibility: menuReady.value ? 'visible' : 'hidden',
}))

function yearTabId(year: number): string {
  return `${menuId}-year-${year}`
}

function sortedSeasonOptions(year: number) {
  return [...getSeasonOptionsForYear(year, nowRef.value)].sort(
    (a, b) => seasonRank(a.value) - seasonRank(b.value),
  )
}

function preferredSeasonForYear(year: number): AnimeSeason | undefined {
  const options = sortedSeasonOptions(year)
  if (props.modelValue.year === year && options.some(option => option.value === props.modelValue.season)) {
    return props.modelValue.season
  }
  return options[0]?.value
}

function isApplied(year: number, season: AnimeSeason): boolean {
  return props.modelValue.year === year && props.modelValue.season === season
}

function isCurrent(year: number, season: AnimeSeason): boolean {
  return currentSeason.value.year === year && currentSeason.value.season === season
}

function optionAriaLabel(year: number, option: { value: AnimeSeason; label: string }): string {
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
  const availableWidth = Math.max(200, viewportWidth - VIEWPORT_MARGIN * 2)
  const width = isMobile ? availableWidth : Math.min(MENU_WIDTH, availableWidth)
  // 桌面右对齐触发按钮；移动端按 calc(100vw - 24px) 铺开并保留左右安全边距。
  const left = isMobile
    ? VIEWPORT_MARGIN
    : Math.min(
        Math.max(VIEWPORT_MARGIN, rect.right - width),
        Math.max(VIEWPORT_MARGIN, viewportWidth - width - VIEWPORT_MARGIN),
      )

  // 先写入宽度，保证年份栏与高度测量准确。
  const widthStyle = `${width}px`
  if (menu.style.width !== widthStyle) menu.style.width = widthStyle
  const maxHeight = Math.max(0, viewportHeight - VIEWPORT_MARGIN * 2)
  const menuHeight = Math.min(menu.scrollHeight, maxHeight)
  const belowTop = rect.bottom + MENU_GAP
  const maxTop = Math.max(VIEWPORT_MARGIN, viewportHeight - VIEWPORT_MARGIN - menuHeight)
  const top = Math.min(Math.max(belowTop, VIEWPORT_MARGIN), maxTop)

  const current = menuPosition.value
  if (current.top !== top || current.left !== left || current.width !== width) {
    menuPosition.value = { top, left, width }
  }
  if (!menuReady.value) menuReady.value = true
}

function findYearTab(bar: HTMLElement, year: number): HTMLButtonElement | undefined {
  return Array.from(bar.querySelectorAll<HTMLButtonElement>('.season-picker__year-tab'))
    .find(tab => tab.dataset.year === String(year))
}

function findSeasonOption(menu: HTMLElement, season: AnimeSeason | null): HTMLButtonElement | undefined {
  const options = Array.from(menu.querySelectorAll<HTMLButtonElement>('.season-picker__option'))
  return options.find(option => option.dataset.season === season) ?? options[0]
}

function centerYearTab(year: number) {
  const bar = yearBarRef.value
  if (!bar) return
  const tab = findYearTab(bar, year)
  if (!tab) return

  const barRect = bar.getBoundingClientRect()
  const tabRect = tab.getBoundingClientRect()
  const tabCenter = bar.scrollLeft + (tabRect.left - barRect.left) + tabRect.width / 2
  const maxScrollLeft = Math.max(0, bar.scrollWidth - bar.clientWidth)
  bar.scrollLeft = Math.max(0, Math.min(tabCenter - bar.clientWidth / 2, maxScrollLeft))
}

function ensureOptionVisibleInMenu(menu: HTMLElement, option: HTMLElement) {
  const menuRect = menu.getBoundingClientRect()
  const optionRect = option.getBoundingClientRect()
  if (optionRect.top < menuRect.top) {
    menu.scrollTop -= menuRect.top - optionRect.top
  } else if (optionRect.bottom > menuRect.bottom) {
    menu.scrollTop += optionRect.bottom - menuRect.bottom
  }
}

function focusPreferredSeason() {
  const menu = menuRef.value
  if (!menu) return
  const target = findSeasonOption(menu, activeSeason.value)
  if (!target) return
  activeSeason.value = target.dataset.season as AnimeSeason
  target.focus({ preventScroll: true })
  ensureOptionVisibleInMenu(menu, target)
}

function updatePreviewYear(year: number) {
  previewYear.value = year
  activeSeason.value = preferredSeasonForYear(year) ?? null
}

function activatePreviewYear(year: number) {
  if (!availableYears.value.includes(year)) return
  updatePreviewYear(year)
  void nextTick(() => {
    if (!isOpen.value) return
    centerYearTab(year)
    focusPreferredSeason()
  })
}

function openMenu() {
  if (props.disabled || isOpen.value) return
  nowRef.value = new Date()
  const initialYear = availableYears.value.includes(props.modelValue.year)
    ? props.modelValue.year
    : (availableYears.value[0] ?? props.modelValue.year)
  updatePreviewYear(initialYear)
  menuReady.value = false
  isOpen.value = true
  bindGlobalListeners()
  void nextTick(() => {
    positionMenu()
    void nextTick(() => {
      if (!isOpen.value) return
      centerYearTab(previewYear.value)
      focusPreferredSeason()
    })
  })
}

function closeMenu(restoreFocus = false) {
  if (!isOpen.value) return
  isOpen.value = false
  menuReady.value = false
  previewYear.value = props.modelValue.year
  activeSeason.value = null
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

function handleYearKeyDown(event: KeyboardEvent) {
  if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return
  const years = availableYears.value
  if (years.length === 0) return

  const currentIndex = Math.max(0, years.indexOf(previewYear.value))
  let nextIndex = currentIndex
  if (event.key === 'ArrowLeft') nextIndex = (currentIndex - 1 + years.length) % years.length
  else if (event.key === 'ArrowRight') nextIndex = (currentIndex + 1) % years.length
  else if (event.key === 'Home') nextIndex = 0
  else if (event.key === 'End') nextIndex = years.length - 1

  event.preventDefault()
  event.stopPropagation()
  const nextYear = years[nextIndex]
  if (nextYear === undefined) return
  updatePreviewYear(nextYear)

  // 左右/Home/End 保持焦点在年份栏，便于连续浏览年份；Tab 进入下方季度单选组。
  const bar = yearBarRef.value
  if (!bar) return
  centerYearTab(nextYear)
  findYearTab(bar, nextYear)?.focus({ preventScroll: true })
}

function handleSeasonKeyDown(event: KeyboardEvent) {
  if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key)) return
  const menu = menuRef.value
  const options = Array.from(menu?.querySelectorAll<HTMLButtonElement>('.season-picker__option') ?? [])
  if (!menu || options.length === 0) return

  const currentIndex = options.indexOf(document.activeElement as HTMLButtonElement)
  let nextIndex = currentIndex
  if (event.key === 'ArrowLeft' || event.key === 'ArrowUp') {
    nextIndex = currentIndex <= 0 ? options.length - 1 : currentIndex - 1
  } else if (event.key === 'ArrowRight' || event.key === 'ArrowDown') {
    nextIndex = currentIndex < 0 ? 0 : (currentIndex + 1) % options.length
  } else if (event.key === 'Home') {
    nextIndex = 0
  } else if (event.key === 'End') {
    nextIndex = options.length - 1
  }

  event.preventDefault()
  event.stopPropagation()
  const nextOption = options[(nextIndex + options.length) % options.length]
  if (!nextOption) return
  activeSeason.value = nextOption.dataset.season as AnimeSeason
  nextOption.focus({ preventScroll: true })
  ensureOptionVisibleInMenu(menu, nextOption)
}

function handleViewportChange(event?: Event) {
  if (!isOpen.value) return
  // 菜单内部滚动（包括极窄时的年份栏横滚）不应触发整个浮层的重新定位。
  if (event?.target instanceof Node && menuRef.value?.contains(event.target)) return
  if (!menuRef.value) return
  positionMenu()
  if (event?.type === 'resize') centerYearTab(previewYear.value)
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
  max-height: calc(100vh - 24px);
  max-height: calc(100dvh - 24px);
  padding: 18px 12px 20px;
  overflow-x: hidden;
  overflow-y: auto;
  overscroll-behavior: contain;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 8px;
  background: var(--el-bg-color-overlay, #fff);
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.12);
  color: var(--el-text-color-primary, #303133);
}

.season-picker__years {
  display: flex;
  align-items: center;
  gap: 4px;
  width: 100%;
  min-width: 0;
  height: 44px;
  overflow-x: auto;
  overflow-y: hidden;
  overscroll-behavior-x: contain;
  -webkit-overflow-scrolling: touch;
  scrollbar-width: none;

  &::-webkit-scrollbar {
    display: none;
  }
}

.season-picker__year-tab {
  flex: 1 0 40px;
  min-width: 40px;
  height: 44px;
  padding: 0 2px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--el-text-color-regular, #606266);
  font: inherit;
  font-size: 14px;
  font-variant-numeric: tabular-nums;
  font-weight: 500;
  line-height: 1;
  white-space: nowrap;
  cursor: pointer;
  touch-action: manipulation;
  transition: background-color 0.15s, color 0.15s;

  &:hover {
    background: var(--el-fill-color-light, #f5f7fa);
  }

  &:focus-visible {
    outline: 2px solid var(--el-color-primary);
    outline-offset: -2px;
  }

  &.is-active {
    background: var(--el-color-primary-light-9, #ecf5ff);
    color: var(--el-color-primary);
    font-weight: 600;
  }
}

.season-picker__seasons {
  margin-top: 18px;
  padding-top: 16px;
  border-top: 1px solid var(--el-border-color-lighter);
}

.season-picker__options {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 6px;
}

.season-picker__option {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 1px;
  width: 100%;
  min-width: 0;
  min-height: 42px;
  padding: 4px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--el-text-color-regular, #606266);
  font: inherit;
  font-size: 14px;
  line-height: 1.25;
  text-align: center;
  cursor: pointer;
  touch-action: manipulation;
  transition: background-color 0.15s, color 0.15s, box-shadow 0.15s;

  &:hover {
    background: var(--el-fill-color-light, #f5f7fa);
  }

  &:focus-visible {
    outline: 2px solid var(--el-color-primary);
    outline-offset: -2px;
  }

  &.is-selected {
    background: var(--el-color-primary-light-9, #ecf5ff);
    box-shadow: inset 0 0 0 1px var(--el-color-primary-light-7, #c6e2ff);
    color: var(--el-color-primary);
    font-weight: 600;
  }
}

.season-picker__option-label {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.season-picker__badge {
  flex: 0 0 auto;
  padding: 0 5px;
  border-radius: 999px;
  background: var(--el-fill-color, #f0f2f5);
  color: var(--el-text-color-secondary, #909399);
  font-size: 10px;
  font-weight: 500;
  line-height: 1.5;
}

@media (max-width: 640px) {
  .season-picker__option {
    min-height: 44px;
  }
}
</style>
