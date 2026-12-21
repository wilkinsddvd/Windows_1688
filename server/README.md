在云端 FastAPI 将本模块部署到 Python 模块路径，在现有 app.py 注册 `from register_image_edit import register_image_edit` 和 `register_image_edit(app, authorize)`。运行环境需要 httpx，并用服务端环境变量配置轮换后的 BINBOX_API_KEY。网关应允许约 11 MB JSON 请求体，改图路由的读取超时应至少 190 秒。客户端不会索取或保存 Binbox 密钥。

Ozon 自动填写发布前，先对现有数据库重新执行 `ozon_stores.sql`（两张新增表使用 CREATE TABLE IF NOT EXISTS），再更新 `ozon_cloud.py` 并重启 API。桌面端在「Ozon 店铺」配置发布币种和默认 VAT，在「选品库」打开商品的发布区生成草稿。售价人工填写。图片预检在桌面端运行，要求图床允许跨域读取；本地 AI 图片或 WebP 需要先转换并上传至可公开访问的 JPG/PNG 图床。类目、属性和字典接口需使用授权店铺实测。草稿只按账号、店铺和货源商品保存；恢复后须重新校验。
