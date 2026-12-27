import { chromium } from 'playwright';
import { readFile } from 'node:fs/promises';
import assert from 'node:assert/strict';
const browser = await chromium.launch();
try {
  const page=await browser.newPage();
  page.on("pageerror",e=>console.error(e.message));
  page.on("console",m=>{if(m.type()==="error")console.error(m.text())});
  page.setDefaultTimeout(8000);
  let expired=false;
  await page.clock.install();
  await page.route('**/*',async route=>{
    const url=new URL(route.request().url());
    if(url.hostname!=='mock.test')return route.abort();
    const path=url.pathname;
    if(['/','/app.js','/styles.css'].includes(path))return route.fulfill({path:'dist/'+(path==='/'?'index.html':path.slice(1))});
    if(expired && path.endsWith("/progress"))return route.fulfill({status:401,json:{}});
    const plan=JSON.parse(await readFile('../examples/esports-server.json','utf8'));
    const routes={
      '/api/guilds':{guilds:{10:'Synthetic server'},catalog:{esports:'Esports'}},
      '/api/guilds/10':{resources:[{id:'1',name:'general',kind:'text',position:0,parent:null}],timestamp:'2026-01-01'},
      '/api/guilds/10/progress':{status:'complete'},
      '/api/guilds/10/simulate':{view:true,post:false,connect:false},
      '/api/catalog/esports':plan,
      '/api/validate':path==="/api/validate"?route.request().postDataJSON():null
    };
    return route.fulfill({json:routes[path]});
  });
  await page.goto('https://mock.test/');
  await page.getByRole('button',{name:'# general'}).click();
  await page.getByText(/view yes/).waitFor();
  await page.getByLabel('Start a new draft').selectOption('esports');
  await page.locator('input[value="Cench HQ"]').waitFor();
  await page.getByLabel('Server name').fill('My club');
  const download=page.waitForEvent('download');
  await page.getByRole('button',{name:'Validate & download'}).click();
  const file=await download;
  assert.equal(JSON.parse(await readFile(await file.path(),'utf8')).server_name,'My club');
  expired=true;
  await page.clock.fastForward(16000);
  await page.getByText(/Access expired/).waitFor();
  assert.equal(await page.getByLabel('Server name').inputValue(),'My club');
  assert.equal(await page.getByRole('button',{name:'# general'}).count(),0);
  expired=false;
  await page.getByRole('button',{name:'Retry access'}).click();
  await page.getByRole('button',{name:'# general'}).waitFor();
  assert.equal(await page.getByLabel('Server name').inputValue(),'My club');
  await page.setViewportSize({width:375,height:812});
  assert(await page.evaluate(()=>document.body.scrollWidth<=innerWidth));
}finally{await browser.close()}
