// Run with a fresh playwright-cli session and Vite on 127.0.0.1:5186.
// playwright-cli run-code --filename tests/omnibar.browser.js
async page => {
  const errors = []
  let releaseOld
  page.on('pageerror', error => errors.push(error.message))
  page.on('console', msg => { if (msg.text().includes('Runtime directive')) errors.push(msg.text()) })
  await page.route('**/api/v1/**', async route => {
    const request = route.request()
    const path = request.url().split('/api/v1/')[1]
    let json = { items: [], page: 1, pages: 1, total: 0 }
    if (path === 'service/status') json = { profile: 'full', auth_mode: 'local' }
    if (path.startsWith('workspaces?')) json.items = [{ workspace_id: 'ws_demo', name: 'Demo', services: [], status: 'active' }]
    if (path === 'personal/search') {
      const { query, full_text } = request.postDataJSON()
      if (query === 'old') await new Promise(resolve => { releaseOld = resolve })
      json = { sources: { project: 'top_k', wiki: 'top_k', todo: 'complete', record: 'complete' }, items: [
        { source_kind: 'project', workspace_id: 'ws_demo', title: 'Demo.java', line: 42, id: 'chunk', excerpt: full_text ? query + ' complete' : 'snippet' },
        { source_kind: 'wiki', id: 'guide.md', title: 'Guide', excerpt: 'summary' },
        { source_kind: 'todo', id: 'todo', state: 'done', title: 'Task', excerpt: 'selected task' },
        { source_kind: 'record', id: 'note', title: 'Note', excerpt: 'selected note' },
      ] }
    }
    if (path === 'governance/assistant_knowledge') json = { content: 'wiki ' + request.postDataJSON().parameters.path }
    await route.fulfill({json})
  })
  await page.setViewportSize({ width: 1440, height: 900 })
  page.setDefaultTimeout(3500)
  const press = key => page.keyboard.press(key)
  for (const mode of ['document','world']) {
    await page.goto('about:blank')
    await page.goto('http://127.0.0.1:5186/admin/#/' + mode)
    await page.locator(mode === 'world' ? '.omnibar-dock' : '.app-header').waitFor()
    if (await page.locator('.inbox-trigger').count()) throw Error('empty inbox')
    await press('Control+Shift+k')
    await page.locator('.omnibar input[placeholder*="想法"]').waitFor()
    const input = page.locator('.omnibar input')
    const modeButton = name => page.locator('.omni-modes').getByRole('button',{name})
    await modeButton('随手记').click()
    await input.fill('unfinished note')
    await modeButton('寻脉').click()
    const oldResponse = page.waitForResponse(res => res.url().endsWith('/personal/search') && res.request().postDataJSON().query === 'old')
    const oldRequest = page.waitForRequest(req => req.url().endsWith('/personal/search'))
    await input.fill('old')
    await press('Enter')
    await oldRequest
    await input.fill('new')
    await press('Enter')
    await page.locator('.omni-hit').first().waitFor()
    releaseOld()
    await (await oldResponse).finished()
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))))
    if (!await input.evaluate(el => document.activeElement === el)) throw Error('lost focus')
    const filter = name => page.locator('.omni-filters').getByRole('button',{name})
    await filter('待办').click()
    if (await page.locator('.omni-hit').count() !== 1) throw Error('source filter failed')
    await press('Enter')
    await page.locator('.omni-body').filter({hasText:'selected task'}).waitFor()
    await press('Escape')
    await filter('全部').click()
    for (const text of ['new complete','wiki guide.md','selected task','selected note']) {
      await press('Enter')
      await page.locator('.omni-body').filter({hasText:text}).waitFor()
      if (text === 'new complete' && !await page.locator('.omni-results').innerText().then(v => v.includes('42'))) throw Error('missing line')
      await press('Escape')
      await press('ArrowDown')
    }
    await press('Enter')
    await page.locator('.omni-results-head button').last().click()
    if (mode === 'world') {
      await page.locator('.world-drawer').waitFor()
      if (await input.isVisible()) throw Error('dock still visible')
      await page.locator('.world-btn-close').click()
      await input.waitFor()
      if (await input.inputValue() !== 'new') throw Error('query lost')
      await modeButton('随手记').click()
      if (await input.inputValue() !== 'unfinished note') throw Error('draft lost')
    } else {
      await input.waitFor({state:'hidden'})
      await press('Control+k')
      await input.waitFor()
      await press('Escape')
      await input.waitFor({state:'hidden'})
    }
  }
  if (errors.length) throw Error(errors.join(', '))
  return 'passed'
}
