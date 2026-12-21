import type {Product} from './models';
export const currencies=['RUB','BYN','KZT','EUR','USD','CNY'];
export const vats=['0','0.05','0.07','0.1','0.2','0.22'];
export type Field={value:string;source:string;status:'auto_filled'|'user_confirmed'|'inferred'|'missing'|'conflict'};
export type CategoryPair={category:number;type:number;label:string};
export type Definition={id:number;name:string;is_required:boolean;dictionary_id?:number;is_collection?:boolean;attribute_complex_id?:number;type?:string};
export type Attribute={id:number;complex_id:number;values:{value?:string;dictionary_value_id?:number}[]};
export const field=(value='',source='',status:Field['status']=value?'auto_filled':'missing'):Field=>({value,source,status});
export const imageUrls=(text:string)=>[...new Set(text.split(/\s+/).filter(Boolean))];
export function initialDraft(p:Product & {editedImage?:string}){
 const dimensions:Record<string,Field>={};
 const names={depth:/^(?:包装)?长(?:度)?$/,width:/^(?:包装)?宽(?:度)?$/,height:/^(?:包装)?高(?:度)?$/,weight:/^(?:包装)?(?:毛重|重量)$/};
 const factors:Record<string,number>={mm:1,'毫米':1,cm:10,'厘米':10,m:1000,'米':1000,g:1,'克':1,kg:1000,'公斤':1000,'千克':1000,'斤':500};
 const raw:Record<string,string>[]=[...(p.measurements||[]),...(p.attributes||[]).map(a=>({...a,scope:/包装|毛重/.test(a.name||'')?'包装':'商品',source:'1688 属性'}))];
 for(const [id,pattern] of Object.entries(names)){
  const rows=raw.flatMap(row=>{
   const name=(row.name||'').replace(/[（(].*$/,'').trim();
   if(!pattern.test(name)||/整箱|外箱|净重/.test(`${row.scope||''}${row.name||''}`))return [];
   const parsed=/^\s*(\d+(?:\.\d+)?)\s*([a-z\u4e00-\u9fff]+)?\s*$/i.exec(row.value||'');
   const unit=(parsed?.[2]||row.unit||/[（(]([^）)]+)[）)]/.exec(row.name||'')?.[1]||'').trim().toLowerCase();
   if(!parsed||!(id==='weight'?['g','克','kg','公斤','千克','斤']:['mm','毫米','cm','厘米','m','米']).includes(unit))return [];
   const n=Math.ceil(Number(parsed[1])*factors[unit]);
   if(!Number.isSafeInteger(n)||n<=0)return [];
   const packaged=row.scope==='包装'||/包装|毛重/.test(name);
   return [{n,packaged,s:`${row.source||'1688 规格'} ${row.name} ${row.spec||''}：${parsed[1]} ${unit}`}];
  });
  const preferred=rows.some(r=>r.packaged)?rows.filter(r=>r.packaged):rows;
  const values=new Set(preferred.map(r=>r.n));
  dimensions[id]=values.size>1?field('',preferred.map(r=>r.s).join('；'),'conflict'):values.size===1?field(String(preferred[0].n),preferred[0].s,preferred[0].packaged?'auto_filled':'inferred'):field('','缺少单件包装规格');
 }
 const edited=p.editedImage?.startsWith('https://')?p.editedImage:'';
 return {fields:{offer_id:field(`1688-${p.offer_id}`,'1688 商品 ID'),name:field(p.title.replace(/^(?:跨境新品|厂家直销|批发)\s*/,'').replace(/\s+/g,' ').trim(),'1688 原始标题'),...dimensions} as Record<string,Field>,images:imageUrls([edited,p.image_url,...(p.detail_images||[])].filter(Boolean).map(x=>x!.replace(/^\/\//,'https://')).filter(x=>x.startsWith('https://')).join('\n')).slice(0,50).join('\n'),imageNote:p.editedImage&&!edited?'AI 改图还没有公网 HTTPS 地址，请上传后替换主图。':''};
}
export function candidates(rows:CategoryPair[],p:Product){
 const query=`${p.category_name||''} ${p.title} ${p.description||''} ${(p.attributes||[]).map(x=>x.value).join(' ')}`.slice(0,5000).toLowerCase();
 const words=new Set(query.match(/[a-zа-яё0-9]{3,}/gi)||[]);
 return rows.map(row=>{const matched=[...new Set(row.label.toLowerCase().split(/[^a-zа-яё0-9]+/i).filter(x=>words.has(x)))];return {...row,matched,score:Math.min(90,matched.length*20)}}).filter(x=>x.score>0).sort((a,b)=>b.score-a.score).slice(0,3);
}
export function assertAttributes(text:string,defs:Definition[]):Attribute[]{
 const rows=JSON.parse(text);if(!Array.isArray(rows))throw Error('类目属性须为 JSON 数组');
 const seen=new Set<number>();
 for(const row of rows){const d=defs.find(a=>a.id===row?.id);
  if(!d||seen.has(d.id)||row.complex_id!==(d.attribute_complex_id||0)||!Array.isArray(row.values)||!row.values.length||(!d.is_collection&&row.values.length>1))throw Error(`请核对属性 ${row?.id??''} 的编号、分组与取值数量`);
  if(row.values.some((v:{value?:string;dictionary_value_id?:number})=>!v||(d.dictionary_id?!(Number.isSafeInteger(v.dictionary_value_id)&&Number(v.dictionary_value_id)>0):!(typeof v.value==='string'&&v.value.trim()))))throw Error(`属性「${d.name}」缺少有效值`);
  seen.add(row.id);
 }
 const missing=defs.filter(d=>d.is_required&&!seen.has(d.id));if(missing.length)throw Error(`必填属性：${missing.map(x=>x.name).join('、')}`);
 return rows;
}

export function exactAttributes(product:Product, defs:Definition[]):Attribute[]{
 const norm=(s:string)=>s.normalize('NFKC').trim().toLowerCase();
 return defs.flatMap(d=>{
  if(d.dictionary_id||d.attribute_complex_id||d.type!=='String')return [];
  const values=[...new Set((product.attributes||[]).filter(a=>a.name&&norm(a.name)===norm(d.name)).map(a=>a.value?.trim()).filter(Boolean))];
  return values.length===1?[{id:d.id,complex_id:0,values:[{value:values[0]}]}]:[];
 });
}
