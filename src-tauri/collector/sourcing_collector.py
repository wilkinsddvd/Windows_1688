#!/usr/bin/env python3
"""JSON-lines Selenium worker controlled by the macOS desktop app."""
from __future__ import annotations

import json
import os
import queue
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
import platform
from pathlib import Path
from urllib.parse import quote, urlparse
from urllib.request import urlopen

from selenium import webdriver
from selenium.common.exceptions import WebDriverException
from selenium.webdriver.edge.options import Options
from selenium.webdriver.edge.service import Service
from selenium.webdriver.common.selenium_manager import SeleniumManager

IS_WINDOWS = os.name == "nt"
# Frozen Windows subprocesses may inherit the console code page (often cp1252).
# The desktop launcher consumes JSON-lines as UTF-8, so force a Unicode-safe stream.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")

if hasattr(sys.stdin, "reconfigure"):
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")

APP_DATA = (
    Path(os.getenv("LOCALAPPDATA", str(Path.home() / "AppData/Local"))) / "1688Cloud"
    if IS_WINDOWS else Path.home() / "Library/Application Support/1688Cloud"
)
PROFILE_DIR = APP_DATA / "EdgeProfile"
PORT_FILE = APP_DATA / "collector-port.txt"
QUEUE_DIR = APP_DATA / "upload-queue"
CHECKPOINT_FILE = APP_DATA / "collection-checkpoint.json"
EDGE_CANDIDATES = [
    os.getenv("EDGE_BINARY", ""),
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]
def resolve_edge_binary() -> str:
    candidates = [p for p in EDGE_CANDIDATES if p and Path(p).exists()]
    if candidates:
        return candidates[0]
    if IS_WINDOWS:
        raise RuntimeError("未检测到 Microsoft Edge。请安装 Edge，或设置 EDGE_BINARY 指向 msedge.exe。")
    return ""

EDGE = resolve_edge_binary()
SEARCH_URL = "https://s.1688.com/selloffer/offer_search.htm"
LOGIN_URL = "https://login.1688.com/member/signin.htm"
API_HOST = os.getenv("SOURCING_API_HOST", "xuanpin.wasapi.cn")
OFFER_RE = re.compile(r"^https?://detail\.1688\.com/offer/([1-9]\d{4,19})\.html(?:[?#]|$)")
IMAGE_VARIANT_RE = re.compile(
    r"_(?:\d+x\d+(?:q\d+)?|q\d+|sum)(?:\.(?:jpe?g|png|webp))?(?:_\.webp)?$",
    re.IGNORECASE,
)

EXTRACT_JS = r"""
const clean = value => (value || '').replace(/\s+/g, ' ').trim();
const visible = el => el && el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden';
const cards = [], seen = new Set();
for (const anchor of document.querySelectorAll('a[href*="/offer/"]')) {
  if (!visible(anchor)) continue;
  const match = anchor.href.match(/^https?:\/\/detail\.1688\.com\/offer\/([1-9]\d{4,19})\.html(?:[?#]|$)/);
  if (!match || seen.has(match[1])) continue;
  let card = anchor;
  for (let i = 0; i < 6 && card.parentElement && card.parentElement !== document.body; i++) {
    const parent = card.parentElement;
    if ((parent.innerText || '').length > 1800 ||
        [...parent.querySelectorAll('a[href*="/offer/"]')].some(a => a.pathname !== anchor.pathname)) break;
    card = parent;
    if (card.querySelector('img') && /[¥￥]/.test(card.innerText || '')) break;
  }
  const imageChoices = [...card.querySelectorAll('img')].map(el => {
    const value = [el.getAttribute('data-src'), el.currentSrc, el.src].find(Boolean) || '';
    let url = '';
    try {
      const candidate = new URL(value || '', window.location.href);
      if (candidate.protocol === 'https:' && /(?:^|\.)alicdn\.com$/.test(candidate.hostname) &&
          !/\.svg(?:$|[?#])/i.test(candidate.pathname)) url = candidate.href;
    } catch {}
    const rendered = el.getClientRects().length ? Math.max(el.clientWidth, 1) * Math.max(el.clientHeight, 1) : 0;
    return {el, url, area: rendered || Math.max(el.naturalWidth, 0) * Math.max(el.naturalHeight, 0)};
  }).filter(choice => choice.url).sort((a, b) => b.area - a.area);
  if (!imageChoices.length || imageChoices[0].area < 8000) continue;
  const image = imageChoices[0]?.el;
  const titleNode = card.querySelector('[class*="title" i], [class*="subject" i], h2, h3');
  const lines = (card.innerText || anchor.innerText || '').split(/\n+/).map(clean).filter(Boolean);
  const title = clean(titleNode?.innerText || anchor.title ||
    lines.find(line => line.length >= 2 && !/^[¥￥]/.test(line)) || anchor.innerText || image?.alt || '').slice(0, 500);
  const text = clean(card.innerText).slice(0, 1500);
  if (title.length < 2) continue;
  const imageUrl = imageChoices[0]?.url || '';
  const price = (text.match(/[¥￥]\s*\d[\d,]*(?:\s*\.\s*\d+)?(?:\s*[-~～至–—－]\s*[¥￥]?\s*\d[\d,]*(?:\s*\.\s*\d+)?)?\s*起?/) || [''])[0].trim().slice(0, 200);
  const moq = (text.match(/(?:起批量|起订量)\s*[:：]?\s*\d+\s*[件个套条包只双张米]?/) || [''])[0].trim().slice(0, 80);
  const sourceNodes = [...card.querySelectorAll(
    '[class*="company" i],[class*="shop-name" i],[class*="shopName" i],[class*="supplier" i],[class*="seller" i],[class*="location" i],[class*="province" i]'
  )].filter(visible).map(el => clean(el.innerText)).filter(value => value.length >= 2 && value.length <= 120);
  const company = lines.find(line => /(?:有限公司|有限责任公司|工厂|厂|商行|经营部|工作室)$/.test(line) && line.length <= 100);
  const location = (text.match(/(?:发货地|所在地|产地)\s*[:：]?\s*([\u4e00-\u9fff]{2,20}(?:[\s·-][\u4e00-\u9fff]{2,12})?)/) || [])[1];
  const source = [...new Set(['1688', ...sourceNodes, company, location].filter(Boolean)
    .map(value => clean(value).slice(0, 120)))].join(' · ').slice(0, 500);
  seen.add(match[1]);
  cards.push({offer_id: match[1], title, price, image_url: imageUrl.slice(0, 2000), moq, source,
    offer_url: `https://detail.1688.com/offer/${match[1]}.html`});
  if (cards.length >= 200) break;
}
return cards;
"""

