<script setup lang="ts">
import { computed } from 'vue'
const props = defineProps<{ source: string }>()
const href = computed(() => { try { const u = new URL(props.source); return ['https:', 'http:'].includes(u.protocol) && !u.username && !u.password ? u.href : null } catch { return null } })
</script>
<template><a v-if="href" :href="href" target="_blank" rel="noopener noreferrer">{{ source }} ↗</a><span v-else>{{ source }}</span></template>
