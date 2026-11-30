import {ref} from 'vue'
type ConfirmationOptions = {title:string; cancel?:string; destructive?:boolean}
export const confirmation=ref<({message:string;accept:string}&ConfirmationOptions)|null>(null)
let resolve:((value:boolean)=>void)|null=null
export function confirmAction(message:string,accept='确认',options:ConfirmationOptions={title:'未保存内容',cancel:'继续编辑'}){
  if(resolve)return Promise.resolve(false)
  confirmation.value={message,accept,...options}
  return new Promise<boolean>(done=>{resolve=done})
}
export function answerConfirmation(value:boolean){const done=resolve;resolve=null;confirmation.value=null;done?.(value)}
