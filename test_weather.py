from weather import get_weather_forecast

forecast = get_weather_forecast(
    latitude=41.8933,
    longitude=12.4829,
    days=3
)

for day in forecast:
    print(day)