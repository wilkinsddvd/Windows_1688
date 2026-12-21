#!/usr/bin/env python3
"""Read-only, unauthenticated Ozon deployment check; run with Python 3."""
import argparse
import json
from urllib.error import HTTPError, URLError
from urllib.request import urlopen


def get(base, path):
    try:
        with urlopen(base.rstrip('/') + path, timeout=8) as response:
            return response.status, response.read(4_000_000)
    except HTTPError as exc:
        return exc.code, b''


def check(base):
    try:
        schema_status, raw = get(base, '/openapi.json')
        paths = json.loads(raw).get('paths', {}) if schema_status == 200 else {}
        registered = 'get' in paths.get('/ozon/stores', {})
        status, _ = get(base, '/ozon/stores')
    except (URLError, TimeoutError, ValueError, AttributeError) as exc:
        print(f'{base}: 无法读取接口 ({type(exc).__name__})')
        return False
    print(f'{base}: OpenAPI={schema_status}, Ozon 路由={registered}, 店铺列表={status}')
    return registered and status == 401


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base', nargs='+', help='FastAPI 上游或公网 API 基址，可同时传入两个')
    results = [check(base) for base in parser.parse_args().base]
    raise SystemExit(0 if all(results) else 1)
