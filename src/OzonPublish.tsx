import {useState} from 'react';
import {storeAction} from './OzonStores';
import type {Store} from './OzonStores';
import type {Product} from './models';
import {initialDraft,field,imageUrls,candidates,assertAttributes,exactAttributes,vats,type Field,type CategoryPair,type Definition} from './ozonDraft';
const fields=[['offer_id','商家货号'],['name','商品标题'],['description_category_id','Ozon 类目 ID'],['type_id','商品类型 ID'],['price','销售价（店铺币种）'],['currency_code','币种代码'],['vat','VAT（按店铺要求）'],['width','包装宽 mm'],['height','包装高 mm'],['depth','包装长 mm'],['weight','包装重 g']] as const;
const statuses:Record<string,string>={pending:'排队处理中',imported:'导入成功（可售状态请在卖家后台确认）',failed:'导入失败',skipped:'无变更，已跳过'};
type ImportRow={offer_id?:string;status?:string;errors?:{code?:string;description?:string;message?:string;field?:string}[]};
export function OzonPublish({product,stores}:{product:Product & {editedImage?:string};stores:Store[]}){
 const [shop,S]=useState('');
 const selected=stores.some(s=>s.clientId===shop)?shop:(stores[0]?.clientId||'');
 const store=stores.find(s=>s.clientId===selected);
 return store?<PublishForm key={store.clientId} product={product} store={store} stores={stores} select={S}/>:<p>请先在「Ozon 店铺」添加授权。</p>;
}
function PublishForm({product,store,stores,select}:{product:Product & {editedImage?:string};store:Store;stores:Store[];select:(id:string)=>void}){
 const selected=store.clientId;
 const [draft,D]=useState(()=>initialDraft(product)),[attributes,A]=useState('[]'),[busy,B]=useState(false),[error,E]=useState(''),[result,R]=useState<unknown>(null);
 const [tree,T]=useState<CategoryPair[]>([]),[search,Q]=useState(''),[definitions,G]=useState<{key:string;rows:Definition[]}>(),[treeLoaded,L]=useState(false),[treeAt,Z]=useState('');
 const [verified,V]=useState(''),[confirmed,C]=useState(false),[note,N]=useState(''),[dict,H]=useState<{id:number;next:number;more:boolean;rows:{id:number;value:string}[]}>();
 const form=Object.fromEntries(Object.entries(draft.fields).map(([k,v])=>[k,v.value]));
 form.currency_code=store.currency||'';
 form.vat=form.vat??store.vat??'';
 const pairKey=`${form.description_category_id||''}:${form.type_id||''}`;
 const requestPair={description_category_id:Number(form.description_category_id),type_id:Number(form.type_id)};
 const choices=candidates(tree,product);
 const images=draft.images;
 const defs=definitions?.key===pairKey?definitions.rows:undefined;
 function edit(id:string,value:string){D(d=>({...d,fields:{...d.fields,[id]:field(value,'人工填写','user_confirmed')}}));C(false);if(id==='description_category_id'||id==='type_id'){G(undefined);A('[]');H(undefined)}}
 async function run(fn:()=>Promise<void>){if(busy)return;B(true);E('');try{await fn()}catch(e){E(String(e))}finally{B(false)}}
 async function dictionary(id:number,next=0){await run(async()=>{
  const {data}=await storeAction<{result:{id:number;value:string}[];has_next:boolean}>(store,'attribute-values',{...requestPair,attribute_id:id,last_value_id:next});
  if(!Array.isArray(data.result))throw Error('字典数据格式异常');
  H({id,next:data.result[data.result.length-1]?.id||0,more:data.has_next&&data.result.length>0,rows:data.result});
 })}
 const [record,setRecord]=useState<{store:string;offer:string;task?:string;state:string}>();
 const offer=(form.offer_id||'').trim();
 const task=record?.store===selected&&record.offer===offer?record.task:undefined;
 async function call(action:string,payload:unknown){if(!store||busy)return;B(true);E('');R(null);try{
 const response=await storeAction<{task_id?:string;items?:ImportRow[]}>(store,action,payload);
 const data={result:response.data};
 if(action==='import'){const id=data.result?.task_id;if(!id)throw new Error('未收到导入任务编号，请先到卖家后台核对货号');setRecord({store:selected,offer,task:id,state:'pending'});R(`任务 ${id} 已提交，等待 Ozon 处理`)}else {
 const rows=(data.result as {items?:ImportRow[]}|undefined)?.items;
 if(!Array.isArray(rows))throw new Error('Ozon 未返回有效的任务商品列表');
 R(rows);
 }
 }catch(e){E(String(e))}finally{B(false)}}
 async function findTask(){if(!store||busy||!offer)return;B(true);E('');R(null);try{
 const {data}=await storeAction<{task_id?:string;state:string}|null>(store,'import-task',{offer_id:offer});
 setRecord({store:selected,offer,task:data?.task_id,state:data?.state||''});
 R(data?data.task_id?`任务 ${data.task_id} 已找回，请查询导入结果。`:`提交记录：${({submitting:'提交中或待核对',unknown:'结果未知，请先核对卖家后台',rejected:'Ozon 已拒绝，可修正后再提交'} as Record<string,string>)[data.state]||data.state}`:'该店铺下没有此货号的提交记录');
 }catch(e){E(String(e))}finally{B(false)}}
 function check(){
  if(store.apiStatus!=='ok'||(store.expiresOn&&store.expiresOn<new Date().toISOString().slice(0,10)))throw Error('店铺授权无效或已过期');
  if(!/^[A-Za-z0-9_-]{1,50}$/.test(offer))throw Error('商家货号只能使用字母、数字、短横线和下划线（1–50 字符）');
  if(!form.name?.trim())throw Error('请输入商品标题');
  if(!form.currency_code||!vats.includes(form.vat))throw Error('请先配置店铺币种和 VAT');
  if(!/^\d{1,12}(\.\d{1,2})?$/.test(form.price)||Number(form.price)<=0)throw Error('请手填有效销售价');
  const item:Record<string,unknown>={offer_id:offer,name:form.name,price:form.price,currency_code:form.currency_code,vat:form.vat,dimension_unit:'mm',weight_unit:'g'};
  for(const k of ['description_category_id','type_id','width','height','depth','weight']){const n=Number(form[k]);if(!Number.isSafeInteger(n)||n<=0)throw Error(`请确认${fields.find(([id])=>id===k)?.[1]}`);item[k]=n}
  if(!treeLoaded||!tree.some(x=>x.category===Number(form.description_category_id)&&x.type===Number(form.type_id)))throw Error('所选类目和商品类型不在当前店铺已验证的 Ozon 目录中，请刷新并重新选择');
  if(!defs)throw Error('请读取所选类目与类型的属性定义');
  item.attributes=assertAttributes(attributes,defs);
  if(!verified||verified!==images)throw Error('请先完成当前图片列表的预检');
  item.images=imageUrls(images);
  if(!confirmed)throw Error('请确认类目、VAT、包装数据和必填属性');
  return item;
 }
 let blocker='';try{check()}catch(e){blocker=(e as Error).message}
 return <details><summary>发布到 Ozon</summary><form className="selection-fields" onSubmit={e=>{e.preventDefault();try{
 const item=check();if(confirm(`提交「${form.name}」到 ${store.name}？货号 ${offer}。`))void call('import',{items:[item]});
 }catch(err){E(String(err))}}}>
 <fieldset disabled={busy} className="selection-fields"><legend>商品发布资料</legend>
 <label>目标店铺<select value={selected} onChange={e=>select(e.target.value)}>{stores.map(s=><option key={s.clientId} value={s.clientId}>{s.name}</option>)}</select></label>
 <p>原始标题：{product.title}</p>
 <div className="toolbar">
 <button type="button" onClick={()=>void run(async()=>{const base=initialDraft(product);D(prev=>({...base,images:prev.images||base.images,fields:{...base.fields,...Object.fromEntries(Object.entries(prev.fields).filter(([,v])=>v.status==='user_confirmed'))}}));C(false);T([]);L(false);N('正在从当前 Ozon 店铺读取目录…');const response=await storeAction<{api_version:string;language:string;fetched_at:string;items:CategoryPair[]}>(store,'category-tree');if(!response.data||!Array.isArray(response.data.items)||!response.data.items.length)throw Error('云端未返回有效类目/类型组合；请检查 Ozon API 权限或云端版本');T(response.data.items);L(true);Z(response.data.fetched_at);N(`已读取 ${response.data.items.length} 个类目/类型组合（${response.data.api_version}，${response.data.fetched_at}）。请选中商品类别。`)}).catch(err=>{E(String(err));N('类目目录读取失败；当前未生成候选 ID。请核对云端 API 版本/店铺权限后重试。')})}>自动填写 Ozon 信息</button>
 <button type="button" onClick={()=>void run(async()=>{await storeAction(store,'draft-save',{source:product.offer_id,draft:{...draft,attributes}});N('草稿已保存')})}>保存草稿</button>
 <button type="button" onClick={()=>void run(async()=>{const {data}=await storeAction<(ReturnType<typeof initialDraft>&{attributes:string})|null>(store,'draft-load',{source:product.offer_id});if(!data){N('没有已保存草稿');return}if(!data.fields||typeof data.images!=='string'||typeof data.attributes!=='string')throw Error('草稿格式不兼容');D({fields:data.fields,images:data.images,imageNote:data.imageNote});A(data.attributes);G(undefined);H(undefined);V('');C(false);N('草稿已恢复，请重新校验')})}>恢复草稿</button>
 </div>
 {note&&<p role="status">{note}</p>}
 <details><summary>高级：手动验证类目 ID 和商品类型 ID</summary><div className="publish-grid"><label>Ozon 类目 ID<input inputMode="numeric" id={`manual-category-${selected}`} /></label><label>商品类型 ID<input inputMode="numeric" id={`manual-type-${selected}`} /></label></div><button type="button" onClick={()=>{const cat=Number((document.getElementById(`manual-category-${selected}`) as HTMLInputElement).value),typ=Number((document.getElementById(`manual-type-${selected}`) as HTMLInputElement).value);if(!treeLoaded||!tree.some(x=>x.category===cat&&x.type===typ)){E('该 ID 组合不在当前店铺已读取的 Ozon 目录中；请刷新目录或重新选择。');return}D(d=>({...d,fields:{...d.fields,description_category_id:field(String(cat),'当前店铺 Ozon 目录 · 手动选取','user_confirmed'),type_id:field(String(typ),'当前店铺 Ozon 目录 · 手动选取','user_confirmed')}}));G(undefined);A('[]');C(false);E('')}}>验证并使用此组合</button></details>
 {tree.length>0&&<div><p>当前店铺目录：{treeAt} · 共 {tree.length} 个类目/类型组合。<button type="button" onClick={()=>void run(async()=>{L(false);const response=await storeAction<{api_version:string;fetched_at:string;items:CategoryPair[]}>(store,'category-tree');if(!Array.isArray(response.data.items)||!response.data.items.length)throw Error('目录为空');T(response.data.items);L(true);Z(response.data.fetched_at);G(undefined);A('[]');C(false);N(`目录已刷新（${response.data.fetched_at}），请重新确认类目。`)})}>刷新目录</button></p><p>{choices.length?'候选按词匹配得分排序，请人工确认。':'未找到可靠候选，请按俄语类目名或 ID 搜索。'}</p>
 <input aria-label="搜索 Ozon 类目" placeholder="俄语类目名 / ID" value={search} onChange={e=>Q(e.target.value)}/>
 {(search.trim()?tree.filter(r=>`${r.label} ${r.category} ${r.type}`.toLowerCase().includes(search.trim().toLowerCase())).slice(0,25):choices).map(r=><button type="button" key={`${r.category}:${r.type}`} onClick={()=>{edit('description_category_id',String(r.category));edit('type_id',String(r.type));D(d=>({...d,fields:{...d.fields,description_category_id:field(String(r.category),r.label,'user_confirmed'),type_id:field(String(r.type),r.label,'user_confirmed')}}))}}>{r.label}{'score' in r?` · ${r.score}/100（${'matched' in r?r.matched:''}）`:''}</button>)}</div>}
 {[['商品与类目',0,4],['销售与税率',4,7],['包装尺寸与重量',7,11]].map(([title,start,end])=><fieldset key={title}><legend>{title}</legend><div className="publish-grid">{fields.slice(Number(start),Number(end)).map(([id,label])=>{const f:Field|undefined=draft.fields[id];return <label key={id}>{label}<input value={form[id]||''} readOnly={id==='currency_code'} onChange={e=>edit(id,e.target.value.trimStart())}/><small>{f?`${({auto_filled:'自动填写',user_confirmed:'人工填写',inferred:'推断值，须确认',conflict:'候选冲突',missing:'缺失'})[f.status]} · ${f.source}`:id==='price'?'人工填写':id==='vat'||id==='currency_code'?`店铺配置 ${store.preferencesUpdatedAt||''}`:'待选类目'}</small></label>})}</div></fieldset>)}
 <label>公网 JPG / PNG 图片链接（每行一个，首张为主图）<textarea value={images} onChange={e=>{D(d=>({...d,images:e.target.value}));V('');C(false)}}/></label>
 {draft.imageNote&&<p>{draft.imageNote}</p>}
 <button type="button" onClick={()=>void run(async()=>{
 const urls=imageUrls(images);V('');if(urls.length<1||urls.length>50)throw Error('请填写 1–50 张图片');
 for(const [i,text] of urls.entries()){
  const url=new URL(text);if(url.protocol!=='https:'||url.username||url.password||!/(?:\.[a-z]{2,})$/i.test(url.hostname)||/\.(local|internal|localhost)$/i.test(url.hostname))throw Error(`第 ${i+1} 张图片不是公网 HTTPS 链接`);
  const signal=AbortSignal.timeout(7000);
  const r=await fetch(url,{credentials:'omit',redirect:'error',referrerPolicy:'no-referrer',signal}).catch(()=>{throw Error(signal.aborted?`第 ${i+1} 张图片读取超时`:`第 ${i+1} 张图片无法由桌面端验证（网络、重定向或 CORS）。这不代表 Ozon 无法读取；请使用允许跨域读取的图床。`)});
  if(!r.ok||!/^image\/(jpeg|png)(;|$)/i.test(r.headers.get('content-type')||'')){await r.body?.cancel();throw Error(!r.ok?`第 ${i+1} 张图片返回 HTTP ${r.status}${[401,403].includes(r.status)?'（需要授权或被拒绝）':''}`:`第 ${i+1} 张图片响应格式不是 JPG 或 PNG`)}
  const reader=r.body?.getReader();if(!reader)throw Error(`第 ${i+1} 张图片为空`);
  const chunks:Uint8Array<ArrayBuffer>[]=[];let size=0;
  try{while(true){const chunk=await reader.read();if(chunk.done)break;size+=chunk.value.length;if(size>10*1024*1024)throw Error(`第 ${i+1} 张图片超过预检上限 10 MB`);chunks.push(new Uint8Array(chunk.value))}}catch(e){if(signal.aborted)throw Error(`第 ${i+1} 张图片读取超时`);throw e}finally{await reader.cancel().catch(()=>{})}
  if(!size)throw Error(`第 ${i+1} 张图片为空`);
  const decoded=await createImageBitmap(new Blob(chunks)).catch(()=>{throw Error(`第 ${i+1} 张图片内容无法解码`)});decoded.close();
 }
 V(images);N(`图片预检通过：${urls.length} 张`);
 })}>预检图片</button>
 <button type="button" onClick={()=>void run(async()=>{G(undefined);H(undefined);C(false);const {data}=await storeAction<Definition[]>(store,'category-attributes',requestPair);if(!Array.isArray(data)||data.some(d=>!Number.isSafeInteger(d.id)||typeof d.is_required!=='boolean'))throw Error('Ozon 属性定义格式异常');G({key:pairKey,rows:data});const mapped=exactAttributes(product,data);if(attributes.trim()==='[]'&&mapped.length)A(JSON.stringify(mapped,null,2));N(`已读取 ${data.length} 个属性定义；${mapped.length} 项精确匹配候选，请人工核对。`);})}>读取类目属性</button>
 {defs&&<details><summary>类目属性定义与字典</summary>{defs.map(d=><div key={d.id}>{d.name} · ID {d.id}{d.is_required?' · 必填':''}{d.dictionary_id&&<button type="button" onClick={()=>void dictionary(d.id)}>查字典</button>}</div>)}{dict&&<div>属性 {dict.id}：{dict.rows.map(r=><div key={r.id}>{r.id} · {r.value}</div>)}{dict.more&&<button type="button" onClick={()=>void dictionary(dict.id,dict.next)}>下一页</button>}</div>}</details>}
 <label>类目属性 JSON<textarea value={attributes} onChange={e=>{A(e.target.value);C(false)}}/></label>
 <label><input type="checkbox" checked={confirmed} onChange={e=>C(e.target.checked)}/>我已确认当前类目、VAT、包装规格及商品属性</label>
 <p role="status">{blocker||'表单预检通过，可以提交'}</p>
 <div className="toolbar publish-actions"><a href="https://docs.ozon.ru/api/seller/" target="_blank" rel="noreferrer">Ozon Seller API 文档</a><button disabled={Boolean(blocker)}>提交 Ozon 导入</button><button type="button" disabled={!offer||busy} onClick={()=>void findTask()}>按货号找回任务</button>{task&&<button type="button" onClick={()=>void call('status',{task_id:task})}>查询导入任务 {task}</button>}</div></fieldset></form>
 {error&&<p role="alert">{error}</p>}{typeof result==='string'&&<p role="status">{result}</p>}{Array.isArray(result)&&<div role="status">{result.length===0&&<p>Ozon 暂未返回商品处理结果。</p>}{(result as ImportRow[]).map((row,i)=><div key={i}><p>{row.offer_id}：{statuses[row.status||'']||row.status||'未知状态'}</p>{row.errors?.map((err,j)=><p key={j}>{[err.field,err.description||err.message||err.code].filter(Boolean).join('：')}</p>)}</div>)}</div>}</details>
}
