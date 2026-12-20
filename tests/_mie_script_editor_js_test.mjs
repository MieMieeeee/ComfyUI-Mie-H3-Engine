import fs from 'node:fs'
import vm from 'node:vm'
import assert from 'node:assert/strict'
let read=f=>fs.readFileSync(f,'utf8'),pie=JSON.parse(read('webapp/examples/red_bean.application.json')).script
let store=new Map(), api={get:async p=>({json:structuredClone(pie)})}
let ctx=vm.createContext({window:{localStorage:{getItem:k=>store.get(k),setItem:(k,v)=>store.set(k,v),removeItem:k=>store.delete(k)},confirm:()=>true},console,api})
const shell=read('webapp/static/js/shell.js')
vm.runInContext(shell.slice(shell.indexOf("const SCRIPT_SPEECH_VERBS"),shell.indexOf("function castSlotLabel")),ctx)
for (let n of ['intake','editor']) vm.runInContext(read('webapp/static/js/scripts-'+n+'.js'),ctx)
function page(){let result=ctx.scriptsPage();Object.assign(result,{queueValidate(){},queueDraft(){},load:async()=>{}});return result}
let p=page()
await p.open(pie.name)
if(p.loadError)throw Error(p.loadError)
assert.equal(p.savedLabel, '已保存')
p.splitBefore(1)
p.saveDraft()
assert.equal(p.buildPayload().shots.length,6)
assert.equal(p.isDirty,true)
assert.equal(store.size,1)
let fresh=page()
await fresh.open(pie.name)
fresh.restoreDraft()
assert.equal(fresh.buildPayload().shots.length,6)
p.mergeUp(1);p.shotDurations[0]+=1
assert.equal(p.isDirty,true)
let finish,sent
p.model.look='v1'
p.persistScript=async payload=>{sent=payload;return new Promise(res=>finish=()=>res({name:pie.name,status:'saved'}))}
let request=p.save()
p.model.look='v2'
p.saveDraft()
finish()
await request
assert.equal(sent.look,'v1')
assert.equal(p.savedLabel,'未保存')
assert.equal(p.readDraft(pie.name).model.look,'v2')
let a=page(),release
api.get=async path=>path.endsWith('/versions')?{}:path.endsWith('/A')?new Promise(r=>release=()=>r({json:{...structuredClone(pie),name:'A'}})):{json:{...structuredClone(pie),name:'B'}}
let first=a.open('A')
await new Promise(r=>setTimeout(r,1))
await a.open('B')
a.model.look='B-changed'
release()
await first
assert.equal(a.selected,'B')
assert.equal(a.model.name,'B')
assert.equal(a.model.look,'B-changed')
