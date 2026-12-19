// Node-only smoke test for the offline page. Memory-backed DOM, no persistence or downloads.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict')
const html=fs.readFileSync(process.argv[2],'utf8'),script=html.split('<script>')[1].split('</script>')[0]
const elements=new Map(),store=new Map()
class Element{
 constructor(){this.value='';this.style={};this.children=[];this.naturalWidth=960;this.naturalHeight=540}
 set id(s){elements.set(s,this)}
 setAttribute(k,v){assert(!['NaN','undefined'].includes(String(v)),k)}
 append(...xs){this.children.push(...xs)}
 replaceChildren(){this.children=[]}
 add(x){this.append(x)}
}
const get=id=>{if(!elements.has(id))elements.set(id,new Element());return elements.get(id)}
const document={getElementById:get,querySelector:get,createElement:()=>new Element(),createElementNS:()=>new Element()}
get('status').value='pending'
const ctx={document,window:{scrollTo(){}},Option:class{},localStorage:{length:0,setItem:(k,v)=>store.set(k,v)},assert}
vm.runInNewContext(script+`
assert.equal(list.length,tasks.length);
assert.equal(list[0][8],'survey');
for(const code of Object.keys(tags)){
 $('tag').value=code;build();assert(list.length>0);assert(current[7].includes(code));$('picture').onload();
 assert.equal($('boxes').children.length,2*current[9].filter(o=>o[1]?.length===4).length)
}
$('tag').value='K08';$('boat').value='USV_03';$('scene').value='S09';build();assert(current);$('picture').onload();
const first=current,qty=list.length;
assert($('open').href.endsWith(first[6]));
for(const [k]of base)$(k).value='unknown';
$('image_clarity').value='clear';$('reviewer').value='test';
first[9].forEach((_,i)=>{for(const [k]of fields)$('t'+i+k).value='unknown'});
$('decision').value='uncertain';$('review').onsubmit({preventDefault(){}});
assert.equal(list.length,qty-1);assert.equal(done.size,1);
$('status').value='reviewed';build();assert.equal(current[0],first[0]);assert.equal($('reviewer').value,'test');
assert.equal($('decision').value,'uncertain');assert.equal($('image_clarity').value,'clear');
assert.throws(()=>check({...done.get(first[0]),source:'offline_geometry'}))
assert.equal(done.get(first[0]).targets.length,first[9].length);
$('picture').onerror();assert($('save').disabled);
`
,ctx,{timeout:20000})
console.log("Queue, 15 tags, three filters, box geometry, transient submission, reload, missing image: passed")
