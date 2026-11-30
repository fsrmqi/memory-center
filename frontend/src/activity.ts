import { shallowRef } from 'vue'
import type { Item } from './api'

export type Activity = { task:Item; type:'index'|'knowledge' }
export const activity = shallowRef<Activity>()
export function showActivity(task:Item,type:Activity['type']) {
  activity.value = {task,type}
}
