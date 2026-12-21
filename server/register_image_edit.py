import base64
import binascii
from threading import Lock
from pathlib import Path

import httpx
from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field

_LIMIT = 8 * 1024 * 1024
_LOCK = Lock()


def _mime(data):
    if data.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'image/webp'
    raise ValueError('图片格式无效')


class EditInput(BaseModel):
    image: str = Field(max_length=4 * ((_LIMIT + 2) // 3))
    prompt: str = Field(min_length=1, max_length=2000)


def register_image_edit(app, authorize):
    import os

    @app.post('/image-edits', dependencies=[Depends(authorize)])
    def edit_image(body: EditInput):
        key = os.getenv('BINBOX_API_KEY', '').strip()
        if not key:
            try:
                key = Path('/srv/sourcing/.binbox-api-key').read_text(encoding='ascii').strip()
            except (OSError, UnicodeError):
                key = ''
        if not key:
            raise HTTPException(503, '云端未配置 Binbox 密钥')
        try:
            image = base64.b64decode(body.image, validate=True)
            mime = _mime(image)
            if len(image) > _LIMIT or not body.prompt.strip():
                raise ValueError()
        except (ValueError, binascii.Error):
            raise HTTPException(422, '请选择 8 MB 以内的 JPG、PNG 或 WebP 并填写改图要求')
        if not _LOCK.acquire(blocking=False):
            raise HTTPException(429, '已有改图请求正在处理，请稍后重试')
        try:
            response = httpx.post('https://api.binbox.vip/v1/images/edits',
                headers={'Authorization': f'Bearer {key}'},
                data={'model': 'gpt-image-2.5-flare', 'prompt': body.prompt.strip(), 'n': '1'},
                files={'image': ('original.' + mime.split('/')[-1], image, mime)},
                timeout=httpx.Timeout(180, connect=10), follow_redirects=False, trust_env=False)
            if not response.is_success:
                raise HTTPException(502, f'改图服务返回 HTTP {response.status_code}')
            encoded = response.json()['data'][0]['b64_json']
            if len(encoded) > 4 * ((_LIMIT + 2) // 3):
                raise ValueError()
            output = base64.b64decode(encoded, validate=True)
            if len(output) > _LIMIT:
                raise ValueError()
            return {'code': 0, 'msg': '改图完成', 'data': {'image': encoded, 'mime': _mime(output)}}
        except httpx.TimeoutException:
            raise HTTPException(504, '改图超时，请稍后重试')
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
            raise HTTPException(502, '改图服务未返回可用图片')
        finally:
            _LOCK.release()
