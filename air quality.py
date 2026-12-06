import csv
import html
import json
import math
from datetime import date, datetime, time, timedelta
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen


API_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
METRICS = {
    "us_aqi": "aqi",
    "pm2_5": "pm2_5",
    "pm10": "pm10",
}
CITIES = [
    {"name": "北京", "latitude": 39.9042, "longitude": 116.4074},
    {"name": "上海", "latitude": 31.2304, "longitude": 121.4737},
    {"name": "广州", "latitude": 23.1291, "longitude": 113.2644},
]


def clean_value(value):
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number < 0:
        return None
    return number


def fetch_city_hourly(city, start_date, end_date):
    params = {
        "latitude": city["latitude"],
        "longitude": city["longitude"],
        "hourly": ",".join(METRICS),
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "timezone": "Asia/Shanghai",
    }
    url = f"{API_URL}?{urlencode(params)}"
    try:
        with urlopen(url, timeout=60) as response:
            result = json.loads(response.read().decode("utf-8"))
    except (HTTPError, URLError, TimeoutError) as exc:
        raise RuntimeError(f"获取{city['name']}空气质量数据失败：{exc}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"{city['name']}空气质量 API 返回了无效 JSON") from exc

    if "error" in result:
        raise RuntimeError(
            f"{city['name']}空气质量 API 错误：{result.get('reason', result['error'])}"
        )
    hourly = result.get("hourly")
    if not isinstance(hourly, dict) or not isinstance(hourly.get("time"), list):
        raise ValueError(f"{city['name']}空气质量 API 返回中缺少 hourly.time")

    try:
        timestamps = [datetime.fromisoformat(value) for value in hourly["time"]]
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{city['name']}空气质量 API 返回了无效时间") from exc
    if not timestamps or len(set(timestamps)) != len(timestamps):
        raise ValueError(f"{city['name']}空气质量 API 未返回数据或包含重复时间")

    hourly_values = {}
    for api_name, column_name in METRICS.items():
        values = hourly.get(api_name)
        if not isinstance(values, list) or len(values) != len(timestamps):
            raise ValueError(
                f"{city['name']}空气质量 API 返回的 {api_name} 数据长度不匹配"
            )
        hourly_values[column_name] = {
            timestamp: clean_value(value)
            for timestamp, value in zip(timestamps, values)
        }

    start = min(timestamps).replace(minute=0, second=0, microsecond=0)
    end = max(timestamps).replace(minute=0, second=0, microsecond=0)
    expected_times = []
    current = start
    while current <= end:
        expected_times.append(current)
        current += timedelta(hours=1)

    for metric, values in hourly_values.items():
        missing_count = sum(values.get(timestamp) is None for timestamp in expected_times)
        known_indices = [
            index
            for index, timestamp in enumerate(expected_times)
            if values.get(timestamp) is not None
        ]
        if not known_indices:
            raise ValueError(f"{city['name']}的{metric}数据全部缺失，无法插值")

        filled = []
        for index, timestamp in enumerate(expected_times):
            value = values.get(timestamp)
            if value is None:
                previous = next(
                    (known for known in reversed(known_indices) if known < index),
                    None,
                )
                following = next(
                    (known for known in known_indices if known > index),
                    None,
                )
                if previous is None:
                    value = values[expected_times[following]]
                elif following is None:
                    value = values[expected_times[previous]]
                else:
                    before = values[expected_times[previous]]
                    after = values[expected_times[following]]
                    fraction = (index - previous) / (following - previous)
                    value = before + fraction * (after - before)
            filled.append(value)
        hourly_values[metric] = dict(zip(expected_times, filled))
        print(f"{metric}：缺失或无效小时 {missing_count} 条，已插值。")

    return hourly_values


def build_daily_rows(city, hourly_values, start_date, end_date):
    rows = []
    day = start_date
    while day <= end_date:
        day_start = datetime.combine(day, time.min)
        timestamps = [day_start + timedelta(hours=hour) for hour in range(24)]
        row = {"date": day.isoformat(), "city": city}
        for metric in METRICS.values():
            values = [hourly_values[metric].get(timestamp) for timestamp in timestamps]
            if any(value is None for value in values):
                raise ValueError(f"{city} {day} 的 {metric} 小时数据不完整")
            row[f"{metric}_mean"] = sum(values) / len(values)
            if metric == "aqi":
                row["aqi_max"] = max(values)
        rows.append(row)
        day += timedelta(days=1)
    return rows


def print_statistics(city, rows):
    print(
        f"{city}：30 天平均 AQI {sum(row['aqi_mean'] for row in rows) / len(rows):.1f}，"
        f"最高日均 AQI {max(row['aqi_mean'] for row in rows):.1f}，"
        f"PM2.5 日均 {sum(row['pm2_5_mean'] for row in rows) / len(rows):.1f} 微克/立方米，"
        f"PM10 日均 {sum(row['pm10_mean'] for row in rows) / len(rows):.1f} 微克/立方米。"
    )


def save_chart(all_rows, output_path):
    width, height = 1000, 850
    left, right = 82, 35
    panel_height, gap = 220, 48
    metrics = [
        ("aqi_mean", "US AQI"),
        ("pm2_5_mean", "PM2.5 (μg/m³)"),
        ("pm10_mean", "PM10 (μg/m³)"),
    ]
    cities = list(dict.fromkeys(row["city"] for row in all_rows))
    dates = sorted({row["date"] for row in all_rows})
    colors = ["#2563eb", "#dc2626", "#16a34a"]
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="white"/>',
        '<text x="500" y="30" text-anchor="middle" font-size="21" '
        'font-family="Arial,sans-serif">Air Quality - Daily Averages</text>',
    ]

    for panel_index, (metric, label) in enumerate(metrics):
        top = 60 + panel_index * (panel_height + gap)
        plot_top = top + 22
        plot_bottom = top + panel_height - 18
        plot_width = width - left - right
        values = [row[metric] for row in all_rows]
        low = min(0, math.floor(min(values) / 10) * 10)
        high = max(low + 1, math.ceil(max(values) / 10) * 10)

        def x_position(index):
            return left + plot_width * index / max(len(dates) - 1, 1)

        def y_position(value):
            return plot_bottom - (value - low) / (high - low) * (plot_bottom - plot_top)

        parts.append(
            f'<text x="{left}" y="{top+12}" font-size="15" '
            f'font-family="Arial,sans-serif">{html.escape(label)}</text>'
        )
        for tick in range(5):
            value = low + (high - low) * tick / 4
            y = y_position(value)
            parts.append(
                f'<line x1="{left}" y1="{y:.1f}" x2="{width-right}" y2="{y:.1f}" '
                'stroke="#e0e0e0"/>'
            )
            parts.append(
                f'<text x="{left-9}" y="{y+4:.1f}" text-anchor="end" '
                f'font-size="11" font-family="Arial,sans-serif">{value:.0f}</text>'
            )

        for index in range(0, len(dates), 5):
            x = x_position(index)
            parts.append(
                f'<text x="{x:.1f}" y="{plot_bottom+17}" text-anchor="middle" '
                f'font-size="10" font-family="Arial,sans-serif">'
                f'{dates[index][5:]}</text>'
            )

        for city_index, city in enumerate(cities):
            city_rows = sorted(
                (row for row in all_rows if row["city"] == city),
                key=lambda row: row["date"],
            )
            points = " ".join(
                f"{x_position(index):.1f},{y_position(row[metric]):.1f}"
                for index, row in enumerate(city_rows)
            )
            color = colors[city_index % len(colors)]
            parts.append(
                f'<polyline points="{points}" fill="none" stroke="{color}" '
                'stroke-width="2.2"/>'
            )
            if panel_index == 0:
                legend_x = left + city_index * 155
                parts.append(
                    f'<line x1="{legend_x}" y1="52" x2="{legend_x+22}" y2="52" '
                    f'stroke="{color}" stroke-width="3"/>'
                    f'<text x="{legend_x+29}" y="57" font-size="13" '
                    f'font-family="sans-serif">{html.escape(city)}</text>'
                )

    parts.extend(
        [
            '<text x="990" y="838" text-anchor="end" font-size="10" '
            'font-family="Arial,sans-serif">Source: Open-Meteo Air Quality API '
            '(model estimates, not official monitoring readings)</text>',
            "</svg>",
        ]
    )
    output_path.write_text("\n".join(parts), encoding="utf-8")


