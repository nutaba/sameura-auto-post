import re
import requests
import random
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageOps
from datetime import datetime, timedelta, timezone
from playwright.sync_api import sync_playwright


# ==============================
# 設定
# ==============================
DAM_URL = "https://www.water.go.jp/mizu/ikeda/mizuinfo/dyn/html/p0001/10/p000101.html"

# 本山町（固定座標）
MOTOYAMA_LAT = 33.75
MOTOYAMA_LON = 133.5833

WMO_MAP = {
    0: "快晴", 1: "晴れ", 2: "薄曇り", 3: "くもり",
    45: "霧", 48: "霧",
    51: "霧雨", 53: "霧雨", 55: "霧雨",
    61: "小雨", 63: "雨", 65: "大雨",
    71: "小雪", 73: "雪", 75: "大雪",
    80: "にわか雨", 81: "にわか雨",
    95: "雷雨",
}

# ==============================
# 天気（本山町）
# ==============================
def get_weather_motoyama():
    try:
        url = "https://api.open-meteo.com/v1/forecast"
        params = {
            "latitude": MOTOYAMA_LAT,
            "longitude": MOTOYAMA_LON,
            "current": "temperature_2m,weather_code",
            "timezone": "Asia/Tokyo",
        }
        r = requests.get(url, params=params, timeout=20)
        r.raise_for_status()
        data = r.json()

        current = data.get("current", {})
        temp = current.get("temperature_2m")
        wcode = current.get("weather_code")

        cond = WMO_MAP.get(int(wcode), "不明") if wcode is not None else "不明"
        temp_str = f"{temp:.1f}℃" if isinstance(temp, (int, float)) else "--℃"
        return f"本山町　{cond} {temp_str}"
    except Exception:
        return "本山町　天気不明"

# ==============================
# 水資源機構の公式速報値をテキストから取得
# ==============================
def parse_sameura_rate(text: str) -> str:
    import unicodedata
    text = unicodedata.normalize("NFKC", text)
    match = re.search(
        r"早明浦ダム\s*利水貯水率\s*\[\s*速報値\s*\]\s*\(\s*%\s*\)\s*[:：|]?\s*(\d{1,3}(?:\.\d+)?)(?![\d.])",
        text,
    )
    if not match:
        raise ValueError("早明浦ダムの利水貯水率[速報値]が見つかりません")
    rate = float(match.group(1))
    if not 0 <= rate <= 100:
        raise ValueError(f"貯水率が範囲外です: {rate}")
    observed = re.search(
        r"観測日時\s*[:：]?\s*(\d{4})年\s*(\d{1,2})月\s*(\d{1,2})日\s*(\d{1,2})時\s*(\d{1,2})分",
        text,
    )
    if not observed:
        raise ValueError("観測日時が見つかりません")
    jst = timezone(timedelta(hours=9))
    observation_time = datetime(*map(int, observed.groups()), tzinfo=jst)
    age = datetime.now(jst) - observation_time
    if age < -timedelta(minutes=10) or age > timedelta(hours=3):
        raise ValueError(f"観測日時が現在時刻と一致しません: {observation_time}")
    print(f"早明浦ダム 利水貯水率[速報値]: {rate}% / 観測日時: {observation_time}")
    return f"{rate:.2f}"


def get_sameura_rate():
    last_error = None
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        try:
            page = browser.new_page(locale="ja-JP")
            for attempt in range(3):
                try:
                    page.goto(DAM_URL, wait_until="domcontentloaded", timeout=60000)
                    page.get_by_text("早明浦ダム利水貯水率[速報値]", exact=False).first.wait_for(timeout=15000)
                except Exception as exc:
                    last_error = exc
                try:
                    text = "\n".join(
                        frame.locator("body").inner_text(timeout=10000)
                        for frame in page.frames
                    )
                    return parse_sameura_rate(text)
                except Exception as exc:
                    last_error = exc
                    print(f"貯水率取得失敗 ({attempt + 1}/3): {exc}", flush=True)
                    if attempt < 2:
                        page.wait_for_timeout(3000)
        finally:
            browser.close()
    raise RuntimeError("公式速報値の取得に失敗しました。画像の更新を中止します。") from last_error


# ==============================
# 背景：毎日ランダム固定
# ==============================
def pick_daily_background(now: datetime) -> str:
    candidates = sorted(Path("images").glob("IMG_*.jpeg"))
    if not candidates:
        return "background.jpg"

    seed = int(now.strftime("%Y%m%d"))
    rng = random.Random(seed)
    return str(rng.choice(candidates))

# ==============================
# 画像生成
# ==============================
def create_image(rate: str, weather: str):
    jst = timezone(timedelta(hours=9))
    now = datetime.now(jst)

    OUT_W, OUT_H = 1280, 720

    bg_path = pick_daily_background(now)

    img = Image.open(bg_path)
    img = ImageOps.exif_transpose(img)  # ← これ追加：回転しないように補正
    img = img.convert("RGB")

    # 背景を横長に「トリミングして」フィット（歪ませない）
    src_w, src_h = img.size
    src_ratio = src_w / src_h
    out_ratio = OUT_W / OUT_H

    if src_ratio > out_ratio:
        new_w = int(src_h * out_ratio)
        left = (src_w - new_w) // 2
        img = img.crop((left, 0, left + new_w, src_h))
    else:
        new_h = int(src_w / out_ratio)
        top = (src_h - new_h) // 2
        img = img.crop((0, top, src_w, top + new_h))

    img = img.resize((OUT_W, OUT_H), Image.LANCZOS)

    draw = ImageDraw.Draw(img)

    font = ImageFont.truetype("font.ttf", 44)
    font_mid = ImageFont.truetype("font.ttf", 54)
    font_big = ImageFont.truetype("font.ttf", 110)

    style = {"fill": "white", "stroke_width": 8, "stroke_fill": "black"}

    draw.text((80, 60),  now.strftime("%Y年%m月%d日 %H:%M"), font=font, **style)
    draw.text((80, 120), weather, font=font, **style)
    draw.text((80, 240), "早明浦ダム 貯水率", font=font_mid, **style)
    draw.text((90, 320), f"{rate}%", font=font_big, **style)

    img.save("result.jpg", quality=95)

# ==============================
# main
# ==============================
if __name__ == "__main__":
    weather = get_weather_motoyama()
    rate = get_sameura_rate()
    create_image(rate, weather)
