import csv
import html
import json
import math
from datetime import date, timedelta
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen


# 归档接口通常有约 5 天延迟；forecast 接口支持截至昨天的近期日数据。
API_URL = "https://api.open-meteo.com/v1/forecast"
VARIABLES = {
    "temperature_2m_mean": "mean",
    "temperature_2m_min": "min",
    "temperature_2m_max": "max",
}
CITIES = [
    {"name": "北京", "latitude": 39.9042, "longitude": 116.4074},
    {"name": "上海", "latitude": 31.2304, "longitude": 121.4737},
    {"name": "广州", "latitude": 23.1291, "longitude": 113.2644},
]


def parse_temperature(value):
    if value is None:
        return None
    try:
        temperature = float(value)
    except (TypeError, ValueError):
        return None
    return temperature if math.isfinite(temperature) else None


def fetch_city_weather(city, start_date, end_date):
    params = {
        "latitude": city["latitude"],
        "longitude": city["longitude"],
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "daily": ",".join(VARIABLES),
        "timezone": "Asia/Shanghai",
    }
    url = f"{API_URL}?{urlencode(params)}"

    try:
        with urlopen(url, timeout=30) as response:
            result = json.loads(response.read().decode("utf-8"))
    except (HTTPError, URLError, TimeoutError) as exc:
        raise RuntimeError(f"获取{city['name']}天气数据失败：{exc}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"{city['name']}天气 API 返回的内容不是有效 JSON") from exc

    if "error" in result:
        raise RuntimeError(
            f"{city['name']}天气 API 错误：{result.get('reason', result['error'])}"
        )
    daily = result.get("daily")
    if not isinstance(daily, dict) or not isinstance(daily.get("time"), list):
        raise ValueError(f"{city['name']}天气 API 返回中缺少 daily.time")

    try:
        dates = [date.fromisoformat(value) for value in daily["time"]]
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{city['name']}天气 API 返回了无效日期") from exc
    if len(set(dates)) != len(dates):
        raise ValueError(f"{city['name']}天气 API 返回了重复日期")

    columns = {}
    for api_name, column_name in VARIABLES.items():
        values = daily.get(api_name)
        if not isinstance(values, list) or len(values) != len(dates):
            raise ValueError(f"{city['name']}天气 API 返回的 {api_name} 数据长度不匹配")
        columns[column_name] = {
            day: parse_temperature(value) for day, value in zip(dates, values)
        }

    expected_dates = [
        start_date + timedelta(days=offset)
        for offset in range((end_date - start_date).days + 1)
    ]
    rows = []
    missing_counts = {column: 0 for column in VARIABLES.values()}
    for day in expected_dates:
        row = {"date": day, "city": city["name"]}
        for column, values in columns.items():
            row[column] = values.get(day)
            if row[column] is None:
                missing_counts[column] += 1
        rows.append(row)

    for column in VARIABLES.values():
        known = [index for index, row in enumerate(rows) if row[column] is not None]
        if not known:
            raise ValueError(f"{city['name']}的{column}气温全部缺失，无法插值")
        for index, row in enumerate(rows):
            if row[column] is not None:
                continue
            previous = next((i for i in reversed(known) if i < index), None)
            following = next((i for i in known if i > index), None)
            if previous is None:
                row[column] = rows[following][column]
            elif following is None:
                row[column] = rows[previous][column]
            else:
                fraction = (index - previous) / (following - previous)
                row[column] = rows[previous][column] + fraction * (
                    rows[following][column] - rows[previous][column]
                )

    missing_summary = ", ".join(
        f"{column} {count} 天" for column, count in missing_counts.items()
    )
    print(f"{city['name']}：缺失值处理前（{missing_summary}），已按日期插值。")
    return rows


def describe_trend(city, rows):
    temperatures = [row["mean"] for row in rows]
    first_week = sum(temperatures[:7]) / 7
    last_week = sum(temperatures[-7:]) / 7
    change = last_week - first_week
    if change > 0.1:
        direction = "升温"
    elif change < -0.1:
        direction = "降温"
    else:
        direction = "整体平稳"
    print(
        f"{city}：首周均温 {first_week:.1f}°C，末周均温 {last_week:.1f}°C，"
        f"变化 {change:+.1f}°C，整体{direction}。"
    )


def save_chart(all_rows, output_path):
    width, height = 1000, 600
    left, right, top, bottom = 78, 35, 55, 75
    plot_width = width - left - right
    plot_height = height - top - bottom
    temperatures = [row["mean"] for row in all_rows]
    low = math.floor(min(temperatures) - 1)
    high = math.ceil(max(temperatures) + 1)
    if low == high:
        high = low + 1

    def x_position(index, count):
        return left + plot_width * index / max(count - 1, 1)

    def y_position(value):
        return top + plot_height * (high - value) / (high - low)

    cities = list(dict.fromkeys(row["city"] for row in all_rows))
    dates = sorted({row["date"] for row in all_rows})
    colors = ["#2563eb", "#dc2626", "#16a34a"]
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="white"/>',
        '<text x="500" y="30" text-anchor="middle" font-size="21" '
        'font-family="Arial,sans-serif">Daily Mean Temperature (30 Days)</text>',
    ]

    for tick in range(6):
        value = low + (high - low) * tick / 5
        y = y_position(value)
        parts.append(
            f'<line x1="{left}" y1="{y:.1f}" x2="{width-right}" y2="{y:.1f}" '
            'stroke="#dddddd"/>'
        )
        parts.append(
            f'<text x="{left-10}" y="{y+5:.1f}" text-anchor="end" '
            'font-size="13" font-family="Arial,sans-serif">'
            f'{value:.0f}°C</text>'
        )

    for index in range(0, len(dates), 5):
        x = x_position(index, len(dates))
        parts.append(
            f'<text x="{x:.1f}" y="{height-42}" text-anchor="middle" '
            'font-size="12" font-family="Arial,sans-serif">'
            f'{dates[index].strftime("%m-%d")}</text>'
        )

    for city_index, city in enumerate(cities):
        rows = sorted(
            (row for row in all_rows if row["city"] == city),
            key=lambda row: row["date"],
        )
        points = " ".join(
            f'{x_position(index, len(rows)):.1f},{y_position(row["mean"]):.1f}'
            for index, row in enumerate(rows)
        )
        color = colors[city_index % len(colors)]
        parts.append(
            f'<polyline points="{points}" fill="none" stroke="{color}" '
            'stroke-width="2.5"/>'
        )
        legend_x = left + city_index * 155
        parts.append(
            f'<line x1="{legend_x}" y1="{height-18}" x2="{legend_x+24}" '
            f'y2="{height-18}" stroke="{color}" stroke-width="3"/>'
            f'<text x="{legend_x+31}" y="{height-13}" font-size="14" '
            f'font-family="sans-serif">{html.escape(city)}</text>'
        )

    parts.extend(
        [
            f'<text x="{width/2}" y="{height-5}" text-anchor="middle" '
            'font-size="13" font-family="Arial,sans-serif">Date</text>',
            '<text x="18" y="300" transform="rotate(-90 18 300)" '
            'text-anchor="middle" font-size="13" font-family="Arial,sans-serif">'
            'Temperature (°C)</text>',
            '<text x="990" y="590" text-anchor="end" font-size="10" '
            'font-family="Arial,sans-serif">Data: Open-Meteo</text>',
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
        all_rows.extend(fetch_city_weather(city, start_date, end_date))

    output_dir = Path(__file__).resolve().parent
    csv_path = output_dir / "weather_30days.csv"
    chart_path = output_dir / "weather_temperature.svg"
    with csv_path.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=["date", "city", "mean", "min", "max"])
        writer.writeheader()
        for row in all_rows:
            writer.writerow({**row, "date": row["date"].isoformat()})

    save_chart(all_rows, chart_path)
    print("\n气温趋势（末周均温与首周均温比较）：")
    for city in CITIES:
        city_rows = [row for row in all_rows if row["city"] == city["name"]]
        describe_trend(city["name"], city_rows)
    print(f"\n数据已保存：{csv_path}")
    print(f"气温曲线已保存：{chart_path}")


if __name__ == "__main__":
    main()
