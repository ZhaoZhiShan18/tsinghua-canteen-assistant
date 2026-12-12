"""Photo recognition against the selected canteen's local catalog."""
import base64
import json
import os
import ssl
from pathlib import Path
from urllib import request
from urllib.error import HTTPError, URLError

from .llm import _extract_json
from .diet import valid_ranges
from .prompts import JSON_SYSTEM, PHOTO_TASK, NUTRITION_TASK


def model_key():
    return os.getenv("MODEL_API_KEY") or os.getenv("DASHSCOPE_API_KEY")


def tls_context():
    context = ssl.create_default_context()
    # Python.org macOS installations may lack their default CA bundle.
    if Path("/etc/ssl/cert.pem").is_file():
        context.load_verify_locations(cafile="/etc/ssl/cert.pem")
    try:
        import certifi
        context.load_verify_locations(cafile=certifi.where())
    except ImportError:
        pass
    return context


def recognize(image, mime, dishes):
    key = model_key()
    if not key:
        raise ValueError("请在应用目录的 .env 中设置 DASHSCOPE_API_KEY，重新启动后再识别。")
    prompt = PHOTO_TASK
    photo = "data:" + mime + ";base64," + base64.b64encode(image).decode("ascii")
    entries = model_json([{"type": "text", "text": prompt},
                          {"type": "image_url", "image_url": {"url": photo}}], key)["items"]
    if not isinstance(entries, list):
        raise TypeError("invalid items")
    catalog = {}
    for row in dishes:
        catalog.setdefault(row["name"], row)
    aliases = {"白米饭": "米饭", "番茄炒蛋": "西红柿鸡蛋", "西红柿炒鸡蛋": "西红柿鸡蛋",
               "番茄炒鸡蛋": "西红柿鸡蛋"}
    result = []
    for entry in entries[:30]:
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
            continue
        name = entry["name"].strip()[:80]
        if not name:
            continue
        portion = entry.get("portion")
        item = {"name": name, "portion": portion if type(portion) in (int, float) and portion in (0.25, 0.5, 1) else 1}
        row = catalog.get(name) or catalog.get(aliases.get(name))
        if row is None:
            item["free_text"] = name
        else:
            item.update(dish_id=row["id"], role=row["plate_role"], name=row["name"])
        result.append(item)
    return result


def model_json(content, key, timeout=45):
    vision = isinstance(content, list)
    model = (os.getenv("VISION_MODEL", "qwen3-vl-plus") if vision else
             os.getenv("TEXT_MODEL") or os.getenv("VISION_MODEL", "qwen3-vl-plus"))
    payload = {"model": model, "temperature": 0.1, "max_tokens": 1600 if vision else 800,
               "messages": [{"role": "system", "content": JSON_SYSTEM},
                            {"role": "user", "content": content}]}
    if not vision:
        payload.update(response_format={"type": "json_object"})
    base = (os.getenv("VISION_BASE_URL") if vision else os.getenv("TEXT_BASE_URL")) or os.getenv("MODEL_BASE_URL") or os.getenv("VISION_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1")
    req = request.Request(base.rstrip("/") + "/chat/completions", data=json.dumps(payload).encode(),
                          headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    try:
        with request.urlopen(req, timeout=timeout, context=tls_context()) as response:
            answer = json.load(response)["choices"][0]["message"]["content"]
    except HTTPError as exc:
        messages = {401: "模型服务拒绝密钥，请核对 Key 与接口地址是否属于同一平台",
                    403: "模型服务拒绝访问，请检查模型权限或平台限制",
                    404: "模型或接口不存在，请核对模型 ID 与 Base URL",
                    429: "模型服务限流或额度不足，请检查平台账户"}
        raise ValueError(messages.get(exc.code, f"模型服务返回 HTTP {exc.code}，请检查平台配置")) from None
    except URLError as exc:
        message = "HTTPS 证书校验失败" if isinstance(exc.reason, ssl.SSLCertVerificationError) else "无法连接模型服务，请检查网络与接口地址"
        raise ValueError(message) from None
    result = _extract_json(answer)
    if not isinstance(result, dict):
        raise ValueError("模型未返回JSON对象")
    return result


def estimate_description(description, key):
    prompt = NUTRITION_TASK + " 食物描述数据：" + json.dumps(description, ensure_ascii=False)
    values = model_json(prompt, key).get("values")
    if not valid_ranges(values):
        return None
    energy_min = 4 * values[2] + 9 * values[4] + 4 * values[6]
    energy_max = 4 * values[3] + 9 * values[5] + 4 * values[7]
    if values[1] < energy_min * .6 or values[0] > energy_max * 1.4 + 50:
        return None
    return [round(v, 1) for v in values]
