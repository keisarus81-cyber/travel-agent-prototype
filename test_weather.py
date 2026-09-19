"""Manual integration smoke check. Run explicitly; never during test discovery."""


def main():
    from weather import get_weather_forecast

    forecast = get_weather_forecast(
        latitude=41.8933,
        longitude=12.4829,
        days=3
    )

    for day in forecast:
        print(day)

if __name__ == "__main__":
    main()
