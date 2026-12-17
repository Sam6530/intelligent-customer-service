import { reactive, ref } from 'vue'
// 草稿只放内存，避免问答上下文进入 URL、localStorage 或其他账号。
export const questionDraft = ref('')
export const ticketDraft = reactive({ title: '', description: '', answer_id: '', conversation_id: '', confirmed_question: '', category: 'GENERAL' })
window.addEventListener('account-changed', () => {
  questionDraft.value = ''
  Object.assign(ticketDraft, { title: '', description: '', answer_id: '', conversation_id: '', confirmed_question: '', category: 'GENERAL' })
})
