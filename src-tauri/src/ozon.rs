use serde_json::{json, Value};

#[tauri::command]
pub async fn ozon_catalog(client_id: String, api_key: String, action: String, reference: Option<String>, archived: Option<bool>) -> Result<Value, String> {
    let (path, body) = match action.as_str() {
        "list" => ("/v3/product/list", json!({"filter":{"visibility":if archived.unwrap_or(false) {"ARCHIVED"} else {"ALL"}, "offer_id":reference.into_iter().collect::<Vec<_>>()},"last_id":"","limit":50})),
        "archive" | "unarchive" => {
            let id = reference.and_then(|s| s.parse::<u64>().ok()).filter(|&v| v>0).ok_or("商品 ID 无效")?;
            (if action=="archive" {"/v1/product/archive"} else {"/v1/product/unarchive"}, json!({"product_id":[id]}))
        },
        _ => return Err("不支持的 Ozon 操作".into()),
    };
    let data = ozon_request(client_id, api_key, path, body).await?;
    if action=="list" {
        if !data["result"]["items"].is_array() { return Err("Ozon 未返回商品列表".into()); }
        let mut data=data;
        if let Some(items)=data["result"]["items"].as_array_mut() { for item in items { if let Some(id)=item["product_id"].as_u64() { item["product_id"]=json!(id.to_string()); } } }
        Ok(data)
    } else if data["result"] == true { Ok(data) } else { Err("Ozon 未确认操作成功，请在卖家后台核对商品状态".into()) }
}

async fn ozon_request(client_id:String, api_key:String, path:&str, body:Value)->Result<Value,String>{
    if client_id.is_empty() || !client_id.bytes().all(|c| c.is_ascii_digit()) || api_key.is_empty() { return Err("请输入有效的 Client ID 和 API Key".into()); }
    let client = reqwest::Client::builder().redirect(reqwest::redirect::Policy::none()).timeout(std::time::Duration::from_secs(20)).build().map_err(|_| "无法初始化 HTTPS 请求")?;
    let response = client.post(format!("https://api-seller.ozon.ru{path}")).header("Client-Id",client_id).header("Api-Key",api_key).json(&body).send().await.map_err(|_| "无法连接 Ozon Seller API，请检查网络和凭据格式")?;
    let status=response.status();
    if !status.is_success() { return Err(match status.as_u16() {401|403=>format!("Ozon HTTP {status}：请检查店铺凭据和 API 权限"), _=>format!("Ozon 请求未成功：HTTP {status}")}); }
    let data: Value = response.json().await.map_err(|_| "无法解析 Ozon 响应")?;
    Ok(data)
}

#[tauri::command]
pub async fn ozon_publish(client_id:String, api_key:String, action:String, payload:Value)->Result<Value,String>{
    match action.as_str(){
        "import"=>{
            let item=payload["items"].as_array().filter(|v|v.len()==1).map(|v|&v[0]).ok_or("一次只能发布一个选品")?;
            let offer=item["offer_id"].as_str().filter(|v|!v.trim().is_empty()).ok_or("商家货号不能为空")?;
            let data=ozon_request(client_id,api_key,"/v3/product/import",payload.clone()).await.map_err(|e|format!("货号 {offer}：{e}。若请求超时，请先在卖家后台核对再重试。"))?;
            let id=data["result"]["task_id"].as_u64().filter(|&n|n>0).ok_or("Ozon 未返回有效的导入任务编号")?;
            Ok(json!({"result":{"task_id":id.to_string()}}))
        },
        "status"=>{
            let id=payload["task_id"].as_str().and_then(|s|s.parse::<u64>().ok()).filter(|&n|n>0).ok_or("任务编号无效")?;
            ozon_request(client_id,api_key,"/v1/product/import/info",json!({"task_id":id})).await
        },
        _=>Err("不支持的发布操作".into())
    }
}