DETAIL_JS = r"""
const clean = value => (value || '').replace(/\s+/g, ' ').trim();
const visible = el => el && el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden';
const text = el => clean(el?.innerText || el?.textContent || '');
const body = (document.body?.innerText || '').slice(0, 50000);
const pageText = body.slice(0, 4000);
const match = location.href.match(/^https?:\/\/detail\.1688\.com\/offer\/([1-9]\d{4,19})\.html(?:[?#]|$)/);
const password = [...document.querySelectorAll('input[type="password"]')].find(visible);
if (/安全验证|访问受限|人机验证|验证码/.test(document.title || '') || /请拖动滑块|请完成安全验证|请进行验证|访问受限/.test(pageText)) {
  return {state: 'verification_required'};
}
if (!match && (/login\.|passport\.|signin\./.test(location.hostname) || password || /账号密码登录|扫码登录|请登录后/.test(pageText))) {
  return {state: 'login_required'};
}
if (!match) return {state: 'unexpected', url: location.href};

const titleNode = document.querySelector(
  '[class*="title-content" i],[class*="od-title-component" i],[class*="product-title" i],[class*="offer-title" i]'
);
const title = clean(titleNode?.innerText ||
  document.querySelector('meta[property="og:title"]')?.content ||
  (document.title || '').replace(/\s*[-_|]\s*阿里巴巴.*$/, '')).slice(0, 500);
if (title.length < 2) return {state: 'empty'};

const attributes = [], attrSeen = new Set();
const attributeRoot = document.querySelector(
  '.module-od-product-attributes,.attr-descriptions,[class*="product-attributes" i],[class*="offer-attributes" i]'
);
const attributeScope = attributeRoot || document;
const addAttribute = (name, value) => {
  const cleanName = clean(name).slice(0, 80), cleanValue = clean(value).slice(0, 500);
  const key = cleanName + '\u0000' + cleanValue;
  if (cleanName && cleanValue && !attrSeen.has(key) && attributes.length < 500) {
    attrSeen.add(key);
    attributes.push({name: cleanName, value: cleanValue, source: '商品属性'});
  }
};
const structuredAttributeCells = attributeRoot ? [...attributeRoot.querySelectorAll(
  '.ant-descriptions-item-label,.ant-descriptions-item-content'
)] : [];
for (let i = 0; i + 1 < structuredAttributeCells.length; i += 2) {
  addAttribute(text(structuredAttributeCells[i]), text(structuredAttributeCells[i + 1]));
}
if (attributeRoot) {
  for (const row of attributeRoot.querySelectorAll('tr,[class*="attribute-item" i],[class*="property-item" i],[class*="prop-item" i]')) {
    const cells = [...row.children].map(text);
    if (cells.length % 2) continue;
    for (let i = 0; i + 1 < cells.length; i += 2) addAttribute(cells[i], cells[i + 1]);
  }
}

const measurementPattern = /^(?:毛重|净重|重量|产品重量|单件重量|商品重量|长|长度|宽|宽度|高|高度|长宽高|尺寸|产品尺寸|包装尺寸|外箱尺寸|体积|产品体积|包装体积|容量)$/;
const normalizeMeasurementName = name => {
  const value = clean(name).toLowerCase().replace(/\s+/g, '');
  if (/毛重/.test(value)) return '毛重';
  if (/净重/.test(value)) return '净重';
  if (/重量/.test(value)) return '重量';
  if (/体积/.test(value)) return '体积';
  if (/长宽高/.test(value)) return '长宽高';
  if (/尺寸/.test(value)) return '尺寸';
  if (/^长/.test(value)) return '长';
  if (/^宽/.test(value)) return '宽';
  if (/^高/.test(value)) return '高';
  if (/容量/.test(value)) return '容量';
  return clean(name);
};
const parseMeasurementHeader = raw => {
  let name = clean(raw), unit = '';
  const unitMatch = name.match(/[（(\[]\s*([^）)\]]+?)\s*[）)\]]/);
  if (unitMatch) {
    unit = clean(unitMatch[1]).slice(0, 20);
    name = clean(name.replace(unitMatch[0], ''));
  }
  return {raw_name: name, name: normalizeMeasurementName(name), unit};
};
const isMeasurementName = raw => measurementPattern.test(normalizeMeasurementName(raw));
const splitValueUnit = (value, headerUnit) => {
  let cleaned = clean(value), unit = clean(headerUnit);
  if (!unit) {
    const match = cleaned.match(/^(.+?)\s*(m³|m3|cm³|cm3|mm³|mm3|kg|mg|ml|cm|mm|km|m|l|g|克|千克|公斤|斤|厘米|毫米|米|升|毫升|立方米|立方厘米)$/i);
    if (match) { cleaned = clean(match[1]); unit = match[2]; }
  } else if (cleaned.toLowerCase().endsWith(unit.toLowerCase())) {
    cleaned = clean(cleaned.slice(0, -unit.length));
  }
  return {value: cleaned.slice(0, 200), unit: unit.slice(0, 20)};
};
const measurements = [], measurementSeen = new Set();
const addMeasurement = (rawName, rawValue, headerUnit, details = {}) => {
  if (measurements.length >= 500 || !clean(rawValue)) return;
  const parsed = splitValueUnit(rawValue, headerUnit);
  const raw = clean(rawName);
  const name = normalizeMeasurementName(raw);
  const scope = details.scope || (/外箱|整箱/.test(raw) ? '整箱' : /包装/.test(raw) ? '包装' : '商品');
  const value = (details.value || parsed.value).slice(0, 200);
  const unit = (details.unit || parsed.unit).slice(0, 20);
  const spec = clean(details.spec || '').slice(0, 300);
  const source = details.source || '商品属性';
  const key = [name, value, unit, spec, scope, source].join('\u0000');
  if (name && value && !measurementSeen.has(key)) {
    measurementSeen.add(key);
    measurements.push({name, value, unit, spec, scope, source});
  }
};
const addMeasurementFields = (rawName, rawValue, headerUnit, details = {}) => {
  const normalized = normalizeMeasurementName(rawName);
  if (!isMeasurementName(rawName)) return;
  if (normalized === '长宽高' || normalized === '尺寸') {
    const parsed = splitValueUnit(rawValue, headerUnit);
    const parts = parsed.value.split(/\s*[*×xX]\s*/).filter(Boolean);
    if (parts.length === 3) {
      ['长', '宽', '高'].forEach((name, index) => {
        const part = splitValueUnit(parts[index], parsed.unit);
        addMeasurement(name, part.value, part.unit, details);
      });
      return;
    }
  }
  addMeasurement(rawName, rawValue, headerUnit, details);
};
for (const attribute of attributes) {
  if (isMeasurementName(attribute.name)) addMeasurementFields(attribute.name, attribute.value, '', {source: '商品属性'});
}

const packRoots = [...document.querySelectorAll('.module-od-product-pack-info,.offer-pack-info-list')];
for (const root of packRoots) {
  for (const table of root.querySelectorAll('table')) {
    const headerCells = [...table.querySelectorAll('thead th')].map(text);
    if (headerCells.length < 2) continue;
    const headers = headerCells.map(parseMeasurementHeader);
    if (!headers.some(header => isMeasurementName(header.raw_name))) continue;
    const rows = [...table.querySelectorAll('tbody tr')];
    for (const row of rows) {
      const cells = [...row.children].map(text);
      const specParts = [];
      headers.forEach((header, index) => {
        if (cells[index] && !isMeasurementName(header.raw_name)) {
          specParts.push(cells[index].slice(0, 140));
        }
      });
      const spec = specParts.join(' / ');
      headers.forEach((header, index) => {
        if (cells[index] && isMeasurementName(header.raw_name)) {
          addMeasurementFields(header.raw_name, cells[index], header.unit, {
            spec, scope: spec ? '规格' : '商品', source: '规格参数表',
          });
        }
      });
    }
  }
}

const skus = [], skuSeen = new Set();
const skuRoot = document.querySelector('.module-od-sku-selection');
for (const group of skuRoot ? [...skuRoot.querySelectorAll('.feature-item')] : []) {
  const groupName = text(group.querySelector('.feature-item-label')) || text(group.querySelector('h3'));
  for (const item of group.querySelectorAll('.expand-view-item')) {
    const labelNode = item.querySelector('.item-label');
    const name = clean(labelNode?.getAttribute?.('title') || text(labelNode)).slice(0, 300);
    if (!name) continue;
    const values = [...item.querySelectorAll('.item-price-stock')].map(text).filter(Boolean);
    const price = values.find(value => /[¥￥]/.test(value)) || '';
    const stock = values.find(value => /库存|已售罄|无货/.test(value)) || '';
    const key = groupName + '\u0000' + name;
    if (!skuSeen.has(key) && skus.length < 1000) {
      skuSeen.add(key);
      skus.push({group: groupName.slice(0, 80), name, price: price.slice(0, 80),
        stock: stock.slice(0, 120), source: 'SKU选择区'});
    }
  }
}

const priceNode = document.querySelector(
  '[class*="price-text" i],[class*="price-now" i],[class*="price-value" i],[class*="current-price" i]'
);
const priceText = text(priceNode) || pageText;
const priceMatch = priceText.match(/[¥￥]\s*\d[\d,]*(?:\s*\.\s*\d+)?(?:\s*[-~～至–—－]\s*[¥￥]?\s*\d[\d,]*(?:\s*\.\s*\d+)?)?\s*起?/);
const price = clean(priceMatch?.[0] || '').slice(0, 200);
const normalizeImage = value => {
  try {
    const url = new URL(value || '', location.href);
    return url.protocol === 'https:' && /(?:^|\.)alicdn\.com$/.test(url.hostname) &&
      !/\.svg(?:$|[?#])/i.test(url.pathname) ? url.href : '';
  } catch { return ''; }
};
const imageValue = image => [
  image?.currentSrc, image?.getAttribute?.('data-src'), image?.getAttribute?.('data-lazy-src'),
  image?.getAttribute?.('data-original'), image?.getAttribute?.('data-url'),
  image?.getAttribute?.('data-ks-lazyload'), image?.src
].map(value => normalizeImage(value)).find(Boolean) || '';
const srcsetValues = image => {
  const raw = image?.getAttribute?.('srcset') || image?.getAttribute?.('data-srcset') || '';
  return raw.split(',').map(part => part.trim().split(/\s+/)[0]).map(normalizeImage).filter(Boolean);
};
const galleryRoot = document.querySelector('.od-gallery-list');
const galleryNodes = galleryRoot ? [...galleryRoot.querySelectorAll('img')] : [];
const galleryValues = galleryNodes.flatMap(image => [imageValue(image), ...srcsetValues(image)]).filter(Boolean);
const galleryImage = galleryNodes.map(image => {
  const area = Math.max(image.clientWidth, 1) * Math.max(image.clientHeight, 1);
  return {value: imageValue(image) || srcsetValues(image)[0], area};
}).filter(item => item.value).sort((a, b) => b.area - a.area)[0]?.value;
const globalImageCandidates = [...document.images].filter(visible).map(image => {
  const area = Math.max(image.clientWidth, 1) * Math.max(image.clientHeight, 1);
  return {value: imageValue(image), area};
}).filter(item => item.value).sort((a, b) => b.area - a.area).map(item => item.value).concat([
  document.querySelector('meta[property="og:image"]')?.content,
]);
const image_url = galleryImage || globalImageCandidates.map(normalizeImage).find(Boolean) || '';

const sourceParts = [];
const companyNode = [...document.querySelectorAll(
  '.shop-company-name,.offer-company .company-name,.company-name,[class*="supplier-name" i],[class*="seller-name" i]'
)].find(visible);
if (companyNode) {
  const value = clean(companyNode.innerText).slice(0, 160);
  if (value.length >= 2) sourceParts.push(value);
}
const locationNode = [...document.querySelectorAll(
  '.location,[class*="delivery-place" i],[class*="shipping-address" i]'
)].find(node => visible(node) && clean(node.innerText).length >= 2);
if (locationNode) sourceParts.push(clean(locationNode.innerText).slice(0, 80));
const uniqueSource = [...new Set(sourceParts)];
const source = ['1688', ...uniqueSource].join(' · ').slice(0, 500);

const descriptionSelector = '.module-od-product-description,#desc-lazyload-container,[class*="product-description" i],[class*="offer-description" i],[class*="detail-description" i],[class*="description-content" i]';
const descriptionElements = [...document.querySelectorAll(descriptionSelector)].filter(visible);
const preferredDescription = descriptionElements.filter(el =>
  el.matches('.module-od-product-description,#desc-lazyload-container'));
const descriptionRoots = (preferredDescription.length ? preferredDescription : descriptionElements)
  .filter((el, index, list) => !list.some((other, otherIndex) => otherIndex !== index && other.contains(el) &&
    ((other.innerText || '').length + other.querySelectorAll('img').length * 500) >=
    ((el.innerText || '').length + el.querySelectorAll('img').length * 500)));
const descriptionNode = descriptionElements.slice().sort((a, b) =>
  ((b.innerText || '').length + b.querySelectorAll('img').length * 500) -
  ((a.innerText || '').length + a.querySelectorAll('img').length * 500))[0];
const description = ((descriptionNode?.innerText || '').trim() || body).slice(0, 50000);

const detail_images = [], imageSeen = new Set();
const addDetailImage = value => {
  const url = normalizeImage(value);
  if (!url) return;
  const key = url.split('#')[0].split('?')[0];
  if (!imageSeen.has(key) && detail_images.length < 1000) {
    imageSeen.add(key);
    detail_images.push(url.slice(0, 2000));
  }
};
for (const value of galleryValues) addDetailImage(value);
for (const root of descriptionRoots) {
  for (const image of root.querySelectorAll('img')) {
    addDetailImage(imageValue(image));
    for (const value of srcsetValues(image)) addDetailImage(value);
  }
  for (const node of [root, ...root.querySelectorAll('*')].slice(0, 3000)) {
    const background = getComputedStyle(node).backgroundImage || '';
    for (const match of background.matchAll(/url\((['"]?)(.*?)\1\)/g)) addDetailImage(match[2]);
  }
}

return {state: 'ready', offer_id: match[1], title, price, image_url, source,
  detail_images, offer_url: `https://detail.1688.com/offer/${match[1]}.html`, description,
  attributes, measurements, skus};
"""

