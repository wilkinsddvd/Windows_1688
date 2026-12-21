import {useEffect,useState,type ReactNode} from 'react';
import {api} from './api';
import type {Product} from './models';

type Selection=Product & {editedImage?:string};
type Row={account:string;id:string;product:Selection};
function storage<T>(mode:IDBTransactionMode, operation:(store:IDBObjectStore,done:(value:T)=>void)=>void):Promise<T>{
 return new Promise((resolve,reject)=>{
  const open=indexedDB.open('1688-shortlist',1);
  open.onupgradeneeded=()=>open.result.createObjectStore('products',{keyPath:['account','id']});
  open.onerror=()=>reject(new Error('无法打开本机选品库'));
  open.onsuccess=()=>{
   const db=open.result;
   const tx=db.transaction('products',mode);
   let value:T;
   tx.oncomplete=()=>{db.close();resolve(value)};
   tx.onabort=()=>{db.close();reject(new Error(tx.error?.name==='QuotaExceededError'?'本机空间不足，无法保存选品':'本机选品库读写失败'))};
   try{operation(tx.objectStore('products'),v=>{value=v})}catch(e){tx.abort();reject(e)}
  };
 });
}
export function putSelection(account:string,product:Selection,onlyNew=false){
 return storage<boolean>('readwrite',(store,done)=>{
  const key=[account,product.offer_id];
  const save=()=>{store.put({account,id:product.offer_id,product} satisfies Row);done(true)};
  if(!onlyNew){save();return}
  const req=store.getKey(key);req.onsuccess=()=>{if(req.result!==undefined)done(false);else save()};
 });
}
const list=(account:string)=>storage<Selection[]>('readonly',(store,done)=>{
 const req=store.getAll(IDBKeyRange.bound([account],[account,[]]));
 req.onsuccess=()=>done((req.result as Row[]).map(row=>row.product));
});
const imageUrl=(url?:string)=>url?.startsWith('//')?'https:'+url:url?.replace(/^http:\/\//,'https://');
export function Shortlist({account,renderImageEdit,renderPublish}:{account:string;renderPublish:(product:Selection)=>ReactNode;renderImageEdit:(original:string|undefined,apply:(image:string)=>Promise<void>)=>ReactNode}){
 const [items,setItems]=useState<Selection[]>([]),[results,setResults]=useState<Product[]>([]),[query,setQuery]=useState(''),[filter,setFilter]=useState('');
 const [editing,setEditing]=useState<Selection>(),[error,setError]=useState(''),[notice,setNotice]=useState(''),[busy,setBusy]=useState(false);
 const [page,setPage]=useState(1),[more,setMore]=useState(false),[searched,setSearched]=useState<string>();
 useEffect(()=>{let active=true;void list(account).then(rows=>{if(active)setItems(rows)}).catch(e=>{if(active)setError(String(e))});return()=>{active=false}},[account]);
 async function act(fn:()=>Promise<void>){setBusy(true);setError('');setNotice('');try{await fn()}catch(e){setError(String(e))}finally{setBusy(false)}}
 async function search(q:string,n:number){
  const result=await api.products(new URLSearchParams({q,page:String(n)}).toString());
  if(result.code!==0||!Array.isArray(result.data?.items))throw new Error(result.msg||'商品库查询失败');
  setResults(result.data.items);setPage(n);setSearched(q);setMore(n*(result.data.page_size||50)<result.data.total);
 }
 async function add(p:Product){
  const result=await api.product(p.offer_id);
  if(result.code!==0||!result.data)throw new Error(result.msg||'读取商品详情失败');
  const added=await putSelection(account,result.data,true);
  setItems(await list(account));setNotice(added?'已加入选品库':'该商品已在选品库');
 }
 async function save(product:Selection){await putSelection(account,product);setItems(rows=>rows.map(row=>row.offer_id===product.offer_id?product:row));}
 const saved=items.find(p=>p.offer_id===editing?.offer_id);
 const dirty=!!editing&&!!saved&&['title','price','source','description'].some(k=>editing[k as keyof Selection]!==saved[k as keyof Selection]);
 const close=()=>{if(!busy&&(!dirty||confirm('放弃未保存的修改？')))setEditing(undefined)};
 return <>
  {error&&<p role="alert">{error}</p>}{notice&&<p role="status">{notice}</p>}
  <div className="panel"><h2>从商品库添加</h2>
   <form className="toolbar" onSubmit={e=>{e.preventDefault();void act(()=>search(query.trim(),1))}}><input aria-label="搜索商品库" placeholder="输入商品名称" value={query} onChange={e=>setQuery(e.target.value)}/><button disabled={busy}>{busy?'处理中…':'搜索商品库'}</button></form>
   {searched!==undefined&&results.length===0&&<p>没有找到匹配的商品。</p>}
   {results.map(p=><div className="row" key={p.offer_id}><span>{p.title} · {p.price||'暂无价格'}</span><button disabled={busy||items.some(x=>x.offer_id===p.offer_id)} onClick={()=>void act(()=>add(p))}>{items.some(x=>x.offer_id===p.offer_id)?'已加入':'加入选品库'}</button></div>)}
   {searched!==undefined&&(page>1||more)&&<div className="toolbar"><button disabled={busy||page<=1} onClick={()=>void act(()=>search(searched,page-1))}>上一页</button><span>第 {page} 页</span><button disabled={busy||!more} onClick={()=>void act(()=>search(searched,page+1))}>下一页</button></div>}
  </div>
  <div className="panel"><h2>我的选品（{items.length}）</h2><p>选品资料和改图结果保存在当前设备。</p><input aria-label="筛选已选商品" placeholder="按名称或货源筛选已选商品" value={filter} onChange={e=>setFilter(e.target.value)}/>
   {!items.length&&<p>暂无选品。可从上方搜索，或从商品详情加入。</p>}
   <div className="grid">{items.filter(p=>`${p.title} ${p.source||''}`.toLowerCase().includes(filter.trim().toLowerCase())).map(p=><article className="card" key={p.offer_id}>
    {(p.editedImage||p.image_url)&&<div className="thumb"><img src={p.editedImage||imageUrl(p.image_url)} alt="选品主图" loading="lazy" referrerPolicy="no-referrer"/></div>}
    <h3>{p.title}</h3><p>{p.price||'暂无价格'} · {p.source||'1688'}</p><button disabled={busy} onClick={()=>setEditing({...p})}>编辑资料 / AI 改图</button>
    <button disabled={busy} onClick={()=>{if(confirm(`从选品库移除「${p.title}」？`))void act(async()=>{await storage<void>('readwrite',(store,done)=>{store.delete([account,p.offer_id]);done()});setItems(rows=>rows.filter(row=>row.offer_id!==p.offer_id));setNotice('已移除选品')})}}>移除</button>
   </article>)}</div>
  </div>
  {editing&&saved&&<div className="modal drawer"><article className="detail" role="dialog" aria-modal="true" aria-label="编辑选品"><header className="dialog-header"><h2>编辑选品</h2><button autoFocus onClick={close}>关闭</button></header><div className="dialog-body">
   {error&&<p role="alert">{error}</p>}{notice&&<p role="status">{notice}</p>}
   <form id="selection-edit" className="selection-fields" onSubmit={e=>{e.preventDefault();void act(async()=>{if(!editing.title.trim())throw new Error('请输入商品名称');await save({...editing,title:editing.title.trim(),price:editing.price?.trim(),editedImage:saved.editedImage});setNotice('选品资料已保存')})}}>
    <label>商品名称<input required maxLength={500} value={editing.title} onChange={e=>setEditing({...editing,title:e.target.value})}/></label>
    <label>价格<input maxLength={200} placeholder="例如 ¥19.90 或 ¥15–20" value={editing.price||''} onChange={e=>setEditing({...editing,price:e.target.value})}/></label>
    <label>货源<input maxLength={500} value={editing.source||''} onChange={e=>setEditing({...editing,source:e.target.value})}/></label>
    <label>商品详情<textarea rows={5} value={editing.description||''} onChange={e=>setEditing({...editing,description:e.target.value})}/></label>

   </form>
   {(saved.editedImage||saved.image_url)&&<img className="hero" src={saved.editedImage||imageUrl(saved.image_url)} alt="当前选品主图" referrerPolicy="no-referrer"/>}
   {renderPublish(saved)}
   {renderImageEdit(saved.editedImage||saved.image_url,async image=>{setBusy(true);try{await save({...saved,editedImage:image});setNotice('AI 图片已保存为选品主图')}finally{setBusy(false)}})}
  </div><footer className="dialog-actions">{dirty&&<span>有未保存的修改</span>}<button type="submit" form="selection-edit" disabled={busy||!dirty}>保存资料</button></footer></article></div>}
 </>;
}
