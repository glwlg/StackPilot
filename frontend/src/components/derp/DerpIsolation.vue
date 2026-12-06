<script setup lang="ts">
import { computed } from 'vue'
import { DEFAULT_ACL } from '@/components/derp/labels'
import { useDerp } from '@/composables/useDerp'

const { relay } = useDerp()
const statements = computed(() => relay.value?.acl_policy.statements?.filter(Boolean) || DEFAULT_ACL)
</script>

<template>
  <section class="panel panel-flat">
    <div class="panel-header">
      <h2 class="panel-title">访问隔离</h2>
    </div>
    <div class="panel-body stack-sm">
      <p>允许使用中继，不代表允许访问其他设备。</p>
      <ul class="derp-acl">
        <li v-for="line in statements" :key="line">{{ line }}</li>
      </ul>
    </div>
  </section>
</template>

<style scoped>
.derp-acl {
  margin: 0;
  padding-left: 18px;
}
.derp-acl li + li {
  margin-top: 4px;
}
</style>