PRIME_DETAIL_JS = r"""
const gallery = document.querySelector('.od-gallery-list');
if (gallery) {
  for (const node of [gallery, ...gallery.querySelectorAll('*')]) {
    if (node.scrollWidth > node.clientWidth + 20) {
      node.scrollLeft = node.scrollWidth;
    }
  }
}
const target = document.scrollingElement || document.documentElement;
return {height: target.scrollHeight || document.body.scrollHeight || 0};
"""

SCROLL_DETAIL_JS = r"""
const target = document.scrollingElement || document.documentElement;
window.scrollTo(0, Math.max(0, Math.floor(Number(arguments[0]) || 0)));
return {height: target.scrollHeight || document.body.scrollHeight || 0,
  position: window.scrollY || target.scrollTop || 0};
"""

RESET_GALLERY_JS = r"""
const gallery = document.querySelector('.od-gallery-list');
if (gallery) {
  for (const node of [gallery, ...gallery.querySelectorAll('*')]) node.scrollLeft = 0;
}
return true;
"""

LOGIN_JS = r"""
const password = [...document.querySelectorAll('input[type="password"]')].find(el => el.getClientRects().length);
const text = (document.body?.innerText || '').slice(0, 2500);
return {password_form: !!password, title: document.title || '', text};
"""


