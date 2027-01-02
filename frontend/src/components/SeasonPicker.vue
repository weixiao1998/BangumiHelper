<template>
  <span ref="rootRef" class="season-picker">
    <button
      ref="triggerRef"
      type="button"
      class="season-picker__trigger"
      :class="{ 'is-open': isOpen }"
      :disabled="disabled"
      aria-haspopup="menu"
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
        role="menu"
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
        >
          <div class="season-picker__year" aria-hidden="true">{{ group.year }} 年</div>
          <button
            v-for="option in group.options"
            :key="option.value"
            type="button"
            class="season-picker__option"
            :class="{
              'is-selected': isSelected(group.year, option.value),
              'is-current': isCurrent(group.year, option.value),
            }"
            role="menuitemradio"
            :aria-checked="isSelected(group.year, option.value)"
            :aria-label="optionAriaLabel(group.year, option)"
            :data-year="group.year"
            :data-season="option.value"
            @click="choose(group.year, option.value)"
          >
            <span class="season-picker__option-label">{{ option.label }}</span>
            <span v-if="isCurrent(group.year, option.value)" class="season-picker__badge">当前季</span>
            <el-icon
              v-if="isSelected(group.year, option.value)"
              class="season-picker__check"
              aria-hidden="true"
            >
              <Check />
            </el-icon>
          </button>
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
const MENU_WIDTH = 320

const menuId = `season-picker-menu-${useId()}`
const rootRef = ref<HTMLElement | null>(null)
const triggerRef = ref<HTMLButtonElement | null>(null)
const menuRef = ref<HTMLElement | null>(null)

const isOpen = ref(false)
const menuReady = ref(false)
const nowRef = ref(new Date())
const menuPosition = ref({ top: 0, left: 0, width: MENU_WIDTH })

const currentSeason = computed(() => getCurrentSeason(nowRef.value))
const triggerLabel = computed(
  () => `${props.modelValue.year} 年 ${ANIME_SEASON_LABELS[props.modelValue.season] ?? props.modelValue.season}`,
)

// 年份倒序分组；同一年内按“最近在前”展示（秋/夏/春/冬），并且只展示已到来季度。
const yearGroups = computed(() => {
  const now = nowRef.value
  const years = props.years?.length
    ? [...new Set(props.years)]
    : buildCalendarYearOptions(now)
  return [...years]
    .sort((a, b) => b - a)
    .map((year) => ({
      year,
      options: [...getSeasonOptionsForYear(year, now)].sort(
        (a, b) => seasonRank(b.value) - seasonRank(a.value),
      ),
    }))
    .filter((group) => group.options.length > 0)
})

const menuStyle = computed<CSSProperties>(() => ({
  top: `${menuPosition.value.top}px`,
  left: `${menuPosition.value.left}px`,
  width: `${menuPosition.value.width}px`,
  visibility: menuReady.value ? 'visible' : 'hidden',
}))

function isSelected(year: number, season: AnimeSeason): boolean {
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
  // 桌面右对齐触发按钮；移动端铺满视口（左右保留安全边距）。
  const left = isMobile
    ? VIEWPORT_MARGIN
    : Math.min(
        Math.max(VIEWPORT_MARGIN, rect.right - width),
        Math.max(VIEWPORT_MARGIN, viewportWidth - width - VIEWPORT_MARGIN),
      )

  // 先写入宽度，保证换行/高度测量准确。
  const widthStyle = `${width}px`
  if (menu.style.width !== widthStyle) menu.style.width = widthStyle
  const maxHeight = Math.min(viewportHeight * 0.6, 420)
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

function ensureOptionVisibleInMenu(menu: HTMLElement, option: HTMLElement) {
  const menuRect = menu.getBoundingClientRect()
  const optionRect = option.getBoundingClientRect()
  if (optionRect.top < menuRect.top) {
    menu.scrollTop -= menuRect.top - optionRect.top
  } else if (optionRect.bottom > menuRect.bottom) {
    menu.scrollTop += optionRect.bottom - menuRect.bottom
  }
}

function focusSelectedOption() {
  const menu = menuRef.value
  if (!menu) return
  const target = menu.querySelector<HTMLButtonElement>('.season-picker__option.is-selected')
    ?? menu.querySelector<HTMLButtonElement>('.season-picker__option')
  if (!target) return
  target.focus({ preventScroll: true })
  ensureOptionVisibleInMenu(menu, target)
}

function openMenu() {
  if (props.disabled || isOpen.value) return
  nowRef.value = new Date()
  menuReady.value = false
  isOpen.value = true
  bindGlobalListeners()
  void nextTick(() => {
    positionMenu()
    void nextTick(() => {
      if (isOpen.value) focusSelectedOption()
    })
  })
}

function closeMenu(restoreFocus = false) {
  if (!isOpen.value) return
  isOpen.value = false
  menuReady.value = false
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
  if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return
  const menu = menuRef.value
  const options = Array.from(menu?.querySelectorAll<HTMLButtonElement>('.season-picker__option') ?? [])
  if (!menu || options.length === 0) return

  const currentIndex = options.indexOf(document.activeElement as HTMLButtonElement)
  let nextIndex = currentIndex
  if (event.key === 'ArrowDown') nextIndex = currentIndex < 0 ? 0 : (currentIndex + 1) % options.length
  else if (event.key === 'ArrowUp') nextIndex = currentIndex <= 0 ? options.length - 1 : currentIndex - 1
  else if (event.key === 'Home') nextIndex = 0
  else if (event.key === 'End') nextIndex = options.length - 1

  event.preventDefault()
  const nextOption = options[(nextIndex + options.length) % options.length]
  nextOption.focus({ preventScroll: true })
  ensureOptionVisibleInMenu(menu, nextOption)
}

function handleViewportChange(event?: Event) {
  if (!isOpen.value) return
  // 菜单内部滚动不应触发整个浮层的重新定位。
  if (event?.target instanceof Node && menuRef.value?.contains(event.target)) return
  if (menuRef.value) positionMenu()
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
  max-height: min(60vh, 420px);
  max-height: min(60dvh, 420px);
  padding: 8px;
  overflow-y: auto;
  overscroll-behavior: contain;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 8px;
  background: var(--el-bg-color-overlay, #fff);
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.12);
  color: var(--el-text-color-primary, #303133);
}

.season-picker__group {
  & + & {
    margin-top: 6px;
    padding-top: 6px;
    border-top: 1px solid var(--el-border-color-lighter);
  }
}

.season-picker__year {
  padding: 4px 8px 2px;
  color: var(--el-text-color-secondary, #909399);
  font-size: 12px;
  font-weight: 600;
  line-height: 1.4;
}

.season-picker__option {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  min-height: 44px;
  padding: 8px 10px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--el-text-color-regular, #606266);
  font: inherit;
  font-size: 14px;
  line-height: 1.4;
  text-align: left;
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

  &.is-selected {
    background: var(--el-color-primary-light-9, #ecf5ff);
    color: var(--el-color-primary);
    font-weight: 600;
  }

  &.is-current:not(.is-selected) {
    color: var(--el-text-color-primary, #303133);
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
  padding: 1px 6px;
  border: 1px solid var(--el-color-warning-light-7, #f3d19e);
  border-radius: 999px;
  background: var(--el-color-warning-light-9, #fdf6ec);
  color: var(--el-color-warning, #e6a23c);
  font-size: 11px;
  font-weight: 500;
  line-height: 1.4;
}

.season-picker__check {
  flex: 0 0 auto;
  margin-left: auto;
  color: var(--el-color-primary);
  font-size: 14px;
}
</style>
