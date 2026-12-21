import json
import os
import re
from datetime import date
from urllib.parse import urlsplit

import httpx
from cryptography.fernet import Fernet, InvalidToken
from fastapi import Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field


class StoreInput(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True, str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100)
    expiresOn: date | None = None




def validate_item(item):
    for field in ('description_category_id','type_id','width','height','depth','weight'):
        if type(item.get(field)) is not int or item[field]<=0:
            raise HTTPException(400,f'{field} 必须为正整数')
    for field in ('name','currency_code','vat','price'):
        if not isinstance(item.get(field),str) or not item[field].strip():
            raise HTTPException(400,f'请填写 {field}')
    if not re.fullmatch(r'\d{1,12}(?:\.\d{1,2})?',item['price']) or float(item['price'])<=0:
        raise HTTPException(400,'销售价须为正数，最多两位小数')
    if item.get('dimension_unit')!='mm' or item.get('weight_unit')!='g':
        raise HTTPException(400,'包装单位须为毫米和克')
    if not isinstance(item.get('attributes'),list) or not all(isinstance(a,dict) for a in item['attributes']):
        raise HTTPException(400,'类目属性须为对象数组')
    images=item.get('images')
    if not isinstance(images,list) or not 1<=len(images)<=50:
        raise HTTPException(400,'请填写 1–50 张公网 HTTPS 图片')
    for url in images:
        try:
            image=urlsplit(url) if isinstance(url,str) else None
            if not image or image.scheme!='https' or not image.hostname or image.username or image.password:
                raise ValueError()
        except ValueError:
            raise HTTPException(400,'图片须使用公网 HTTPS 链接')

