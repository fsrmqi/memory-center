<script setup lang="ts">
import {nextTick,ref,watch} from 'vue'
import {confirmation,answerConfirmation} from '../confirmation'
import {closeDialog} from '../motion'
const answering=ref(false)
const dialog=ref<HTMLDialogElement|null>(null)
watch(confirmation,async value=>{if(value){await nextTick();dialog.value?.showModal()}})
async function answer(value:boolean) {
  if (answering.value) return
  answering.value=true
  await closeDialog(dialog.value)
  answering.value=false
  answerConfirmation(value)
}
</script>
<template>
  <dialog v-if="confirmation" ref="dialog" class="editor-dialog confirmation-dialog"
    aria-labelledby="confirmation-title" aria-describedby="confirmation-message" @cancel.prevent="answer(false)">
    <h2 id="confirmation-title">{{confirmation.title}}</h2>
    <p id="confirmation-message">{{confirmation.message}}</p>
    <div class="dialog-actions">
      <button autofocus @click="answer(false)">{{confirmation.cancel || '取消'}}</button>
      <button :class="confirmation.destructive?'danger':'primary'" @click="answer(true)">{{confirmation.accept}}</button>
    </div>
  </dialog>
</template>
<style scoped>.confirmation-dialog{max-width:480px}.confirmation-dialog p{line-height:1.8}</style>
