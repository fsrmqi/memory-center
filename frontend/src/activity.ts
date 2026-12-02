import { shallowRef } from 'vue'
import type { Item } from './api'

export type Activity = { task:Item; type:'index'|'knowledge' }
export const activities = shallowRef<Activity[]>([])
export function showActivity(task:Item,type:Activity['type']) {
  activities.value = [{task,type},...activities.value.filter(item=>item.type!==type||item.task.id!==task.id)].slice(0,20)
}