def main():
    end_date = date.today() - timedelta(days=1)
    start_date = end_date - timedelta(days=29)
    print(f"查询日期：{start_date} 至 {end_date}（截至昨天的最近 30 个完整日）")
    all_rows = []

    for city in CITIES:
        hourly_values = fetch_city_hourly(city, start_date, end_date)
        all_rows.extend(
            build_daily_rows(city["name"], hourly_values, start_date, end_date)
        )

    output_dir = Path(__file__).resolve().parent
    csv_path = output_dir / "air_quality_30days.csv"
    chart_path = output_dir / "air_quality_trends.svg"
    fieldnames = [
        "date",
        "city",
        "aqi_mean",
        "aqi_max",
        "pm2_5_mean",
        "pm10_mean",
    ]
    with csv_path.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(all_rows)

    save_chart(all_rows, chart_path)
    print("\n城市空气质量统计（30 天逐小时数据的日均值）：")
    for city in CITIES:
        city_rows = [row for row in all_rows if row["city"] == city["name"]]
        print_statistics(city["name"], city_rows)
    print(f"\n数据已保存：{csv_path}")
    print(f"空气质量变化曲线已保存：{chart_path}")
    print("AQI 使用 US AQI 指数；不同 AQI 标准的数值不可直接混用。")
    print("Open-Meteo 数据为模型估算，不等同于官方监测站实测值。")


if __name__ == "__main__":
    main()
