"""
ai_planner.py

שכבת ה-AI של פרויקט Travel Agent.

בשלב הנוכחי הקובץ עדיין לא מחובר ל-OpenAI.
המטרה שלו היא להכין בצורה מסודרת את המידע
שבעתיד יישלח למודל AI.
"""


def prepare_places_for_ai(places, max_places=40):
    """
    מצמצם את המידע על המקומות רק לשדות
    שה-AI באמת יצטרך לצורך תכנון.
    """

    prepared_places = []

    for place in places[:max_places]:
        prepared_places.append({
            "name": place.get("name"),
            "category": place.get("category"),
            "type": place.get("type"),
            "lat": place.get("lat"),
            "lon": place.get("lon"),
            "distance": place.get("distance")
        })

    return prepared_places


def build_trip_context(
    destination,
    number_of_days,
    travelers,
    budget,
    pace,
    interests,
    notes,
    places,
    weather=None
):
    """
    מרכז את כל המידע על הטיול למבנה אחד.

    בעתיד המבנה הזה יהיה הבסיס לבקשה
    שנשלח ל-AI.
    """

    context = {
        "destination": destination,
        "number_of_days": number_of_days,
        "travelers": travelers,
        "budget": budget,
        "pace": pace,
        "interests": interests or [],
        "notes": notes or "",
        "places": prepare_places_for_ai(places),
        "weather": weather or []
    }

    return context


def validate_trip_context(context):
    """
    בדיקה בסיסית שהמידע הדרוש לתכנון קיים.
    """

    if not context.get("destination"):
        return False, "Destination is missing."

    if context.get("number_of_days", 0) < 1:
        return False, "Number of days must be at least 1."

    if not context.get("places"):
        return False, "No places were provided."

    return True, None


def plan_trip_with_ai(context):
    """
    זו תהיה הפונקציה שבעתיד תפנה ל-OpenAI.

    כרגע היא לא שולחת שום בקשה ולא עולה כסף.
    """

    is_valid, error = validate_trip_context(context)

    if not is_valid:
        return {
            "status": "error",
            "message": error,
            "plan": None
        }

    return {
        "status": "not_connected",
        "message": (
            "AI provider is not connected yet. "
            "The trip context is ready for a future AI request."
        ),
        "plan": None
    }