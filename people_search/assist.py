"""Server-side place autocomplete and natural-language filter assistance."""
from .providers import request_json


MOCK_PLACES = (
    {"state": "Texas", "country": "United States", "label": "Texas, United States"},
    {"city": "Austin", "state": "Texas", "label": "Austin, Texas, United States"},
    {"city": "Dallas", "state": "Texas", "label": "Dallas, Texas, United States"},
    {"city": "Boston", "state": "Massachusetts", "label": "Boston, Massachusetts, United States"},
    {"city": "Seattle", "state": "Washington", "label": "Seattle, Washington, United States"},
    {"city": "Toronto", "state": "Ontario", "label": "Toronto, Ontario, Canada"},
    {"country": "Canada", "label": "Canada"},
    {"country": "United States", "label": "United States"},
)


class PlacesResolver:
    def __init__(self, key="", transport=request_json):
        self.key, self.transport = key, transport

    def suggest(self, query):
        query = query.strip()[:100]
        if len(query) < 2:
            return []
        if not self.key:
            return [place for place in MOCK_PLACES if query.casefold() in place["label"].casefold()]
        result = self.transport("https://places.googleapis.com/v1/places:autocomplete",
                                {"X-Goog-Api-Key": self.key,
                                 "X-Goog-FieldMask": "suggestions.placePrediction.placeId,suggestions.placePrediction.text"},
                                {"input": query})
        return [{"place_id": place["placeId"], "label": place["text"]["text"]}
                for item in result.get("suggestions", [])
                if (place := item.get("placePrediction")) and place.get("placeId") and place.get("text")][:8]