def clean_unicode(value):
    """Repair UTF-16 pairs and replace isolated surrogates before UTF-8 IO."""
    if isinstance(value, str):
        if re.search(r"[\ud800-\udfff]", value):
            return value.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
    elif isinstance(value, dict):
        return {clean_unicode(key): clean_unicode(item) for key, item in value.items()}
    elif isinstance(value, (list, tuple)):
        return [clean_unicode(item) for item in value]
    return value


def emit(event: str, **values) -> None:
    print(json.dumps(clean_unicode({"event": event, **values}), ensure_ascii=False), flush=True)


def is_blocked(state: dict) -> bool:
    title = state.get("title", "")
    text = state.get("text", "")
    return bool(re.search(r"安全验证|访问受限|人机验证|验证码", title) or
                re.search(r"请拖动滑块|请完成安全验证|请进行验证|访问受限", text))


def is_login_page(url: str, state: dict) -> bool:
    host = (urlparse(url).hostname or "").lower()
    title = state.get("title", "")
    text = state.get("text", "")
    return (any(word in host for word in ("login.", "passport.", "signin.")) or
            "登录" in title or state.get("password_form") or
            bool(re.search(r"账号密码登录|扫码登录|请登录后", text)))


def write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    if not IS_WINDOWS:
        path.parent.chmod(0o700)
        temporary.chmod(0o600)
    os.replace(temporary, path)


