import {useState} from 'react';
import {invoke} from '@tauri-apps/api/core';
import type {Store} from './OzonStores';
import type {Product} from './models';
const fields=[['offer_id','商家货号'],['name','商品标题'],['description_category_id','Ozon 类目 ID'],['type_id','商品类型 ID'],['price','销售价（店铺币种）'],['currency_code','币种代码'],['vat','VAT（按店铺要求）'],['width','包装宽 mm'],['height','包装高 mm'],['depth','包装长 mm'],['weight','包装重 g']] as const;
const statuses:Record<string,string>={pending:'排队处理中',imported:'导入成功（可售状态请在卖家后台确认）',failed:'导入失败',skipped:'无变更，已跳过'};
type ImportRow={offer_id?:string;status?:string;errors?:{code?:string;description?:string;message?:string;field?:string}[]};
export function OzonPublish({product,stores}:{product:Product;stores:Store[]}){
 const [shop,S]=useState(stores[0]?.clientId||''),[form,F]=useState<Record<string,string>>({offer_id:`1688-${product.offer_id}`,name:product.title,vat:'0'}),[images,I]=useState(product.image_url?.replace(/^\/\//,'https:')||''),[attributes,A]=useState('[]'),[busy,B]=useState(false),[error,E]=useState(''),[result,R]=useState<unknown>(null);
 const key=`ozon-import:${shop}:${product.offer_id}`;
 const task=localStorage.getItem(key);
 const store=stores.find(s=>s.clientId===shop);
 async function call(action:string,payload:unknown){if(!store||busy)return;B(true);E('');R(null);try{
 const data=await invoke<{result?:{task_id?:string}}>('ozon_publish',{clientId:store.clientId,apiKey:store.apiKey,action,payload});
 if(action==='import'){const id=data.result?.task_id;if(!id)throw new Error('未收到导入任务编号，请先到卖家后台核对货号');localStorage.setItem(key,id);R(`任务 ${id} 已提交，等待 Ozon 处理`)}else {
 const rows=(data.result as {items?:ImportRow[]}|undefined)?.items;
 if(!Array.isArray(rows))throw new Error('Ozon 未返回有效的任务商品列表');
 R(rows);
 }
 }catch(e){E(String(e))}finally{B(false)}}
 return <details><summary>发布到 Ozon</summary>{!stores.length?<p>请先在「Ozon 店铺」测试连接并添加店铺。</p>:<form className="selection-fields" onSubmit={e=>{e.preventDefault();try{
 const urls=images.split(/\s+/).filter(Boolean);if(!urls.length||urls.some(v=>!/^https:\/\//i.test(v)))throw new Error('请填写至少一张公网 HTTPS 图片');
 if(urls.length>50)throw new Error('最多填写 50 张图片');
 if(!form.offer_id.trim()||[...form.offer_id.trim()].length>50)throw new Error('商家货号须为 1–50 个字符');
 if(!['RUB','BYN','KZT','EUR','USD','CNY'].includes(form.currency_code))throw new Error('请输入与店铺一致的币种代码');
 if(!['0','0.05','0.07','0.1','0.2','0.22'].includes(form.vat))throw new Error('请输入 Ozon 支持的 VAT 税率');
 const attrs=JSON.parse(attributes);if(!Array.isArray(attrs))throw new Error('类目属性须为 JSON 数组');
 const item:Record<string,unknown>={...form,offer_id:form.offer_id.trim(),images:urls,attributes:attrs,dimension_unit:'mm',weight_unit:'g'};
 for(const k of ['description_category_id','type_id','width','height','depth','weight']){const n=Number(form[k]);if(!Number.isSafeInteger(n)||n<=0)throw new Error(`${k} 必须为正整数`);item[k]=n}
 if(!/^\d+(\.\d{1,2})?$/.test(form.price)||Number(form.price)<=0)throw new Error('销售价必须为正数，最多两位小数');
 if(confirm(`提交「${form.name}」到 ${store?.name}？货号 ${form.offer_id}。相同货号可能更新已有商品。`))void call('import',{items:[item]});
 }catch(err){E(String(err))}}}><fieldset disabled={busy} className="selection-fields"><legend>商品发布资料</legend><label>目标店铺<select value={shop} onChange={e=>{S(e.target.value);R(null);E('')}}>{stores.map(s=><option key={s.clientId} value={s.clientId}>{s.name}</option>)}</select></label>
 {fields.map(([id,label])=><label key={id}>{label}<input required value={form[id]||''} onChange={e=>F({...form,[id]:e.target.value.trimStart()})}/></label>)}
 <label>公网 JPG / PNG 图片链接（每行一个，首张为主图）<textarea required value={images} onChange={e=>I(e.target.value)}/></label><p>如需使用 AI 改图，先将结果上传到可公开访问的 HTTPS 图床，再替换图片链接。</p>
 <label>类目属性 JSON（按 Ozon 类目要求填写）<textarea required value={attributes} onChange={e=>A(e.target.value)}/></label>
 <a href="https://docs.ozon.ru/api/seller/" target="_blank" rel="noreferrer">Ozon Seller API 文档</a><button>提交 Ozon 审核</button>{task&&<button type="button" onClick={()=>void call('status',{task_id:task})}>查询导入任务 {task}</button>}</fieldset></form>}
 {error&&<p role="alert">{error}</p>}{typeof result==='string'&&<p role="status">{result}</p>}{Array.isArray(result)&&<div role="status">{result.length===0&&<p>Ozon 暂未返回商品处理结果。</p>}{(result as ImportRow[]).map((row,i)=><div key={i}><p>{row.offer_id}：{statuses[row.status||'']||row.status||'未知状态'}</p>{row.errors?.map((err,j)=><p key={j}>{[err.field,err.description||err.message||err.code].filter(Boolean).join('：')}</p>)}</div>)}</div>}</details>
}
