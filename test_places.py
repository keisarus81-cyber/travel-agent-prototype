"""Manual integration smoke check. Run explicitly; never during test discovery."""


def main():
    from places import get_city_coordinates, get_places_near_city

    city = input("Enter a city: ")

    print("\nLooking for city...")

    location = get_city_coordinates(city)

    if location is None:
        print("City not found.")

    else:
        print("\nFound:")
        print(location["name"])

        print("\nCoordinates:")
        print(location["lat"], location["lon"])

        print("\nLooking for places...")

        places = get_places_near_city(
            location["lat"],
            location["lon"]
        )

        print(f"\nFound {len(places)} places.\n")

        for place in places[:15]:
            print(
                place["name"],
                "-",
                place["category"]
            )

if __name__ == "__main__":
    main()
