import { createServer } from 'vite'
import { chromium } from 'playwright'
import { mkdir, mkdtemp, writeFile } from 'node:fs/promises'
import { execFileSync } from 'node:child_process'
import assert from 'node:assert/strict'

await mkdir('work/verification', {recursive:true})
const dir = await mkdtemp('work/verification/home-')
console.log(dir)
const log = []
const errors = []
let server, browser, context
try {
  server = await createServer({server:{host:'127.0.0.1',port:43127,strictPort:true,open:false}})
  await server.listen()
  const url = 'http://127.0.0.1:43127/'
  assert.equal(server.httpServer.address().port,43127)
  browser = await chromium.launch({executablePath:process.env.PIANO_CHROMIUM_PATH || undefined})
  context = await browser.newContext({viewport:{width:1440,height:960}})
  await context.tracing.start({screenshots:true,snapshots:true})
  const page = await context.newPage()
  page.on('pageerror', e=>errors.push(e.message))
  page.on('request', r=>{if(r.method()!=='GET') log.push([r.method(),new URL(r.url()).pathname])})
  page.setDefaultTimeout(15000)
  assert.ok((await page.goto(url,{waitUntil:'domcontentloaded', timeout:150000})).ok())
  assert.equal(page.url(),url)
  const button = name=>page.getByRole('button',{name,exact:true})
  const tempo = button('切换节拍速度')
  await tempo.waitFor()
  assert.match(await tempo.innerText(),/72/)
  await page.locator('[aria-label="右手钢琴键盘"] button').first().waitFor()
  await page.waitForFunction(() => {
    const el = document.querySelector('[aria-label="切换节拍速度"]')
    return el && Object.keys(el).some(k => k.startsWith('__reactProps') && typeof el[k]?.onClick === 'function')
  }, null, {timeout:150000})
  const shot = name=>page.screenshot({path:dir+'/'+name+'.png',fullPage:true})
  log.push(['doctor',url,execFileSync('git',['rev-parse','HEAD'],{encoding:'utf8'}).trim()])
  console.log('doctor passed')
  await shot('before')
  async function click(name,notice) {
    log.push(['click',name])
    await button(name).click()
    await page.locator('p.sr-only[aria-live="polite"]').filter({hasText:notice}).waitFor({state:'attached'})
    assert.equal(await page.locator('p.sr-only[aria-live="polite"]').innerText(),notice)
    log.push(['notice',notice])
  }
  await click('切换节拍速度','节拍速度已调整')
  assert.match(await tempo.innerText(),/76/)
  await shot('tempo')
  await click('双手合奏','双手合奏将在下一章节解锁')
  for(const hand of ['左手','右手']) {
    await click(hand,'已切换到'+hand+'练习')
    assert.equal(await button(hand).getAttribute('aria-pressed'),'true')
    await page.locator('[aria-label="'+hand+'钢琴键盘"] button').first().waitFor()
    await shot(hand)
  }
  for(const [active,msg] of [[true,'正在跟随月光节拍练习…'],[false,'练习已暂停，可以从当前小节继续']]){
    await click('播放或暂停练习乐谱',msg)
    assert.equal(await page.locator('.score-button.active').count(),Number(active))
    await shot(active?'playing':'paused')
  }
  assert.deepEqual(errors,[])
  console.log('home passed')
} catch(e) {
  errors.push(String(e))
  throw e
} finally {
  try {
    await writeFile(dir+'/actions.json',JSON.stringify({log,errors},null,2))
    await context?.tracing.stop({path:dir+'/trace.zip'})
  } finally {
    try { await browser?.close() } finally { await server?.close() }
  }
}
