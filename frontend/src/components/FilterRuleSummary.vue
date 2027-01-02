<template>
  <div v-if="hasConditions" class="filter-rule-summary">
    <div v-if="includeKeywords.length" class="rule-row">
      <span class="rule-label">包含</span>
      <span class="rule-values">
        <span v-for="keyword in includeKeywords" :key="keyword" class="rule-tag">{{ keyword }}</span>
      </span>
    </div>

    <div v-if="excludeKeywords.length" class="rule-row">
      <span class="rule-label">排除</span>
      <span class="rule-values">
        <span v-for="keyword in excludeKeywords" :key="keyword" class="rule-tag">{{ keyword }}</span>
      </span>
    </div>

    <div v-if="subtitleGroups.length" class="rule-row">
      <span class="rule-label">字幕组</span>
      <span class="rule-values">
        <span v-for="subtitleGroup in subtitleGroups" :key="subtitleGroup" class="rule-tag">
          {{ subtitleGroup }}
        </span>
      </span>
    </div>

    <div v-if="languages.length" class="rule-row">
      <span class="rule-label">语言</span>
      <span class="rule-values">
        <span v-for="language in languages" :key="language" class="rule-tag">{{ language }}</span>
      </span>
    </div>

    <div v-if="episodeRange" class="rule-row">
      <span class="rule-label">集数</span>
      <span class="rule-values">
        <span class="rule-tag">{{ episodeRange }}</span>
      </span>
    </div>

    <div v-if="regexPattern" class="rule-row">
      <span class="rule-label">正则</span>
      <span class="rule-values">
        <code class="rule-code">{{ regexPattern }}</code>
      </span>
    </div>
  </div>
  <span v-else class="rule-empty">不过滤</span>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import type { FilterRuleFields } from '@/types'
import { parseCommaList, ruleHasConditions } from '@/utils/filter'

const props = defineProps<{
  rule?: FilterRuleFields | null
}>()

const hasConditions = computed(() => ruleHasConditions(props.rule))
const includeKeywords = computed(() => parseCommaList(props.rule?.include_keywords))
const excludeKeywords = computed(() => parseCommaList(props.rule?.exclude_keywords))
const subtitleGroups = computed(() => parseCommaList(props.rule?.subtitle_groups))
const languages = computed(() => parseCommaList(props.rule?.language))
const regexPattern = computed(() => props.rule?.regex_pattern || '')

const episodeRange = computed(() => {
  const min = props.rule?.min_episode
  const max = props.rule?.max_episode
  if (min !== null && min !== undefined && max !== null && max !== undefined) {
    return `${min}–${max} 集`
  }
  if (min !== null && min !== undefined) return `≥ ${min} 集`
  if (max !== null && max !== undefined) return `≤ ${max} 集`
  return ''
})
</script>

<style scoped lang="scss">
.filter-rule-summary {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.rule-row {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  min-width: 0;
  font-size: 12px;
  line-height: 1.5;
}

.rule-label {
  flex: 0 0 42px;
  color: var(--el-text-color-secondary);
  white-space: nowrap;
}

.rule-values {
  display: flex;
  flex: 1 1 auto;
  flex-wrap: wrap;
  gap: 4px 6px;
  min-width: 0;
}

.rule-tag {
  max-width: 100%;
  padding: 1px 7px;
  border: 1px solid var(--el-color-primary-light-7);
  border-radius: 999px;
  background: var(--el-color-primary-light-9);
  color: var(--el-color-primary-dark-2);
  overflow-wrap: anywhere;
}

.rule-code {
  max-width: 100%;
  padding: 1px 6px;
  border-radius: 4px;
  background: var(--el-fill-color-light);
  color: var(--el-text-color-regular);
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 12px;
  overflow-wrap: anywhere;
  word-break: break-word;
  white-space: pre-wrap;
}

.rule-empty {
  color: var(--el-text-color-secondary);
  font-size: 12px;
  line-height: 1.5;
}
</style>
