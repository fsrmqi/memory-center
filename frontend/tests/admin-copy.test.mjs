import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

const governance = readFileSync(new URL('../src/components/Governance.vue', import.meta.url), 'utf8')
const jobs = readFileSync(new URL('../src/components/Jobs.vue', import.meta.url), 'utf8')
const knowledge = readFileSync(new URL('../src/components/Knowledge.vue', import.meta.url), 'utf8')

test('知识治理不再提供会直接执行的索引和校验', () => {
  assert.equal(governance.includes('增量索引'), false)
  assert.equal(governance.includes('治理校验'), false)
  assert.match(governance, /知识索引和知识库校验在后台任务/)
  assert.match(governance, /value="analyze"/)
})

test('成功的索引任务不能直接删除，失败记录把删除收进更多操作', () => {
  assert.equal(jobs.includes("'succeeded'"), true)
  assert.doesNotMatch(jobs, /succeeded'\]\.includes\(item\.status/)
  assert.match(jobs, /failed','cancelled','interrupted'\]\.includes\(item\.status\|\|''\)" class="row-more"/)
  assert.match(jobs, /更新知识索引/)
  assert.match(jobs, /校验知识库/)
  assert.match(jobs, /删除后无法恢复这一条任务记录/)
  assert.match(jobs, /保留记录/)
})

test('查找叫查知识，空的长期记忆只提示添加第一条内容', () => {
  assert.match(knowledge, /搜索个人记录、待办、日周回顾、个人知识、Wiki 和当前项目/)
  assert.match(knowledge, /搜索个人记录、待办、日周回顾、个人知识和 Wiki。/)
  assert.match(knowledge, /添加第一条内容/)
  assert.equal(knowledge.includes('添加文档、写下经验'), false)
  assert.match(knowledge, />查知识</)
  assert.match(knowledge, /拒绝这条事实？/)
  assert.match(knowledge, /保留待确认/)
  assert.match(knowledge, /estimated_external_calls/)
  assert.match(knowledge, /estimated_internal_unresolved/)
})

test('后台任务适配 6.0.0b30 的调度阶段、零拷贝复用、解析性能与健康提示', () => {
  assert.match(jobs, /scheduling:'任务调度'/)
  assert.match(jobs, /零拷贝复用/)
  assert.match(jobs, /budget_warnings/)
  assert.match(jobs, /service_metrics/)
})

test('调用监控、后台任务与 Skill 详情统一使用弹窗而非表格下方展开', () => {
  const traces = readFileSync(new URL('../src/components/CallTraces.vue', import.meta.url), 'utf8')
  const skills = readFileSync(new URL('../src/components/Skills.vue', import.meta.url), 'utf8')
  const discovery = readFileSync(new URL('../src/components/SkillDiscovery.vue', import.meta.url), 'utf8')
  const dialog = readFileSync(new URL('../src/components/DetailDialog.vue', import.meta.url), 'utf8')

  for (const source of [traces, jobs, skills, discovery]) {
    assert.match(source, /import DetailDialog from '\.\/DetailDialog\.vue'/)
    assert.match(source, /<DetailDialog\b/)
  }
  assert.doesNotMatch(traces, /scrollIntoView/)
  assert.doesNotMatch(traces, /<section v-if="detail" class="trace-detail">/)
  assert.doesNotMatch(jobs, /scrollIntoView/)
  assert.doesNotMatch(jobs, /<section v-if="detail" ref="detailPanel"/)
  assert.doesNotMatch(skills, /<section v-if="viewed" class="form-panel skill-panel">/)
  assert.doesNotMatch(skills, /<section v-if="result" class="form-panel skill-panel">/)
  assert.doesNotMatch(discovery, /class="discovered-reader"/)
  assert.match(dialog, /showModal\(\)/)
  assert.match(dialog, /@cancel\.prevent="requestClose"/)
})

test('主题配置与样式默认支持跟随系统浅色／深色外观', () => {
  const html = readFileSync(new URL('../index.html', import.meta.url), 'utf8')
  const css = readFileSync(new URL('../src/theme.css', import.meta.url), 'utf8')
  const app = readFileSync(new URL('../src/App.vue', import.meta.url), 'utf8')
  assert.match(html, /prefers-color-scheme: dark/)
  assert.match(html, /name="theme-color"/)
  assert.match(css, /@media \(prefers-color-scheme: dark\)/)
  assert.match(app, /role="radiogroup" aria-label="界面外观"/)
  assert.doesNotMatch(app, /background: #e6dcc5/)
})
