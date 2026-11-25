<script setup lang="ts">
import type { DialogCloseProps } from 'reka-ui';
import { DialogClose } from 'reka-ui';
import { omitUndefinedProps } from '@/components/ui/props';
const props = defineProps<DialogCloseProps>();
</script>
<template>
  <DialogClose data-slot="dialog-close" v-bind="omitUndefinedProps(props)"><slot /></DialogClose>
</template>
