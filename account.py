"""Pair a local collector via the user's browser. Never handle account passwords."""
import json
import os
import re
import tempfile
import time
import webbrowser

import httpx


def credentials(home, endpoint):
    path = home / "device.json"
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf8"))
    if data["endpoint"] != endpoint:
        return None
    if not re.fullmatch("[a-f0-9]{32}", data["account"]):
        raise SystemExit("Invalid device account")
    return data


def pair(home, endpoint, client):
    base = endpoint.removesuffix("/api/v1/events")
    api = base + "/api/v1/auth/"
    headers = {"X-SkillScope": "1"}
    start = client.post(api + "start", headers=headers).raise_for_status().json()
    code = start["code"]
    if not re.fullmatch("[0-9A-F]{10}", code):
        raise SystemExit("Invalid pairing code")
    url = base + "/dashboard/#pair=" + code
    print(f"请在浏览器登录并核对配对码 {code}，5 分钟内确认授权。\n{url}", flush=True)
    webbrowser.open(url)
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        time.sleep(3)
        response = client.post(api + "poll", json={"secret": start["secret"]}, headers=headers)
        if response.status_code == 202:
            continue
        if response.status_code == 410:
            break
        data = response.raise_for_status().json()
        data["endpoint"] = endpoint
        previous = credentials(home, endpoint)
        # Never backfill the interval in which a different account was active.
        if previous and previous["account"] == data["account"]:
            data["since"] = previous.get("since", 0)
        else:
            data["since"] = time.time()
        with tempfile.NamedTemporaryFile(dir=home, delete=False, mode="w", encoding="utf8") as file:
            json.dump(data, file)
        os.replace(file.name, home / "device.json")
        print("采集器已绑定账号。")
        return
    raise SystemExit("配对超时，请重新运行登录命令。")


def check_device(endpoint, data):
    url = endpoint.removesuffix("/events") + "/auth/device"
    with httpx.Client(timeout=10, trust_env=False) as client:
        response = client.get(url, headers={"Authorization": "Bearer " + data["token"]})
        if response.status_code == 401:
            raise SystemExit("授权失效，请重新运行 collect.py --login")
        if response.raise_for_status().json()["account"] != data["account"]:
            raise SystemExit("设备与账号不匹配，请重新授权。")