def read_checkpoint() -> dict | None:
    try:
        data = json.loads(CHECKPOINT_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("status") != "paused":
            return None
        command = data.get("command")
        if not isinstance(command, dict) or not data.get("run_id"):
            return None
        data["next_page"] = max(1, int(data.get("next_page", 1)))
        data["seen_ids"] = [str(x) for x in data.get("seen_ids", []) if re.fullmatch(r"[1-9][0-9]{4,19}", str(x))]
        data["total_received"] = max(0, int(data.get("total_received", 0)))
        data["pending_items"] = data.get("pending_items", []) if isinstance(data.get("pending_items", []), list) else []
        return data
    except (OSError, ValueError, TypeError):
        return None


def retryable(status: int) -> bool:
    return status in {404, 408, 425, 429, 500, 502, 503, 504}


class AuthExpired(Exception):
    pass


class Worker:
    def __init__(self, emit_callback=None) -> None:
        self.driver = None
        self.driver_path = None
        self.driver_info = None
        self.port = None
        self.handle = None
        self.stop = threading.Event()
        self.commands: queue.Queue[dict] = queue.Queue()
        self.emit_lock = threading.Lock()
        self.emit_callback = emit_callback

    def send(self, event: str, **values) -> None:
        with self.emit_lock:
            if self.emit_callback:
                self.emit_callback(event, values)
            else:
                emit(event, **values)

    def listen(self) -> None:
        try:
            for line in sys.stdin:
                try:
                    command = json.loads(line)
                except ValueError:
                    self.send("error", message="桌面端发送了无效控制命令。")
                    continue
                if command.get("action") == "stop":
                    self.stop.set()
                elif command.get("action") == "shutdown":
                    self.stop.set()
                    self.commands.put({"action": "shutdown"})
                    return
                else:
                    self.commands.put(command)
        finally:
            self.stop.set()
            self.commands.put({"action": "shutdown"})

    @staticmethod
    def _debuggable(port: int) -> bool:
        try:
            with urlopen(f"http://127.0.0.1:{port}/json/version", timeout=1) as response:
                body = response.read().decode("utf-8", "replace").lower()
                return "edg" in body or "edge" in body
        except Exception:
            return False

    @staticmethod
    def _free_port() -> int:
        import socket
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            return sock.getsockname()[1]

    @staticmethod
    def _version(path: str) -> str:
        try:
            result = subprocess.run([path, "--version"], capture_output=True, text=True,
                                    timeout=8, encoding="utf-8", errors="replace")
            output = (result.stdout or result.stderr or "").strip()
            match = re.search(r"(\d+\.\d+\.\d+\.\d+)", output)
            return match.group(1) if match else ""
        except (OSError, subprocess.SubprocessError):
            return ""

    @staticmethod
    def _major(version: str) -> str:
        return version.split(".", 1)[0] if version else ""

    def _driver_service(self) -> Service:
        if not self.driver_path:
            raise RuntimeError("EdgeDriver 尚未检查，请先点击“下载/检查 EdgeDriver”。")
        return Service(executable_path=self.driver_path)

    def _attach(self) -> None:
        options = Options()
        options.add_experimental_option("debuggerAddress", f"127.0.0.1:{self.port}")
        options.page_load_strategy = "normal"
        self.driver = webdriver.Edge(service=self._driver_service(), options=options)
        self.driver.set_page_load_timeout(35)
        handles = self.driver.window_handles
        if not handles:
            raise WebDriverException("Edge 没有可用窗口")
        self.handle = handles[-1]

    def prepare_driver(self) -> dict:
        """Resolve, verify, and pin a matching EdgeDriver for this worker."""
        if not EDGE or not Path(EDGE).exists():
            raise RuntimeError("未检测到 Microsoft Edge。请安装 Edge，或设置 EDGE_BINARY 指向 msedge.exe。")
        edge_version = self._version(EDGE)
        if not edge_version:
            raise RuntimeError("无法读取 Microsoft Edge 版本，请先启动或更新 Edge。")
        cache_dir = APP_DATA / "WebDriverCache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        os.environ["SE_CACHE_PATH"] = str(cache_dir)
        manager_error = None
        driver = ""
        source = ""
        # A user supplied driver is the reliable offline path on Windows.
        explicit = os.getenv("EDGEDRIVER_BINARY", "").strip()
        candidates = [Path(explicit)] if explicit else []
        candidates += sorted(cache_dir.rglob("msedgedriver.exe" if IS_WINDOWS else "msedgedriver"), key=lambda x: x.stat().st_mtime, reverse=True)
        for candidate in candidates:
            version = self._version(str(candidate)) if candidate.is_file() else ""
            if version and self._major(version) == self._major(edge_version):
                driver, source = str(candidate), "local" if explicit else "cache"
                break
        if not driver:
            try:
                result = SeleniumManager().binary_paths(["--browser", "MicrosoftEdge"])
                candidate = str(result.get("driver_path") or "")
                version = self._version(candidate) if candidate else ""
                if version and self._major(version) == self._major(edge_version):
                    driver, source = candidate, "selenium_manager"
                elif candidate:
                    manager_error = f"返回驱动版本 {version or '未知'} 与 Edge {edge_version} 不匹配"
            except Exception as exc:
                manager_error = str(exc).splitlines()[0][:240]
        if not driver:
            reason = f"；Selenium Manager：{manager_error}" if manager_error else ""
            raise RuntimeError(f"无法获取与 Edge {edge_version} 主版本匹配的 EdgeDriver。可选择本地 msedgedriver.exe 或检查网络/代理{reason}")
        if not driver or not Path(driver).is_file():
            raise RuntimeError("未找到 EdgeDriver 缓存，请检查网络后重试。")
        if not IS_WINDOWS:
            try:
                Path(driver).chmod(Path(driver).stat().st_mode | 0o111)
            except OSError as exc:
                raise RuntimeError(f"EdgeDriver 没有执行权限：{exc}") from exc
        driver_version = self._version(driver)
        if not driver_version:
            raise RuntimeError("EdgeDriver 无法执行或版本未知，请重新下载。")
        if self._major(edge_version) != self._major(driver_version):
            raise RuntimeError(f"Edge {edge_version} 与 EdgeDriver {driver_version} 主版本不匹配，请更新驱动。")
        self.driver_path = driver
        self.driver_info = {"edge_version": edge_version, "driver_version": driver_version,
                            "driver_path": driver, "platform": platform.system(),
                            "architecture": platform.machine(), "source": source}
        return {**self.driver_info, "browser": "Microsoft Edge",
                "message": f"EdgeDriver {driver_version} 已匹配 Edge {edge_version}，可以开始采集。"}

    def launch_edge(self) -> None:
        if not self.driver_path:
            self.prepare_driver()
        if self.driver is not None:
            try:
                if self.driver.window_handles:
                    return
            except WebDriverException:
                self.driver = None
        if not Path(EDGE).exists():
            raise RuntimeError("未找到 Microsoft Edge，请先安装 Edge。")
        APP_DATA.mkdir(parents=True, exist_ok=True)
        PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        if not IS_WINDOWS:
            APP_DATA.chmod(0o700)
            PROFILE_DIR.chmod(0o700)
        if PORT_FILE.exists():
            try:
                old_port = int(PORT_FILE.read_text().strip())
                if self._debuggable(old_port):
                    self.port = old_port
                    self._attach()
                    return
            except (ValueError, OSError):
                pass
        self.port = self._free_port()
        launch_options = {"start_new_session": True} if not IS_WINDOWS else {}
        process = subprocess.Popen([
            EDGE, f"--remote-debugging-port={self.port}", "--remote-debugging-address=127.0.0.1",
            f"--user-data-dir={PROFILE_DIR}", "--profile-directory=Default", "--no-first-run",
            "--no-default-browser-check", LOGIN_URL,
        ], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            **launch_options)
        for _ in range(80):
            if self._debuggable(self.port):
                try:
                    self._attach()
                    write_private(PORT_FILE, str(self.port))
                    return
                except WebDriverException:
                    pass
            if process.poll() is not None:
                break
            time.sleep(0.25)
        raise RuntimeError("无法启动可控的 Edge 窗口。若已有采集窗口占用配置目录，请先关闭它后重试。")

    def page_state(self) -> dict:
        state = self.driver.execute_script(LOGIN_JS) or {}
        state["url"] = self.driver.current_url
        return state

    def extract(self) -> list[dict]:
        items = self.driver.execute_script(EXTRACT_JS) or []
        unique, seen = [], set()
        for item in items:
            offer_id = str(item.get("offer_id", ""))
            if OFFER_RE.match(f"https://detail.1688.com/offer/{offer_id}.html") and offer_id not in seen:
                seen.add(offer_id)
                item["title"] = re.sub(r"\s+", " ", str(item.get("title", ""))).strip()[:500]
                item["price"] = re.sub(r"\s+", "", str(item.get("price", "")))[:200]
                item["moq"] = re.sub(r"\s+", " ", str(item.get("moq", ""))).strip()[:80]
                item["source"] = re.sub(r"\s+", " ", str(item.get("source", "1688"))).strip()[:500] or "1688"
                item["offer_url"] = f"https://detail.1688.com/offer/{offer_id}.html"
                if item.get("image_url"):
                    valid = self.clean_image_urls([item["image_url"]], limit=1)
                    item["image_url"] = valid[0] if valid else ""
                item["detail_images"] = []
                item["description"] = ""
                item["attributes"] = []
                item["skus"] = []
                item["measurements"] = []
                item["detail_status"] = "待采集"
                unique.append(item)
        return unique

    def wait_for_items(self, timeout: float = 18.0) -> tuple[str, list[dict]]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and not self.stop.is_set():
            state = self.page_state()
            if is_login_page(state["url"], state):
                return "login_required", []
            if is_blocked(state):
                return "verification_required", []
            items = self.extract()
            if items:
                return "ready", items
            time.sleep(0.5)
        return "stopped" if self.stop.is_set() else "empty", []

    @staticmethod
    def _image_key(value: str) -> tuple[str, str]:
        parsed = urlparse(value)
        path = IMAGE_VARIANT_RE.sub("", parsed.path)
        return (parsed.hostname or "").lower(), path

    @classmethod
    def clean_image_urls(cls, values, limit: int = 1000) -> list[str]:
        if not isinstance(values, (list, tuple)):
            return []
        cleaned, seen = [], set()
        for raw in values:
            value = str(raw or "").strip()
            if not value:
                continue
            try:
                parsed = urlparse(value)
            except ValueError:
                continue
            host = (parsed.hostname or "").lower()
            if (parsed.scheme != "https" or
                    not (host == "alicdn.com" or host.endswith(".alicdn.com")) or
                    re.search(r"\.svg(?:$|[?#])", parsed.path, re.IGNORECASE)):
                continue
            canonical = parsed._replace(fragment="").geturl()[:2000]
            key = cls._image_key(canonical)
            if key not in seen:
                seen.add(key)
                cleaned.append(canonical)
                if len(cleaned) >= limit:
                    break
        return cleaned

    def _prime_detail_images(self, timeout: float = 5.0) -> None:
        """Scroll the page and gallery so lazy product images enter the DOM."""
        deadline = min(time.monotonic() + timeout, time.monotonic() + 6.0)
        try:
            info = self.driver.execute_script(PRIME_DETAIL_JS) or {}
            height = max(0, int(info.get("height", 0)))
            steps = max(4, min(12, (height + 699) // 700))
            for index in range(1, steps + 1):
                if self.stop.is_set() or time.monotonic() >= deadline:
                    break
                position = height * index // steps
                scrolled = self.driver.execute_script(SCROLL_DETAIL_JS, position) or {}
                height = max(height, int(scrolled.get("height", 0)))
                if self.stop.wait(0.25):
                    break
            if not self.stop.is_set() and time.monotonic() < deadline:
                self.driver.execute_script(RESET_GALLERY_JS)
                self.driver.execute_script(SCROLL_DETAIL_JS, 0)
                self.stop.wait(0.2)
        except WebDriverException:
            # A failed lazy-load scroll must not discard the data already read from the page.
            return

    def enrich_item_detail(self, item: dict, timeout: float = 18.0) -> str:
        """Open one 1688 detail page and fill the six user-facing product fields."""
        offer_id = item["offer_id"]
        url = f"https://detail.1688.com/offer/{offer_id}.html"
        try:
            self.driver.get(url)
        except WebDriverException as exc:
            if "timeout" not in str(exc).lower():
                raise
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and not self.stop.is_set():
            try:
                result = self.driver.execute_script(DETAIL_JS) or {}
            except WebDriverException:
                time.sleep(0.5)
                continue
            state = str(result.get("state", "empty"))
            if state in {"login_required", "verification_required", "unexpected"}:
                return state
            if state == "ready" and str(result.get("offer_id", "")) == offer_id:
                self._prime_detail_images()
                try:
                    refreshed = self.driver.execute_script(DETAIL_JS) or {}
                    if (refreshed.get("state") == "ready" and
                            str(refreshed.get("offer_id", "")) == offer_id):
                        result = refreshed
                except WebDriverException:
                    pass
                for key in ("title", "price", "source", "offer_url", "description"):
                    if key in {"title", "price"} and item.get(key):
                        continue
                    value = re.sub(r"\s+", "", str(result.get(key, ""))) if key == "price" else re.sub(r"\s+", " ", str(result.get(key, ""))).strip()
                    limit = 50000 if key == "description" else 2000 if key == "offer_url" else 500 if key in {"title", "source"} else 200
                    if value:
                        item[key] = value[:limit]
                primary = self.clean_image_urls([result.get("image_url")], limit=1)
                if primary:
                    item["image_url"] = primary[0]
                detail_images = self.clean_image_urls(result.get("detail_images"))
                if item.get("image_url"):
                    item_keys = {self._image_key(value) for value in detail_images}
                    if self._image_key(item["image_url"]) not in item_keys:
                        detail_images.insert(0, item["image_url"])
                if detail_images:
                    item["detail_images"] = detail_images[:1000]
                for key, limit in (("attributes", 500), ("skus", 1000), ("measurements", 500)):
                    value = result.get(key)
                    if isinstance(value, list) and value:
                        cleaned = []
                        for row in value[:limit]:
                            if isinstance(row, dict):
                                cleaned.append({str(k)[:80]: re.sub(r"\s+", " ", str(v)).strip()[:1000]
                                                for k, v in row.items() if str(v).strip()})
                        if cleaned:
                            item[key] = cleaned
                if item.get("description") or item.get("detail_images"):
                    item["detail_status"] = "已采集"
                    return "done"
            time.sleep(0.5)
        item["detail_status"] = "详情页未读取到描述"
        return "done"

    @staticmethod
    def _curl_json(path: str, token: str, body: dict) -> tuple[int, dict]:
        if not re.fullmatch(r"[A-Za-z0-9_-]{16,512}", token):
            raise AuthExpired()
        raw = json.dumps(clean_unicode(body), ensure_ascii=False, separators=(",", ":"))
        escaped = raw.replace("\\", "\\\\").replace('"', '\\"')
        config = (
            f'header = "Authorization: Bearer {token}"\n'
            'header = "Content-Type: application/json"\n'
            f'data-binary = "{escaped}"\n'
        )
        url = f"https://{API_HOST}/sourcing-api{path}"
        curl = shutil.which("curl") or ("curl.exe" if IS_WINDOWS else "/usr/bin/curl")
        command = [
            curl, "-q", "--silent", "--proto", "=https",
            "--connect-timeout", "5", "--max-time", "25",
            "--write-out", "\n%{http_code}", "--config", "-", "-X", "POST", url,
        ]
        result = subprocess.run(command, input=config, capture_output=True, text=True, encoding="utf-8", timeout=30,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode != 0:
            return 0, {"error": result.stderr.strip()[:200] or "HTTPS 连接失败"}
        try:
            response_raw, status_raw = result.stdout.rsplit("\n", 1)
            status = int(status_raw)
            payload = json.loads(response_raw) if response_raw else {}
            return status, payload
        except (ValueError, json.JSONDecodeError):
            return 0, {"error": "云端返回了无法解析的数据"}

    @staticmethod
    def queue_path(run_id: str, page: int) -> Path:
        return QUEUE_DIR / f"{run_id}-{page:04d}.json"

    def upload_with_retry(self, token: str, body: dict, page: int, run_id: str) -> dict:
        QUEUE_DIR.mkdir(parents=True, exist_ok=True)
        if not IS_WINDOWS:
            QUEUE_DIR.chmod(0o700)
        queued = self.queue_path(run_id, page)
        if not queued.exists():
            write_private(queued, json.dumps(clean_unicode(body), ensure_ascii=False))
        for attempt in range(1, 4):
            self.send("uploading", page=page, attempt=attempt)
            try:
                status, payload = self._curl_json("/products/batch", token, body)
            except (subprocess.TimeoutExpired, OSError):
                status, payload = 0, {"error": "上传超时"}
            if status == 200 and payload.get("code") == 0:
                queued.unlink(missing_ok=True)
                return payload["data"]
            if status in {401, 403}:
                raise AuthExpired()
            if status == 400:
                detail = payload.get("detail", payload.get("error", "数据未通过校验"))
                raise RuntimeError(f"云端拒绝了本批数据（HTTP 400）：{str(detail)[:160]}")
            if status != 0 and not retryable(status):
                raise RuntimeError(f"云端拒绝了本批数据（HTTP {status}）：{str(payload.get('detail', payload.get('error', '未知错误')))[:160]}")
            if attempt < 3:
                self.send("upload_retry", page=page, attempt=attempt, status=status,
                          message="上传暂时失败，将自动重试；本批已保存在本机。")
                if self.stop.wait([2, 6][attempt - 1]):
                    raise InterruptedError()
            else:
                raise RuntimeError(f"连续 3 次上传失败（HTTP {status}），本批数据已保留在本机待重试。")
        raise RuntimeError("上传失败")

    def recover_queue(self, token: str) -> int:
        recovered = 0
        if not QUEUE_DIR.exists():
            return recovered
        for file in sorted(QUEUE_DIR.glob("*.json")):
            if self.stop.is_set():
                break
            try:
                body = json.loads(file.read_text(encoding="utf-8"))
                status, payload = self._curl_json("/products/batch", token, body)
                if status == 200 and payload.get("code") == 0:
                    file.unlink(missing_ok=True)
                    recovered += 1
                    data = payload.get("data", {})
                    self.send("recovered", batches=recovered, inserted=data.get("inserted", 0),
                              duplicates=data.get("duplicates", 0))
                elif status in {401, 403}:
                    raise AuthExpired()
                else:
                    break
            except (ValueError, OSError, subprocess.TimeoutExpired):
                break
        return recovered

    def collect(self, command: dict, resume: bool = False) -> None:
        self.stop.clear()
        saved = read_checkpoint() if resume else None
        if resume and not saved:
            self.send("error", message="没有可继续的采集断点，请重新开始采集。")
            return
        if saved:
            command = {**saved["command"], **command}
        keyword = clean_unicode(str(command.get("keyword", ""))).strip()
        offer_id = command.get("offer_id") or ""
        pages = 1 if offer_id else max(1, min(50, int(command.get("pages", 1))))
        max_items = max(1, min(2000, int(command.get("max_items", 500))))
        delay = max(1.0, min(30.0, float(command.get("delay", 3))))
        token = str(command.get("token", ""))
        category_id = command.get("category_id")
        category_name = str(command.get("category_name", ""))[:100]
        if offer_id and not re.fullmatch(r"[1-9][0-9]{4,19}", offer_id):
            self.send("error", message="无效的商品编号")
            return
        if not keyword and not offer_id:
            self.send("error", message="请输入 1688 搜索关键词。")
            return
        if self.driver is None:
            self.send("login_required", message="请先点击「启动 Edge 并登录」，完成 1688 登录后再采集。")
            return
        run_id = saved.get("run_id") if saved else uuid.uuid4().hex
        start_page = int(saved.get("next_page", 1)) if saved else 1
        seen_ids = set(saved.get("seen_ids", [])) if saved else set()
        total_received = int(saved.get("total_received", 0)) if saved else 0
        pending_items = saved.get("pending_items", []) if saved else []
        self.send("started", keyword=keyword, pages=pages, max_items=max_items, run_id=run_id, resumed=bool(saved))
        total_inserted = total_duplicates = 0
        try:
            self.driver.switch_to.window(self.handle if self.handle in self.driver.window_handles else self.driver.window_handles[-1])
            try:
                self.recover_queue(token)
            except AuthExpired:
                raise
            for page in range(start_page, pages + 1):
                if self.stop.is_set() or total_received >= max_items:
                    break
                self.send("page_started", page=page, pages=pages)
                if pending_items and page == start_page:
                    items = pending_items
                    pending_items = []
                else:
                    url = f"{SEARCH_URL}?keywords={quote(keyword)}&charset=utf8"
                    if page > 1:
                        url += f"&beginPage={page}&pageNum={page}"
                    if offer_id:
                        state, items = "ready", [{"offer_id": offer_id}]
                    else:
                        try:
                            self.driver.get(url)
                        except WebDriverException as exc:
                            if "timeout" not in str(exc).lower():
                                raise
                        state, items = self.wait_for_items()
                if state == "login_required":
                    self.save_checkpoint(command, run_id, page, "login_required")
                    self.send("login_required", message="1688 登录已失效。请在 Edge 中完成登录，然后再次点击「我已登录，开始采集」。")
                    return
                if state == "verification_required":
                    self.save_checkpoint(command, run_id, page, "verification_required")
                    self.send("verification_required", message=f"1688 要求安全验证。请在 Edge 中手动完成，然后点击「继续采集」，将从第 {page} 页继续。", run_id=run_id, next_page=page)
                    return
                if state == "stopped":
                    break
                if not items:
                    if page == 1:
                        self.send("error", message="未读取到商品。请确认关键词有搜索结果、页面已加载，且未被验证页面拦截。")
                    break
                remaining = max_items - total_received
                unique = {item["offer_id"]: item for item in items if item["offer_id"] not in seen_ids}
                if not unique:
                    self.send("paging_stopped", message=f"第 {page} 页无新商品，已上传 {total_received}/{max_items} 条，请检查搜索结果是否还有下一页。")
                    return
                items = list(unique.values())[:remaining]
                self.send("page_collected", page=page, count=len(items))
                enriched_items = []
                for index, item in enumerate(items, start=1):
                    if self.stop.is_set():
                        break
                    self.send("detail_started", page=page, current=index, total=len(items),
                              offer_id=item["offer_id"], title=item.get("title", "")[:80])
                    detail_state = self.enrich_item_detail(item)
                    if detail_state == "login_required":
                        self.save_checkpoint(command, run_id, page, "login_required", seen_ids, total_received, items)
                        self.send("login_required", message="采集商品详情时发现 1688 登录已失效。请在 Edge 中登录后再次开始。")
                        return
                    if detail_state == "verification_required":
                        self.save_checkpoint(command, run_id, page, "verification_required", seen_ids, total_received, items)
                        self.send("verification_required", message=f"采集商品详情时遇到安全验证。请在 Edge 中完成后点击「继续采集」，将从第 {page} 页重新读取并去重。", run_id=run_id, next_page=page)
                        return
                    if detail_state == "unexpected":
                        self.send("error", message="商品详情页跳转到了非目标 1688 商品页面，已停止以避免保存错误数据。")
                        return
                    if len(item.get("title", "")) < 2:
                        self.send("error", message="未读取到有效商品名称，未保存此商品。")
                        return
                    enriched_items.append(item)
                    self.send("detail_collected", page=page, current=index, total=len(items),
                              offer_id=item["offer_id"], detail_status=item["detail_status"])
                    if index < len(items) and self.stop.wait(0.3 + random.uniform(0, 0.3)):
                        break
                items = enriched_items
                if not items:
                    break
                for start in range(0, len(items), 200):
                    chunk = items[start:start + 200]
                    body = {"run_id": run_id, "keyword": keyword[:120], "page": page,
                            "category_id": category_id, "category_name": category_name, "items": chunk}
                    data = self.upload_with_retry(token, body, page, run_id)
                    total_received += len(chunk)
                    seen_ids.update(item["offer_id"] for item in chunk)
                    total_inserted += int(data.get("inserted", 0))
                    total_duplicates += int(data.get("duplicates", len(chunk) - int(data.get("inserted", 0))))
                    self.send("uploaded", page=page, received=len(chunk), inserted=int(data.get("inserted", 0)),
                              duplicates=int(data.get("duplicates", 0)), total=total_received, offer_id=offer_id or None)
                    if self.stop.is_set():
                        break
                    self.save_checkpoint(command, run_id, page + 1, "working", seen_ids, total_received, [])
                if page < pages and not self.stop.is_set() and total_received < max_items:
                    if self.stop.wait(delay + random.uniform(0, 0.8)):
                        break
            if self.stop.is_set():
                self.save_checkpoint(command, run_id, page if "page" in locals() else start_page, "stopped", seen_ids, total_received, [])
                self.send("stopped", received=total_received, inserted=total_inserted, duplicates=total_duplicates, resumable=True, next_page=page if "page" in locals() else start_page)
            else:
                CHECKPOINT_FILE.unlink(missing_ok=True)
                self.send("completed", received=total_received, inserted=total_inserted, duplicates=total_duplicates, target=max_items)
        except AuthExpired:
            self.send("auth_required", message="软件登录已过期，请退出后重新登录软件，再开始采集。")
        except InterruptedError:
            self.save_checkpoint(command, run_id, page if "page" in locals() else start_page, "stopped", seen_ids, total_received, [])
            self.send("stopped", received=total_received, inserted=total_inserted, duplicates=total_duplicates)
        except WebDriverException as exc:
            text = str(exc).splitlines()[0][:300]
            self.send("error", message="Edge 自动化操作失败：" + text)
            try:
                if not self.driver.window_handles:
                    self.driver = None
            except WebDriverException:
                self.driver = None
        except Exception as exc:
            self.send("error", message=str(exc)[:500])

    @staticmethod
    def save_checkpoint(command: dict, run_id: str, next_page: int, reason: str,
                        seen_ids: set[str] | list[str] | None = None, total_received: int = 0,
                        pending_items: list[dict] | None = None) -> None:
        CHECKPOINT_FILE.parent.mkdir(parents=True, exist_ok=True)
        saved_command = {key: value for key, value in command.items() if key != "token"}
        write_private(CHECKPOINT_FILE, json.dumps({
            "status": "paused",
            "reason": reason,
            "run_id": run_id,
            "next_page": next_page,
            "seen_ids": sorted(seen_ids or []),
            "total_received": total_received,
            "pending_items": clean_unicode(pending_items or []),
            "command": saved_command,
        }, ensure_ascii=False))

    def run(self, listen_stdin: bool = True) -> None:
        if listen_stdin:
            threading.Thread(target=self.listen, daemon=True).start()
        self.send("ready", message="采集服务已就绪。")
        checkpoint = read_checkpoint()
        if checkpoint:
            self.send("checkpoint_available", next_page=checkpoint["next_page"],
                      keyword=checkpoint["command"].get("keyword", ""),
                      total_received=checkpoint["total_received"], run_id=checkpoint["run_id"],
                      reason=checkpoint.get("reason", "paused"))
        while True:
            command = self.commands.get()
            action = command.get("action")
            if action == "shutdown":
                break
            if action == "prepare_driver":
                try:
                    result = self.prepare_driver()
                    self.send("driver_ready", **result)
                except Exception as exc:
                    self.send("driver_error", message=("EdgeDriver 下载/检查失败：" + str(exc))[:700])
            elif action == "start_login":
                try:
                    self.launch_edge()
                    self.stop.clear()
                    self.send("browser_ready", message="Edge 已启动。请在窗口内手动登录 1688，完成后点击「我已登录，开始采集」。")
                except Exception as exc:
                    self.send("error", message=str(exc)[:500])
            elif action == "collect":
                self.collect(command)
            elif action == "resume":
                self.collect(command, resume=True)
            else:
                self.send("error", message="未知的采集命令。")


if __name__ == "__main__":
    try:
        Worker().run()
    except KeyboardInterrupt:
        pass
