from urllib.parse import quote


PUBLIC_CONTACT = {
    "email": "geral@mademoiselleestetica.pt",
    "instagram_url": "https://www.instagram.com/mademoiselle_by_danielaalves/",
    "instagram_handle": "@mademoiselle_by_danielaalves",
}

SALON_MAPS = {
    "lagos": {
        "map_open_url": "https://maps.app.goo.gl/F9sFycgRHybQmhht9",
        "map_embed_url": (
            "https://www.google.com/maps?output=embed&"
            "q=Mademoiselle%20Est%C3%A9tica%20%26%20Beleza&"
            "ftid=0xd1b31bc2f99d455%3A0xaa379bd247dee899"
        ),
    },
    "praia-da-luz": {
        "query": (
            "Mademoiselle por Daniela Alves, Urb. St. James Lt 4 Fração U, "
            "Montes da Luz, 8600-174 Luz"
        ),
    },
}


def salon_map_urls(salon):
    configuration = SALON_MAPS.get(salon.slug, {})
    if configuration.get("map_embed_url") and configuration.get("map_open_url"):
        return {
            "map_embed_url": configuration["map_embed_url"],
            "map_open_url": configuration["map_open_url"],
        }

    query = configuration.get("query") or salon.address or salon.name
    encoded_query = quote(query, safe="")
    return {
        "map_embed_url": (
            f"https://www.google.com/maps?q={encoded_query}&output=embed"
        ),
        "map_open_url": (
            "https://www.google.com/maps/search/?api=1&query="
            f"{encoded_query}"
        ),
    }