def register_ozon(app, db, identity):
    # Decode credentials inside the route so FastAPI never echoes invalid secret input.
    def key(body):
        value = body.pop('apiKey', None)
        if not isinstance(value, str) or not value or len(value) > 512 or not value.isascii() or not all(33 <= ord(c) <= 126 for c in value):
            raise HTTPException(400, '请输入有效的 Ozon API Key')
        return value

    def cipher():
        try:
            return Fernet(os.environ['OZON_STORE_ENCRYPTION_KEY'].encode())
        except (ValueError, KeyError):
            raise HTTPException(503, '云端店铺凭据存储尚未配置')

    def reply(data):
        return {'code': 0, 'msg': '', 'data': data}

    def client_id(value):
        if not value.isascii() or not value.isdecimal() or not 1 <= len(value) <= 24:
            raise HTTPException(400, 'Client ID 无效')
        return value

    def call(cid, secret, path, payload, envelope=False):
        try:
            r = httpx.post('https://api-seller.ozon.ru'+path, headers={'Client-Id':cid,'Api-Key':secret}, json=payload, timeout=20, follow_redirects=False)
            if r.status_code in (401, 403):
                raise HTTPException(422, 'Ozon 拒绝授权，请检查密钥和权限')
            if r.status_code == 429:
                raise HTTPException(429, 'Ozon 请求过于频繁，请稍后再查询')
            if r.status_code in (400, 422):
                raise HTTPException(422, 'Ozon 拒绝请求，请核对商品字段或店铺权限')
            r.raise_for_status()
            data = r.json()
            if not isinstance(data, dict) or 'result' not in data:
                raise ValueError()
            return data if envelope else data['result']
        except httpx.TimeoutException:
            raise HTTPException(504, 'Ozon 响应超时；如已提交商品，请先核对任务或货号')
        except (httpx.HTTPError, ValueError):
            raise HTTPException(502, 'Ozon 请求未成功；如提交过商品，请先核对卖家后台再重试')

    def catalog(cid, secret, archived=False, reference=None):
        result = call(cid,secret,'/v3/product/list',{'filter':{'visibility':'ARCHIVED' if archived else 'ALL','offer_id':[reference] if reference else []},'last_id':'','limit':50})
        if not isinstance(result, dict) or not isinstance(result.get('items'), list):
            raise HTTPException(502, 'Ozon 未返回商品列表')
        for item in result['items']:
            item['product_id'] = str(item['product_id'])
        return result

    def store(owner,cid):
        with db() as c:
            c.execute('SELECT secret, expires_on FROM ozon_stores WHERE owner=%s AND client_id=%s',(owner,cid))
            row=c.fetchone()
        if not row:
            raise HTTPException(404, '店铺不存在')
        try:
            return cipher().decrypt(row['secret']).decode(), row['expires_on']
        except InvalidToken:
            raise HTTPException(503, '云端无法读取此店铺凭据')

    @app.get('/ozon/stores')
    def stores(owner=Depends(identity)):
        with db() as c:
            c.execute('SELECT s.client_id AS clientId,s.name,s.expires_on AS expiresOn,s.checked_at AS checkedAt,s.api_status AS apiStatus,p.currency,p.vat,p.updated_at AS preferencesUpdatedAt FROM ozon_stores s LEFT JOIN ozon_publish_preferences p ON p.owner=s.owner AND p.client_id=s.client_id WHERE s.owner=%s ORDER BY s.name,s.client_id',(owner,))
            return reply(c.fetchall())

    @app.put('/ozon/stores/{cid}')
    def save(cid:str, body:dict, owner=Depends(identity)):
        cid=client_id(cid)
        secret=key(body) if 'apiKey' in body else None
        try:
            meta=StoreInput.model_validate(body)
        except ValueError:
            raise HTTPException(400, '请检查店铺名称和到期日期')
        if secret is not None:
            encrypted=cipher().encrypt(secret.encode())
            catalog(cid,secret)
            with db() as c:
                c.execute("INSERT INTO ozon_stores(owner,client_id,name,expires_on,secret,checked_at,api_status) VALUES(%s,%s,%s,%s,%s,UTC_TIMESTAMP(),'ok') ON DUPLICATE KEY UPDATE name=VALUES(name),expires_on=VALUES(expires_on),secret=VALUES(secret),checked_at=VALUES(checked_at),api_status='ok'",(owner,cid,meta.name,meta.expiresOn,encrypted))
        else:
            store(owner,cid)
            with db() as c:
                c.execute('UPDATE ozon_stores SET name=%s,expires_on=%s WHERE owner=%s AND client_id=%s',(meta.name,meta.expiresOn,owner,cid))
        return reply(None)

    @app.delete('/ozon/stores/{cid}')
    def remove(cid:str, owner=Depends(identity)):
        with db() as c:
            c.execute('DELETE FROM ozon_stores WHERE owner=%s AND client_id=%s',(owner,client_id(cid)))
        return reply(None)

    @app.post('/ozon/stores/{cid}/{action}')
    def operate(cid:str, action:str, body:dict, owner=Depends(identity)):
        cid=client_id(cid)
        secret, expiry=store(owner,cid)
        if action=='test':
            try:
                catalog(cid,secret)
            except HTTPException as e:
                if e.status_code==422:
                    with db() as c:
                        c.execute("UPDATE ozon_stores SET api_status='invalid',checked_at=UTC_TIMESTAMP() WHERE owner=%s AND client_id=%s",(owner,cid))
                raise
            with db() as c:
                c.execute("UPDATE ozon_stores SET api_status='ok',checked_at=UTC_TIMESTAMP() WHERE owner=%s AND client_id=%s",(owner,cid))
            return reply(None)
        if action == 'preferences':
            currency, vat = body.get('currency'), body.get('vat')
            if currency not in ('RUB','BYN','KZT','EUR','USD','CNY') or vat not in ('0','0.05','0.07','0.1','0.2','0.22'):
                raise HTTPException(400, '请确认店铺币种和默认 VAT')
            with db() as c:
                c.execute('INSERT INTO ozon_publish_preferences(owner,client_id,currency,vat,updated_at) VALUES(%s,%s,%s,%s,UTC_TIMESTAMP()) ON DUPLICATE KEY UPDATE currency=VALUES(currency),vat=VALUES(vat),updated_at=VALUES(updated_at)',(owner,cid,currency,vat))
            return reply(None)
        if action in ('draft-load','draft-save'):
            source = body.get('source')
            if not isinstance(source,str) or not re.fullmatch(r'[0-9]{1,32}',source):
                raise HTTPException(400,'1688 商品编号无效')
            with db() as c:
                if action=='draft-load':
                    c.execute('SELECT payload FROM ozon_product_drafts WHERE owner=%s AND client_id=%s AND source=%s',(owner,cid,source))
                    row=c.fetchone()
                    return reply(json.loads(row['payload']) if row else None)
                payload=body.get('draft')
                data=json.dumps(payload,ensure_ascii=False)
                if not isinstance(payload,dict) or len(data.encode())>128000:
                    raise HTTPException(400,'草稿格式无效或超过大小限制')
                c.execute('INSERT INTO ozon_product_drafts(owner,client_id,source,payload,updated_at) VALUES(%s,%s,%s,%s,UTC_TIMESTAMP()) ON DUPLICATE KEY UPDATE payload=VALUES(payload),updated_at=VALUES(updated_at)',(owner,cid,source,data))
            return reply(None)
        if expiry and expiry < date.today() and action in ('category-tree','category-attributes','attribute-values','import'):
            raise HTTPException(422,'店铺授权已过期')
        if action == 'category-tree':
            tree=call(cid,secret,'/v1/description-category/tree',{'language':'RU'})
            if not isinstance(tree,list):
                raise HTTPException(502,'Ozon 类目数据无效')
            pairs=[]
            def walk(nodes, category=0, prefix=''):
                for node in nodes:
                    if node.get('disabled'):
                        continue
                    cat=node.get('description_category_id') or category
                    label=' / '.join(filter(None,(prefix,node.get('category_name') or node.get('type_name'))))
                    if cat and node.get('type_id'):
                        pairs.append({'category':cat,'type':node['type_id'],'label':label})
                    walk(node.get('children') or [],cat,label)
            walk(tree)
            return reply(pairs)
        if action in ('category-attributes','attribute-values'):
            keys=['description_category_id','type_id']+(['attribute_id'] if action=='attribute-values' else [])
            if any(type(body.get(k)) is not int or body[k]<=0 for k in keys):
                raise HTTPException(400,'类目、类型或属性编号无效')
            payload={k:body[k] for k in keys}
            payload['language']='RU'
            if action=='attribute-values':
                cursor=body.get('last_value_id',0)
                if type(cursor) is not int or cursor<0:
                    raise HTTPException(400,'字典游标无效')
                payload.update(limit=50,last_value_id=cursor)
            path='/v1/description-category/attribute'+('/values' if action=='attribute-values' else '')
            return reply(call(cid,secret,path,payload,envelope=action=='attribute-values'))
        if action == 'import-task':
            offer = body.get('offer_id')
            if not isinstance(offer, str) or not 1 <= len(offer) <= 50:
                raise HTTPException(400, '商家货号无效')
            with db() as c:
                c.execute('SELECT offer_id,task_id,state,updated_at FROM ozon_import_tasks WHERE owner=%s AND client_id=%s AND offer_id=%s',(owner,cid,offer))
                return reply(c.fetchone())
        if action=='list':
            ref=body.get('reference')
            if ref is not None and (not isinstance(ref,str) or len(ref)>50):
                raise HTTPException(400,'商家货号无效')
            return reply(catalog(cid,secret,body.get('archived') is True,ref))
        if action in ('archive','unarchive','status'):
            try:
                value=body['task_id' if action=='status' else 'product_id']
                if not isinstance(value,str) or not value.isascii() or not value.isdecimal() or not 0<int(value)<2**63:
                    raise ValueError()
                number=int(value)
            except (KeyError,ValueError):
                raise HTTPException(400,'编号无效')
            if action=='status':
                with db() as c:
                    c.execute('SELECT offer_id FROM ozon_import_tasks WHERE owner=%s AND client_id=%s AND task_id=%s',(owner,cid,value))
                    tracked=c.fetchone()
                if not tracked:
                    raise HTTPException(404,'未找到此店铺的导入任务')
                result=call(cid,secret,'/v1/product/import/info',{'task_id':number})
                rows=result.get('items') if isinstance(result,dict) else None
                if not isinstance(rows,list):
                    raise HTTPException(502,'Ozon 未返回导入结果')
                state=next((r.get('status') for r in rows if isinstance(r,dict) and r.get('offer_id')==tracked['offer_id']),None)
                if state in ('imported','failed','skipped'):
                    with db() as c:
                        c.execute('UPDATE ozon_import_tasks SET state=%s,updated_at=UTC_TIMESTAMP() WHERE owner=%s AND client_id=%s AND task_id=%s',(state,owner,cid,value))
                return reply(result)
            if call(cid,secret,'/v1/product/'+action,{'product_id':[number]}) is not True:
                raise HTTPException(502,'Ozon 未确认操作成功')
            return reply(None)
        if action=='import':
            items=body.get('items')
            if not isinstance(items,list) or len(items)!=1 or not isinstance(items[0],dict):
                raise HTTPException(400,'一次只能导入一件商品')
            item=items[0]
            offer=item.get('offer_id')
            if not isinstance(offer,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,50}',offer.strip()):
                raise HTTPException(400,'商家货号无效')
            offer=item['offer_id']=offer.strip()
            validate_item(item)
            with db() as c:
                c.execute('SELECT currency FROM ozon_publish_preferences WHERE owner=%s AND client_id=%s',(owner,cid))
                preferred=c.fetchone()
            if not preferred or item['currency_code'] != preferred['currency'] or item['vat'] not in ('0','0.05','0.07','0.1','0.2','0.22'):
                raise HTTPException(400,'请配置店铺币种并确认 VAT')
            # Claim the offer in a committed transaction before calling the external API.
            with db() as c:
                c.execute("INSERT IGNORE INTO ozon_import_tasks(owner,client_id,offer_id,state,updated_at) VALUES(%s,%s,%s,'submitting',UTC_TIMESTAMP())",(owner,cid,offer))
                claimed=c.rowcount==1
                if not claimed:
                    c.execute("UPDATE ozon_import_tasks SET state='submitting',task_id=NULL,updated_at=UTC_TIMESTAMP() WHERE owner=%s AND client_id=%s AND offer_id=%s AND state IN ('failed','rejected')",(owner,cid,offer))
                    claimed=c.rowcount==1
            if not claimed:
                raise HTTPException(409,'此货号已有提交记录，请先查询任务或核对卖家后台')
            try:
                result=call(cid,secret,'/v3/product/import',{'items':items})
                if not isinstance(result,dict) or type(result.get('task_id')) is not int or result['task_id']<=0:
                    raise HTTPException(502,'Ozon 未返回任务编号，请先在卖家后台核对')
            except HTTPException as e:
                with db() as c:
                    c.execute('UPDATE ozon_import_tasks SET state=%s,updated_at=UTC_TIMESTAMP() WHERE owner=%s AND client_id=%s AND offer_id=%s',('rejected' if e.status_code in (422,429) else 'unknown',owner,cid,offer))
                raise
            task=str(result['task_id'])
            with db() as c:
                c.execute("UPDATE ozon_import_tasks SET task_id=%s,state='pending',updated_at=UTC_TIMESTAMP() WHERE owner=%s AND client_id=%s AND offer_id=%s",(task,owner,cid,offer))
            return reply({'task_id':task})
        raise HTTPException(404,'不支持的店铺操作')
